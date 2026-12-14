"""Read-only connectivity/contract check: python -m app.check_ragflow.

This module deliberately does not import database or application startup code.
A successful version probe alone does not validate an API key: rc3 publishes
that endpoint without authentication, so dataset and document access follow it.
"""
import asyncio
import json

import httpx

from .config import Settings, get_settings
from .providers.errors import ProviderError
from .providers.ragflow import RAGFlowProvider


_REQUIRED = ("ragflow_api_base", "ragflow_api_key", "ragflow_dataset_id")
_HINTS = {
    "configuration": "检查 RAGFLOW_API_BASE、RAGFLOW_API_KEY 和 RAGFLOW_DATASET_ID 配置。",
    "version": "确认容器能访问 RAGFlow v1.0.0-rc3 的 /api/v1 地址；同机服务使用 host.docker.internal 和宿主已发布端口。",
    "dataset": "检查 RAGFLOW_API_KEY 的知识库访问权限，以及 RAGFLOW_DATASET_ID 是否属于该账号。",
    "documents": "检查该 API Key 对目标 Dataset 的文档读取权限，以及服务的 /api/v1 路由。",
}


async def check_ragflow(settings: Settings | None = None, *,
                       client: httpx.AsyncClient | None = None) -> dict:
    """Return a credential-free report; inject a client for transport tests.

Only GET requests are issued. No upload, parsing, retrieval, model generation,
database initialization or knowledge-space binding takes place.
"""
    report = {"status": "error", "steps": []}
    step = "configuration"
    key = ""
    try:
        settings = settings if settings is not None else get_settings()
        missing = [name.upper() for name in _REQUIRED if not getattr(settings, name, "").strip()]
        if missing:
            report["missing_config"] = missing
            report["message"] = "缺少 RAGFlow 配置：" + "、".join(missing) + "。"
            report["steps"].append({"name": step, "status": "error"})
            return report
        key = settings.ragflow_api_key
        provider = RAGFlowProvider(settings.ragflow_api_base, key, settings.ragflow_dataset_id, client=client)
        report["steps"].append({"name": step, "status": "ok"})

        step = "version"
        report["version"] = await provider.check_version()
        report["steps"].append({"name": step, "status": "ok"})

        step = "dataset"
        # The provider's encoded dataset path and envelope/error handling are
        # shared with normal application requests, including proxy base paths.
        dataset = await provider._request("GET", provider._dataset_path)
        if not isinstance(dataset, dict) or dataset.get("id") != settings.ragflow_dataset_id:
            raise ProviderError("RAGFlow 未返回配置的唯一 Dataset；检查知识库 ID、访问权限及 API 版本。")
        report["steps"].append({"name": step, "status": "ok"})

        step = "documents"
        listing = await provider._request("GET", provider._dataset_path + "/documents",
                                          params={"page": 1, "page_size": 1})
        if (not isinstance(listing, dict) or not isinstance(listing.get("docs"), list)
                or not all(isinstance(row, dict) for row in listing["docs"])
                or type(listing.get("total")) is not int or listing["total"] < 0
                or len(listing["docs"]) > listing["total"]):
            raise ProviderError("RAGFlow 文档列表不符合 v1.0.0-rc3 的 docs/total 响应格式。")
        report["document_count"] = listing["total"]
        report["steps"].append({"name": step, "status": "ok"})
        report["status"] = "ok"
    except ProviderError as error:
        report["steps"].append({"name": step, "status": "error"})
        message = str(error) + " " + _HINTS[step]
        report["message"] = message.replace(key, "[REDACTED]") if key else message
    except Exception:
        # Configuration validation and unexpected exceptions can contain raw
        # input values; do not serialize exception text or a traceback here.
        report["steps"].append({"name": step, "status": "error"})
        report["message"] = "RAGFlow 诊断未完成。" + _HINTS[step] + "请检查配置格式和服务可达性。"
    return report


def main() -> int:
    report = asyncio.run(check_ragflow())
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
