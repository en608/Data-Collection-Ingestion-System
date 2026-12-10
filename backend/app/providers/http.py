from contextlib import asynccontextmanager
from typing import AsyncIterator
from urllib.parse import urlsplit

import httpx

from .errors import ImportUncertain, ProviderError


def api_base(url: str) -> str:
    try:
        parsed = urlsplit(url)
        valid = parsed.scheme in {"https", "http"} and parsed.hostname and not (
            parsed.username or parsed.password or parsed.query or parsed.fragment
        )
        _ = parsed.port
    except ValueError:
        valid = False
    if not valid:
        raise ProviderError("服务 API 地址格式无效，请使用包含 /v1 的 HTTP(S) 基础地址。")
    return url.rstrip("/")


@asynccontextmanager
async def client_scope(client: httpx.AsyncClient | None) -> AsyncIterator[httpx.AsyncClient]:
    if client is not None:
        yield client
    else:
        async with httpx.AsyncClient(timeout=45, follow_redirects=False, trust_env=False) as owned:
            yield owned


async def request_json(
    client: httpx.AsyncClient | None, method: str, url: str, *,
    key: str, service: str, uncertain_create: bool = False,
    allow_not_found: bool = False, **kwargs,
) -> dict:
    failure = ImportUncertain if uncertain_create else ProviderError
    try:
        async with client_scope(client) as active:
            response = await active.request(
                method, url, headers={"Authorization": f"Bearer {key}"},
                timeout=60, follow_redirects=False, **kwargs,
            )
    except (httpx.HTTPError, OSError):
        raise failure(
            f"{service} 请求超时或连接失败。"
            + ("创建结果未确认，请先核对远端记录。" if uncertain_create else "请检查服务配置后重试。")
        ) from None
    if allow_not_found and response.status_code == 404:
        return {}
    if not response.is_success:
        status = response.status_code
        cls = failure if status >= 500 or status == 408 or 300 <= status < 400 else ProviderError
        hint = {
            400: "请求参数或知识库配置无效，请检查索引方式与模型配置。",
            401: "API Key 无效或已失效，请检查后端配置。",
            403: "权限、额度或知识库访问受限，请检查服务设置。",
            404: "服务地址或目标资源不存在。",
            429: "请求额度或频率受限，请稍后重试。",
        }.get(status, "服务暂时不可用，请检查配置后重试。")
        if uncertain_create and cls is ImportUncertain:
            hint += "创建结果未确认，请先核对远端记录。"
        raise cls(f"{service} HTTP {status}：{hint}", status_code=status)
    if response.status_code == 204 or not response.content:
        return {}
    try:
        result = response.json()
        if not isinstance(result, dict):
            raise ValueError
        return result
    except ValueError:
        raise failure(f"{service} 返回了无法识别的数据格式。") from None
