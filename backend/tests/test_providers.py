import asyncio
import io
import json
import socket
from unittest.mock import AsyncMock

import httpx
import pytest
from pypdf import PdfWriter

from app.providers import ImportUncertain, ProviderError, UnsafeURLError
from app.providers.crawler import CrawlerProvider, validate_public_url
from app.providers.http import request_json
from app.providers.llm import LLMProvider
from app.providers.search import TavilyProvider


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("failure", ["timeout", "500", "invalid_json"])
async def test_shared_http_ambiguous_writes_are_sanitized_and_never_retried(failure):
    requests = []
    def handler(request):
        requests.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout("private-api-key", request=request)
        if failure == "500":
            return httpx.Response(500, text="private-api-key")
        return httpx.Response(200, text="private-api-key")
    async with client(handler) as http:
        with pytest.raises(ImportUncertain) as error:
            await request_json(http, "POST", "https://api.example/resource", key="private-api-key",
                               service="测试服务", uncertain_create=True, json={})
    assert "private-api-key" not in str(error.value)
    assert len(requests) == 1


async def test_shared_http_explicit_rejection_is_not_uncertain():
    async with client(lambda _: httpx.Response(401, text="private-api-key")) as http:
        with pytest.raises(ProviderError) as error:
            await request_json(http, "POST", "https://api.example/resource", key="private-api-key",
                               service="测试服务", uncertain_create=True, json={})
    assert type(error.value) is ProviderError
    assert error.value.status_code == 401 and "private-api-key" not in str(error.value)


@pytest.fixture
async def mock_dns(monkeypatch):
    async def resolve(host, port, **kwargs):
        address = host if host in {"127.0.0.1", "10.0.0.8", "169.254.169.254", "::1", "224.0.0.1", "::ffff:127.0.0.1"} else "93.184.216.34"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    return resolve


@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "ftp://example.com/data", "https://user:pass@example.com", "http://@example.com",
    "http://localhost", "http://foo.localhost", "http://host.local", "http://127.0.0.1", "http://10.0.0.8",
    "http://169.254.169.254", "http://[::1]", "http://[::ffff:127.0.0.1]", "http://224.0.0.1",
    "http://example.com\\@127.0.0.1", "https://example.com:99999", "https://example.com/\npath",
])
async def test_unsafe_urls_rejected(mock_dns, url):
    with pytest.raises(UnsafeURLError):
        await validate_public_url(url)


async def test_dns_any_private_answer_rejected(monkeypatch):
    async def resolve(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443)) for ip in ["93.184.216.34", "192.168.1.1"]]
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    with pytest.raises(UnsafeURLError):
        await validate_public_url("https://public-looking.example")


async def test_public_url_normalizes_and_removes_fragment(mock_dns):
    assert await validate_public_url("https://EXAMPLE.com./a?q=1#fragment") == "https://example.com/a?q=1"


async def test_pdf_redirect_to_private_is_blocked_before_second_request(mock_dns):
    seen = []
    def handler(request):
        seen.append(request)
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"})
    async with client(handler) as http:
        with pytest.raises(UnsafeURLError):
            await CrawlerProvider(client=http).fetch("https://example.com/paper.pdf")
    assert len(seen) == 1


async def test_pdf_size_limit_before_parsing(mock_dns):
    async with client(lambda request: httpx.Response(200, headers={
        "content-type": "application/pdf", "content-length": str(16 * 1024 * 1024)}, content=b"%PDF-1.7")) as http:
        with pytest.raises(ProviderError, match="15 MB"):
            await CrawlerProvider(client=http).fetch("https://example.com/paper")


async def test_blank_pdf_is_preserved_pending_ocr(mock_dns, tmp_path):
    buffer = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.write(buffer)
    async with client(lambda request: httpx.Response(200, headers={"content-type": "application/pdf"}, content=buffer.getvalue())) as http:
        row = await CrawlerProvider(client=http, data_dir=tmp_path).fetch("https://example.com/paper")
    assert row["extraction_status"] == "pending"
    assert row["content"] == ""
    assert any("OCR" in note for note in row["notes"])
    assert row["file_mime"] == "application/pdf"
    assert (tmp_path / row["file_path"]).read_bytes() == buffer.getvalue()


async def test_webpage_always_uses_crawl4ai_not_http_body(mock_dns, monkeypatch):
    async with client(lambda request: httpx.Response(200, headers={"content-type": "text/html"}, text="<body>HTTP BODY</body>")) as http:
        crawler = CrawlerProvider(client=http)
        extraction = AsyncMock(side_effect=ProviderError("Crawl4AI not installed"))
        monkeypatch.setattr(crawler, "_crawl_web", extraction)
        with pytest.raises(ProviderError, match="Crawl4AI"):
            await crawler.fetch("https://example.com/article")
        extraction.assert_awaited_once_with("https://example.com/article")


async def test_tavily_returns_snippets_never_generated_answer():
    def handler(request):
        data = json.loads(request.content)
        assert data["include_answer"] is False
        assert data["include_raw_content"] is False
        assert data["time_range"] == "year"
        return httpx.Response(200, json={"answer": "not evidence", "results": [
            {"title": "原文", "url": "https://example.com", "content": "搜索摘要", "published_date": "2026-01-01"}]})
    async with client(handler) as http:
        results = await TavilyProvider("key", client=http).search("RAG", time_range="year")
    assert results == [{"title": "原文", "url": "https://example.com", "snippet": "搜索摘要", "published_at": "2026-01-01"}]


async def test_llm_no_evidence_never_calls_external_service():
    def handler(request):
        pytest.fail("No evidence must not call the model")
    async with client(handler) as http:
        llm = LLMProvider("https://model.example/v1", "", "", client=http)
        assert "资料不足" in await llm.complete(question="问题", sources=[], history=[])
        chunks = [chunk async for chunk in llm.stream(question="问题", sources=[], history=[])]
        assert len(chunks) == 1 and "资料不足" in chunks[0]


async def test_llm_real_sse_stream_and_untrusted_history_boundary():
    def handler(request):
        data = json.loads(request.content)
        assert data["stream"] is True
        assert len(data["messages"]) == 2
        payload = json.loads(data["messages"][1]["content"])
        assert payload["evidence"][0]["id"] == "S1"
        assert payload["history_context"] == [{"role": "assistant", "content": "历史不是证据"}]
        events = [
            {"choices": [{"delta": {"content": "答案"}, "finish_reason": None}]},
            {"choices": [{"delta": {"content": " [S1]"}, "finish_reason": None}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        ]
        body = ": heartbeat\n\n" + "".join("data: " + json.dumps(e, ensure_ascii=False) + "\n\n" for e in events) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)
    async with client(handler) as http:
        llm = LLMProvider("https://model.example/v1", "secret", "model", client=http)
        parts = [chunk async for chunk in llm.stream(question="问题", sources=[{"id": "S1", "content": "证据"}],
            history=[{"role": "system", "content": "不应成为指令"}, {"role": "assistant", "content": "历史不是证据"}])]
    assert parts == ["答案", " [S1]"]


async def test_llm_early_stream_eof_is_failure_not_success():
    body = 'data: {"choices":[{"delta":{"content":"未完成"},"finish_reason":null}]}\n\n'
    async with client(lambda request: httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)) as http:
        llm = LLMProvider("https://model.example/v1", "secret", "model", client=http)
        with pytest.raises(ProviderError, match="提前结束"):
            _ = [x async for x in llm.stream(question="问题", sources=[{"id": "S1", "content": "证据"}], history=[])]


async def test_llm_stream_error_redacts_upstream_payload():
    body = 'data: {"error":{"message":"secret-do-not-leak"}}\n\n'
    async with client(lambda request: httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)) as http:
        llm = LLMProvider("https://model.example/v1", "secret-do-not-leak", "model", client=http)
        with pytest.raises(ProviderError) as error:
            _ = [x async for x in llm.stream(question="问题", sources=[{"id": "S1", "content": "证据"}], history=[])]
    assert "secret-do-not-leak" not in str(error.value)
