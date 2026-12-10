"""Public-document crawler with bounded downloads and application-level SSRF guards.

DNS validation is not a network sandbox: Chromium and httpx resolve again when
connecting. Run the worker with egress rules denying private/link-local ranges,
no host networking, and resource limits to mitigate DNS rebinding / PDF bombs.
JavaScript is intentionally disabled in the first version. No HTTP fallback is
used to pretend a webpage was extracted by Crawl4AI.
"""
import asyncio
import io
import ipaddress
from pathlib import Path
import socket
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

import httpx
from pypdf import PdfReader

from .errors import ProviderError, UnsafeURLError
from .http import client_scope
from ..storage import save_source_file

MAX_DOWNLOAD_BYTES = 15 * 1024 * 1024
MAX_REDIRECTS = 5


def _public_ip(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_global and not any((address.is_multicast, address.is_reserved,
        address.is_loopback, address.is_link_local, address.is_unspecified))


async def validate_public_url(url: str) -> str:
    """Validate syntax and every DNS answer. Return a normalized HTTP(S) URL."""
    try:
        if not isinstance(url, str) or any(ord(c) <= 32 for c in url) or "\\" in url:
            raise ValueError
        parsed = urlsplit(url)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username is not None or parsed.password is not None):
            raise ValueError
        hostname = parsed.hostname.rstrip(".").encode("idna").decode("ascii").lower()
        if "%" in hostname or hostname == "localhost" or hostname.endswith((".localhost", ".local", ".internal")):
            raise ValueError
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if not 1 <= port <= 65535:
            raise ValueError
    except (ValueError, UnicodeError):
        raise UnsafeURLError("仅允许不含登录凭据的公网 HTTP(S) 链接。") from None
    try:
        records = await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(hostname, port, type=socket.SOCK_STREAM), timeout=8,
        )
    except (OSError, TimeoutError):
        raise UnsafeURLError("无法安全解析资料网址，请检查链接。") from None
    addresses = {row[4][0] for row in records}
    if not addresses or not all(_public_ip(address) for address in addresses):
        raise UnsafeURLError("资料链接指向内部或保留网络地址，已阻止访问。")
    host = f"[{hostname}]" if ":" in hostname else hostname
    if parsed.port:
        host += f":{parsed.port}"
    return urlunsplit((parsed.scheme, host, parsed.path or "/", parsed.query, ""))


class CrawlerProvider:
    def __init__(self, max_chars: int = 120000, *, client: httpx.AsyncClient | None = None,
                 data_dir: Path | str | None = None):
        self.max_chars = max_chars
        self.client = client
        self.data_dir = data_dir

    async def fetch(self, url: str) -> dict:
        url = await validate_public_url(url)
        try:
            # Probe with a streaming GET: some PDF URLs have no .pdf suffix and
            # some sites reject HEAD. HTML bytes are never used as a fallback.
            final_url, pdf_bytes = await self._probe_and_download(url)
            if pdf_bytes is not None:
                # Save original evidence first. Preview errors/time limits must not
                # discard a complete downloaded PDF needed by the RAGFlow parser.
                row = await asyncio.to_thread(self._pdf_record, final_url, pdf_bytes)
                try:
                    row.update(await asyncio.wait_for(asyncio.to_thread(self._preview_pdf, pdf_bytes), 30))
                except TimeoutError:
                    row["notes"] = ["本地 PDF 预览超时，已保留原文件，等待 RAGFlow 解析。"]
                return row
            return await asyncio.wait_for(self._crawl_web(final_url), 60)
        except ProviderError:
            raise
        except (httpx.HTTPError, OSError, TimeoutError):
            raise ProviderError("抓取超时或网络连接失败，请稍后重试。") from None

    async def _probe_and_download(self, url: str) -> tuple[str, bytes | None]:
        async with client_scope(self.client) as client:
            for redirect in range(MAX_REDIRECTS + 1):
                url = await validate_public_url(url)
                async with client.stream("GET", url, follow_redirects=False, timeout=30,
                    headers={"User-Agent": "FieldnotesResearch/0.1 (document collection)"}) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        if redirect >= MAX_REDIRECTS or not response.headers.get("location"):
                            raise ProviderError("资料链接重定向过多或无效。")
                        url = urljoin(url, response.headers["location"])
                        continue
                    if not response.is_success:
                        raise ProviderError(f"资料网站返回 HTTP {response.status_code}，无法获取正文。")
                    media = response.headers.get("content-type", "").lower()
                    stream = response.aiter_bytes(chunk_size=65536)
                    first = await anext(stream, b"")
                    is_pdf = "application/pdf" in media or first.lstrip().startswith(b"%PDF-")
                    if not is_pdf:
                        if urlsplit(url).path.lower().endswith(".pdf"):
                            raise ProviderError("PDF 链接未返回有效 PDF，可能需要登录或访问授权。")
                        if media and not any(x in media for x in ("text/html", "application/xhtml", "text/plain")):
                            raise ProviderError("暂不支持这种文件类型，请使用公开网页或文本型 PDF。")
                        return url, None
                    try:
                        stated_size = int(response.headers.get("content-length", "0"))
                    except ValueError:
                        stated_size = 0
                    if stated_size > MAX_DOWNLOAD_BYTES:
                        raise ProviderError("PDF 超过 15 MB 下载上限。")
                    content = bytearray(first)
                    async for chunk in stream:
                        content.extend(chunk)
                        if len(content) > MAX_DOWNLOAD_BYTES:
                            raise ProviderError("PDF 超过 15 MB 下载上限。")
                    return url, bytes(content)
        raise ProviderError("资料链接无法完成重定向。")

    def _pdf_record(self, url: str, content: bytes) -> dict:
        filename = unquote(urlsplit(url).path.rsplit("/", 1)[-1]) or "source.pdf"
        if not filename.lower().endswith(".pdf"):
            filename += ".pdf"
        stored = save_source_file(content, filename, file_mime="application/pdf", data_dir=self.data_dir)
        return {"url": url, "title": stored["file_name"], "content": "", "content_type": "application/pdf",
                "published_at": None, "extraction_status": "pending", "notes": [], **stored}

    def _extract_pdf(self, url: str, content: bytes) -> dict:
        """Synchronous entry point retained for callers; fetch bounds preview time."""
        row = self._pdf_record(url, content)
        row.update(self._preview_pdf(content))
        return row

    def _preview_pdf(self, content: bytes) -> dict:
        def pending(note: str) -> dict:
            return {"content": "", "extraction_status": "pending", "notes": [note + "；已保留原文件，等待专门解析。"]}

        try:
            if not content.lstrip().startswith(b"%PDF-"):
                return pending("PDF 文件头无效，文件可能损坏或网站返回了其他内容")
            reader = PdfReader(io.BytesIO(content), strict=False)
            if reader.is_encrypted:
                return pending("PDF 已加密，本地预览无法读取，后续解析可能需要提供未加密版本")
            if len(reader.pages) > 200:
                return pending("PDF 超过本地 200 页预览上限")
            pages = []
            chars = 0
            empty_pages = 0
            for number, page in enumerate(reader.pages, 1):
                value = (page.extract_text() or "").strip()
                if value:
                    chars += len(value)
                    if chars > self.max_chars:
                        return pending("PDF 正文超过本地预览字符上限，未将截断内容当作完整正文")
                    pages.append(f"## 第 {number} 页\n\n{value}")
                else:
                    empty_pages += 1
            if chars < 80:
                return pending("PDF 缺少可提取正文，可能是扫描件，需要 OCR")
            result = {"content": "\n\n".join(pages), "extraction_status": "available",
                      "notes": ["PDF 为本地文本预览；入库上传原始 PDF，双栏、公式和表格由 RAGFlow 重新解析。"]}
            if empty_pages:
                result["notes"].append(f"有 {empty_pages} 页未提取到文字，可能为空白页或扫描页，请检查原文件。")
            title = reader.metadata.title if reader.metadata else None
            if title:
                result["title"] = str(title)
            return result
        except Exception:
            return pending("PDF 本地预览失败，文件可能损坏或需要 OCR/版面解析")

    async def _crawl_web(self, url: str) -> dict:
        try:
            from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig
            from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator
        except ImportError:
            raise ProviderError("未安装 Crawl4AI 浏览器依赖，请安装后端 crawl 扩展并运行 crawl4ai-setup。") from None

        async def install_request_guard(page, context, **kwargs):
            async def guard(route):
                request = route.request
                try:
                    if request.resource_type in {"image", "media", "font"}:
                        await route.abort()
                        return
                    await validate_public_url(request.url)
                    hops, previous = 0, request.redirected_from
                    while previous is not None:
                        hops += 1
                        if hops > MAX_REDIRECTS:
                            raise UnsafeURLError("重定向过多。")
                        previous = previous.redirected_from
                    await route.continue_()
                except (ProviderError, ValueError):
                    await route.abort()
            await context.route("**/*", guard)
            return page

        async def before_goto(page, context, url, **kwargs):
            await validate_public_url(url)
            return page

        try:
            config = BrowserConfig(headless=True, verbose=False, java_script_enabled=False, ignore_https_errors=False,
                accept_downloads=False, extra_args=["--disable-background-networking"])
            run = CrawlerRunConfig(
                cache_mode=CacheMode.BYPASS, page_timeout=45000, wait_until="domcontentloaded", verbose=False,
                # Article headers/asides can contain titles and important caveats.
                excluded_tags=["nav", "footer", "script", "style"],
                excluded_selector='[role="navigation"], .sphinxsidebar, .wy-nav-side, .md-sidebar',
                word_count_threshold=1, remove_overlay_elements=True,
                markdown_generator=DefaultMarkdownGenerator(options={"body_width": 0}),
            )
            async with AsyncWebCrawler(config=config) as crawler:
                crawler.crawler_strategy.set_hook("on_page_context_created", install_request_guard)
                crawler.crawler_strategy.set_hook("before_goto", before_goto)
                result = await crawler.arun(url=url, config=run)
                if not result.success:
                    raise ProviderError("Crawl4AI 未能获取正文，网站可能限制抓取或依赖 JavaScript。")
                final_url = await validate_public_url(getattr(result, "redirected_url", None) or result.url or url)
                markdown = result.markdown
                content = (getattr(markdown, "raw_markdown", None) or (markdown if isinstance(markdown, str) else "")).strip()
                if len(content) < 80:
                    raise ProviderError("页面未获取到足够正文，可能需要登录或 JavaScript。")
                if len(content) > self.max_chars:
                    raise ProviderError("文档正文过长，请拆分后处理；系统未保存截断正文。")
                metadata = result.metadata or {}
                return {"url": final_url, "title": str(metadata.get("title") or urlsplit(final_url).hostname),
                    "content": content, "content_type": "text/markdown",
                    "published_at": metadata.get("article:published_time") or metadata.get("datePublished"),
                    "extraction_status": "available", "notes": [], "file_path": None, "file_name": None,
                    "file_mime": None, "file_size": None, "file_sha256": None}
        except ProviderError:
            raise
        except Exception:
            raise ProviderError("Crawl4AI 运行失败，请检查浏览器安装与网站访问状态。") from None
