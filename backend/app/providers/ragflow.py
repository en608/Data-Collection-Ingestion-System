"""RAGFlow v1.0.0-rc3 adapter, verified against that tag's Go API.

Contract references (the versioned manual still contains some legacy examples):
https://ragflow.io/docs/v1.0.0-rc3/http_api_reference
https://github.com/infiniflow/ragflow/tree/v1.0.0-rc3/internal/handler

In particular, document status comes from ingestion_status, document updates use
parse_type/parser_id, and retrieval must explicitly disable knowledge compilation.
No mutating request is automatically retried.
"""

import asyncio
import hashlib
import math
import re
from pathlib import PurePath
from urllib.parse import quote, urlsplit

import httpx

from .errors import ImportUncertain, ProviderError
from .http import api_base, request_json


SUPPORTED_VERSION = "v1.0.0-rc3"
_PAGE_SIZE = 100
_MAX_PAGES = 100
_STATUS = {
    "UNSTART": "queued", "CREATED": "queued", "SCHEDULED": "queued",
    "RUNNING": "running", "STOPPING": "running", "COMPLETED": "completed",
    "FAILED": "failed", "STOPPED": "cancelled",
}
# Only explicit rejections allow the worker to clear a saved upload/parse intent.
_DEFINITE_REJECTIONS = {
    101: "参数不兼容，请检查解析器与组件配置。",
    102: "文档状态、访问权限或数据配置不满足操作要求。",
    400: "请求参数无效。",
    401: "API Key 无效，请检查配置。",
    403: "没有目标知识库的访问权限。",
    404: "目标资源不存在。",
    409: "操作与当前任务状态冲突。",
}


def _id(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise ProviderError("RAGFlow 文档或知识库标识无效。")
    return quote(value, safe="")


def _marker(local_id: str) -> str:
    if not isinstance(local_id, str) or not local_id.strip():
        raise ProviderError("本地资料标识不能为空。")
    return "fieldnotes-" + hashlib.sha256(local_id.encode()).hexdigest() + "--"


def _filename(local_id: str, title: str, filename: str) -> str:
    # Preserve the original extension: parser selection depends on the file family.
    suffix = PurePath(filename.replace("\\", "/")).suffix.lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,12}", suffix):
        raise ProviderError("上传文件需要有效的扩展名，不能推测原始文件格式。")
    name = re.sub(r'[\x00-\x1f\x7f/\\:"<>|?*]', "_", title).strip(" .") or "document"
    prefix = _marker(local_id)
    room = 240 - len(prefix.encode()) - len(suffix.encode())
    name = name.encode()[:room].decode("utf-8", errors="ignore")
    return prefix + name + suffix


def _object(value) -> dict:
    if not isinstance(value, dict):
        raise ProviderError("RAGFlow 响应不符合 v1.0.0-rc3 接口格式，请核对服务版本。")
    return value


def _page(value, key: str) -> tuple[list[dict], int]:
    data = _object(value)
    rows, total = data.get(key), data.get("total")
    if (not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows)
            or type(total) is not int or total < 0):
        raise ProviderError("RAGFlow 分页响应不符合 v1.0.0-rc3 接口格式。")
    return rows, total


def _synthetic(chunk: dict) -> bool:
    # Defense in depth; the server's compilation filter remains authoritative.
    return any(chunk.get(key) for key in (
        "compile_kwd", "knowledge_graph_kwd", "raptor_kwd", "source_doc_ids",
    )) or chunk.get("scope_kwd") in ("doc", "document", "dataset")


def _contains(applied, requested) -> bool:
    """Effective configs contain server defaults in addition to each override."""
    if isinstance(requested, dict):
        return isinstance(applied, dict) and all(
            key in applied and _contains(applied[key], value) for key, value in requested.items()
        )
    return applied == requested


class RAGFlowProvider:
    def __init__(self, base_url: str, api_key: str, dataset_id: str, *,
                 client: httpx.AsyncClient | None = None):
        base = api_base(base_url)
        path = urlsplit(base).path.rstrip("/")
        if not path:
            base += "/api/v1"
        elif not path.endswith("/api/v1"):
            raise ProviderError("RAGFlow API 地址应以 /api/v1 结尾，或填写服务根地址。")
        self.base_url = base
        self.api_key = api_key
        self.dataset_id = dataset_id
        self.client = client
        self._dataset_path = "/datasets/" + _id(dataset_id)
        self._version_verified = False
        self._version_lock = asyncio.Lock()

    async def _request(self, method: str, path: str, *, uncertain=False,
                       allow_not_found=False, **kwargs):
        envelope = await request_json(
            self.client, method, self.base_url + path, key=self.api_key,
            service="RAGFlow", uncertain_create=uncertain,
            allow_not_found=allow_not_found, **kwargs,
        )
        if not envelope and allow_not_found:
            return None
        code = envelope.get("code")
        if type(code) is not int:
            failure = ImportUncertain if uncertain else ProviderError
            raise failure("RAGFlow 缺少有效的业务状态码，请核对 v1.0.0-rc3 API 地址。")
        if allow_not_found and code == 404:
            return None
        if code != 0:
            # Never surface upstream messages: model/provider errors may echo keys.
            failure = ImportUncertain if uncertain and code not in _DEFINITE_REJECTIONS else ProviderError
            hint = _DEFINITE_REJECTIONS.get(code, "服务操作失败，请在 RAGFlow 管理端查看任务详情。")
            if failure is ImportUncertain:
                hint += "远端执行结果未确认，请先核对，不能自动重复提交。"
            raise failure(f"RAGFlow 业务错误 {code}：{hint}", status_code=code)
        return envelope.get("data")

    async def check_version(self) -> str:
        """Fail closed before writes on an unverified server; cache per instance."""
        if not self._version_verified:
            async with self._version_lock:
                if not self._version_verified:
                    version = await self._request("GET", "/system/version")
                    if not isinstance(version, str) or version.strip().removeprefix("v") != "1.0.0-rc3":
                        raise ProviderError(
                            "当前适配器仅验证 RAGFlow v1.0.0-rc3；远端版本不匹配或无法识别，已停止操作。"
                        )
                    self._version_verified = True
        return SUPPORTED_VERSION

    async def upload_document(self, local_id: str, title: str, filename: str,
                              content: bytes, mime: str) -> dict:
        name = _filename(local_id, title, filename)
        if not isinstance(content, bytes) or not content:
            raise ProviderError("上传资料不能为空。")
        if not re.fullmatch(r"[\w.+-]+/[\w.+-]+", mime):
            raise ProviderError("上传资料的 MIME 类型无效。")
        await self.check_version()
        data = await self._request(
            "POST", self._dataset_path + "/documents", uncertain=True,
            files={"file": (name, content, mime)},
        )
        if (not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict)
                or not isinstance(data[0].get("id"), str) or not data[0]["id"]):
            raise ImportUncertain("RAGFlow 上传响应缺少唯一文档标识，请按本地资料标识核对远端文件。")
        return {"document_id": data[0]["id"]}

    async def reconcile_document(self, local_id: str) -> dict | None:
        marker = _marker(local_id)
        await self.check_version()
        matches = []
        seen = set()
        for page in range(1, _MAX_PAGES + 1):
            data = await self._request("GET", self._dataset_path + "/documents", params={
                "keywords": marker, "page": page, "page_size": _PAGE_SIZE,
                "orderby": "create_time", "desc": "false",
            })
            rows, total = _page(data, "docs")
            for row in rows:
                document_id = row.get("id")
                if not isinstance(document_id, str) or not document_id or document_id in seen:
                    raise ProviderError("RAGFlow 文件分页结果重复或缺少标识，无法安全核对上传结果。")
                seen.add(document_id)
                if isinstance(row.get("name"), str) and row["name"].startswith(marker):
                    matches.append(row)
                    if len(matches) > 1:
                        raise ProviderError("发现同一本地资料对应多个 RAGFlow 文件，请人工核对，不能自动重复上传。")
            if (page - 1) * _PAGE_SIZE + len(rows) >= total:
                return {"document_id": matches[0]["id"], "name": matches[0]["name"]} if matches else None
            if not rows:
                break
        raise ProviderError("RAGFlow 文件分页未完整返回，不能确认文件不存在，请稍后核对。")

    async def configure_document(self, document_id: str, parser_id: str,
                                 metadata: dict, parser_config: dict | None = None) -> None:
        if not isinstance(parser_id, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", parser_id):
            raise ProviderError("RAGFlow parser_id 格式无效。")
        if not isinstance(metadata, dict):
            raise ProviderError("RAGFlow 元数据必须是对象。")
        if parser_config is not None and (
            not isinstance(parser_config, dict) or any(
                not isinstance(key, str) or not re.fullmatch(r"[^:\s]+:[^:\s]+", key)
                or not isinstance(value, dict) for key, value in parser_config.items()
            )
        ):
            raise ProviderError("v1.0.0-rc3 parser_config 必须使用组件作用域键；旧版平铺切片参数会被忽略。")
        payload = {"parse_type": 1, "parser_id": parser_id, "meta_fields": metadata}
        if parser_config is not None:
            payload["parser_config"] = parser_config
        await self.check_version()
        data = _object(await self._request(
            "PATCH", self._dataset_path + "/documents/" + _id(document_id), json=payload,
        ))
        if data.get("id") != document_id or data.get("parser_id") != parser_id:
            raise ProviderError("RAGFlow 未确认请求的解析器，请核对版本与文件格式；尚未开始解析。")
        # The server can ignore unknown component/parameter names even on code=0.
        effective = data.get("parser_config", {})
        for component, parameters in (parser_config or {}).items():
            applied = effective.get(component) if isinstance(effective, dict) else None
            if not _contains(applied, parameters):
                raise ProviderError("RAGFlow 未应用全部组件切片参数，请核对解析器模板；尚未开始解析。")

    async def start_parsing(self, document_id: str) -> None:
        _id(document_id)
        await self.check_version()
        data = await self._request("POST", self._dataset_path + "/chunks", uncertain=True,
                                   json={"document_ids": [document_id]})
        if data is not None and (not isinstance(data, dict) or data.get("errors")):
            raise ImportUncertain("RAGFlow 解析提交结果未完整确认，请先检查文档状态。")

    async def get_document(self, document_id: str) -> dict:
        await self.check_version()
        data = await self._request("GET", self._dataset_path + "/documents", params={
            "id": document_id, "page": 1, "page_size": 2,
        })
        rows, total = _page(data, "docs")
        if total != 1 or len(rows) != 1 or rows[0].get("id") != document_id:
            raise ProviderError("RAGFlow 未返回唯一目标文档，无法确认解析状态。")
        doc = rows[0]
        raw_status = doc.get("ingestion_status")
        status = _STATUS.get(raw_status) if isinstance(raw_status, str) else None
        if status is None:
            raise ProviderError("RAGFlow 缺少 rc3 ingestion_status 或返回未知状态，不能判断为解析成功。")
        progress, count = doc.get("progress", 0), doc.get("chunk_count", 0)
        if (not isinstance(progress, (int, float)) or not math.isfinite(progress)
                or type(count) is not int or count < 0):
            raise ProviderError("RAGFlow 文档进度或切片数量格式无效。")
        error = None
        if status == "failed":
            error = "RAGFlow 解析失败，请在管理端查看解析日志，并检查文件格式、解析器与模型配置。"
        elif status == "cancelled":
            error = "RAGFlow 解析任务已停止。"
        return {"document_id": document_id, "status": status,
                "progress": 1.0 if status == "completed" else max(0.0, min(1.0, float(progress))),
                "error": error, "chunk_count": count}

    async def list_chunks(self, document_id: str) -> list[dict]:
        await self.check_version()
        result, seen = [], set()
        for page in range(1, _MAX_PAGES + 1):
            data = await self._request(
                "GET", self._dataset_path + "/documents/" + _id(document_id) + "/chunks",
                params={"page": page, "page_size": _PAGE_SIZE},
            )
            rows, total = _page(data, "chunks")
            for row in rows:
                chunk_id, content = row.get("id"), row.get("content")
                if (not isinstance(chunk_id, str) or not chunk_id or chunk_id in seen
                        or not isinstance(content, str) or row.get("document_id") != document_id
                        or type(row.get("available")) is not bool):
                    raise ProviderError("RAGFlow 切片响应缺少有效标识、正文或启用状态，无法确认入库质量。")
                seen.add(chunk_id)
                if not _synthetic(row):
                    result.append({"id": chunk_id, "content": content,
                                   "enabled": row["available"], "document_id": document_id})
            if (page - 1) * _PAGE_SIZE + len(rows) >= total:
                return result
            if not rows:
                break
        raise ProviderError("RAGFlow 切片分页未完整返回，无法确认入库质量。")

    async def retrieve(self, question: str, document_ids: list[str], top_k: int = 12) -> list[dict]:
        if not document_ids:
            return []
        if not question.strip() or type(top_k) is not int or not 1 <= top_k <= 100:
            raise ProviderError("检索问题不能为空，top_k 必须在 1 到 100 之间。")
        for document_id in document_ids:
            _id(document_id)
        allowed = set(document_ids)
        await self.check_version()
        data = _object(await self._request("POST", "/retrieval", json={
            "question": question, "dataset_ids": [self.dataset_id],
            "document_ids": list(dict.fromkeys(document_ids)),
            "page": 1, "page_size": top_k, "knn_top_k": 1024, "knn_num_candidates": 2048,
            "rerank_candidates_count": max(64, top_k),
            "similarity_threshold": 0.2, "keywords_similarity_weight": 0.7,
            "include_knowledge_compilation": False, "use_kg": False,
            "keyword": False, "highlight": False,
        }))
        chunks = data.get("chunks")
        if not isinstance(chunks, list) or not all(isinstance(row, dict) for row in chunks):
            raise ProviderError("RAGFlow 检索结果格式不符合 v1.0.0-rc3 接口。")
        result, seen = [], set()
        for row in chunks:
            doc_id, content, segment_id = row.get("document_id"), row.get("content"), row.get("id")
            if (not isinstance(doc_id, str) or doc_id not in allowed or _synthetic(row)
                    or not isinstance(content, str) or not content.strip()
                    or not isinstance(segment_id, str) or not segment_id
                    or (doc_id, segment_id) in seen):
                continue
            score = row.get("similarity", 0)
            if not isinstance(score, (int, float)) or not math.isfinite(score):
                continue
            seen.add((doc_id, segment_id))
            result.append({"document_id": doc_id, "content": content,
                           "score": float(score), "segment_id": segment_id})
        return result[:top_k]

    async def delete_document(self, document_id: str) -> None:
        _id(document_id)
        await self.check_version()
        await self._request("DELETE", self._dataset_path + "/documents", allow_not_found=True,
                            json={"ids": [document_id]})
