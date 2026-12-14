import json

import httpx
import pytest

from app.providers.errors import ImportUncertain, ProviderError
from app.providers.ragflow import RAGFlowProvider, _filename, _marker


KEY = "sensitive-api-key-never-expose"


def success(data=None):
    return httpx.Response(200, json={"code": 0, "data": data})


def provider(handler, version="v1.0.0-rc3"):
    def route(request):
        assert request.headers["authorization"] == f"Bearer {KEY}"
        if request.url.path == "/api/v1/system/version":
            return success(version)
        return handler(request)
    return RAGFlowProvider("https://ragflow.example/api/v1", KEY, "kb-1",
                           client=httpx.AsyncClient(transport=httpx.MockTransport(route)))


async def test_upload_multipart_preserves_file_and_stable_unicode_safe_name():
    calls = []
    def handle(request):
        calls.append(request)
        assert request.method == "POST"
        assert request.url.path == "/api/v1/datasets/kb-1/documents"
        assert 'name="file"' in request.content.decode()
        assert _marker("local-1") in request.content.decode()
        assert '.pdf"' in request.content.decode()
        assert b"%PDF-original-bytes" in request.content
        assert b"application/pdf" in request.content
        return success([{"id": "remote-1"}])
    p = provider(handle)
    assert await p.upload_document("local-1", "论文" * 200, "paper.PDF", b"%PDF-original-bytes", "application/pdf") == {"document_id": "remote-1"}
    name = _filename("local-1", "论文" * 200, "paper.PDF")
    assert len(name.encode()) <= 240
    assert name.endswith(".pdf")
    assert len(calls) == 1


async def test_version_checked_once_and_incompatible_version_stops_before_write():
    paths = []
    def handle(request):
        paths.append(request.url.path)
        return success("1.0.0-rc3")
    p = RAGFlowProvider("https://ragflow.example", KEY, "kb-1",
                        client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    assert await p.check_version() == "v1.0.0-rc3"
    assert await p.check_version() == "v1.0.0-rc3"
    assert paths == ["/api/v1/system/version"]
    p = provider(lambda _: pytest.fail("mutation occurred"), version="v0.23.1")
    with pytest.raises(ProviderError, match="仅验证"):
        await p.upload_document("id", "title", "doc.md", b"text", "text/markdown")


@pytest.mark.parametrize("version", [None, {}, "unknown", "v1.0.0-rc30", "v1.0.0-rc3-5-gaa123"])
async def test_unknown_or_unverified_version_fails_closed(version):
    with pytest.raises(ProviderError, match="仅验证"):
        await provider(lambda _: pytest.fail("unexpected"), version=version).check_version()


@pytest.mark.parametrize("operation", ["upload", "parse"])
@pytest.mark.parametrize("status,code", [
    (None, None), (408, None), (500, None), (200, None),
    (200, 1), (200, 408), (200, 500), (200, 503), (200, 504), (200, 999),
])
async def test_ambiguous_mutation_never_retries_or_leaks_credentials(operation, status, code):
    calls = []
    def handle(request):
        calls.append(request)
        if status is None:
            raise httpx.ReadTimeout(KEY, request=request)
        if code is None:
            return httpx.Response(status, json={"error": KEY})
        return httpx.Response(status, json={"code": code, "message": KEY})
    p = provider(handle)
    with pytest.raises(ImportUncertain) as caught:
        if operation == "upload":
            await p.upload_document("id", "Title", "doc.md", b"hello", "text/markdown")
        else:
            await p.start_parsing("doc-1")
    assert KEY not in str(caught.value)
    if code is not None:
        assert caught.value.status_code == code
    assert len(calls) == 1


@pytest.mark.parametrize("status,code", [
    (401, None), (200, 101), (200, 102), (200, 400), (200, 401), (200, 403), (200, 404), (200, 409),
])
async def test_definite_rejections_are_not_uncertain_and_are_sanitized(status, code):
    p = provider(lambda _: httpx.Response(status, json={"code": code, "message": KEY}))
    with pytest.raises(ProviderError) as caught:
        await p.start_parsing("doc-1")
    assert type(caught.value) is ProviderError
    assert KEY not in str(caught.value)


@pytest.mark.parametrize("code", [408, 503, 999])
async def test_read_failure_does_not_imply_an_uncertain_write(code):
    p = provider(lambda _: httpx.Response(200, json={"code": code, "message": KEY}))
    with pytest.raises(ProviderError) as caught:
        await p.get_document("doc-1")
    assert type(caught.value) is ProviderError
    assert caught.value.status_code == code
    assert KEY not in str(caught.value)


async def test_reconcile_paginates_and_matches_complete_marker():
    pages = []
    marker = _marker("local-1")
    def handle(request):
        page = int(request.url.params["page"])
        pages.append(page)
        assert request.url.params["keywords"] == marker
        if page == 1:
            rows = [{"id": f"other-{i}", "name": f"prefix-{marker}-{i}.md"} for i in range(100)]
        else:
            rows = [{"id": "remote-1", "name": marker + "name.md"}]
        return success({"total": 101, "docs": rows})
    assert await provider(handle).reconcile_document("local-1") == {"document_id": "remote-1", "name": marker + "name.md"}
    assert pages == [1, 2]


async def test_reconcile_duplicate_marker_is_not_arbitrarily_chosen():
    name = _marker("local-1") + "name.md"
    p = provider(lambda _: success({"total": 2, "docs": [{"id": "a", "name": name}, {"id": "b", "name": name}]}))
    with pytest.raises(ProviderError, match="多个"):
        await p.reconcile_document("local-1")


async def test_reconcile_missing_is_none_but_incomplete_page_is_error():
    assert await provider(lambda _: success({"total": 0, "docs": []})).reconcile_document("local-1") is None
    with pytest.raises(ProviderError, match="未完整"):
        await provider(lambda _: success({"total": 2, "docs": []})).reconcile_document("local-1")


async def test_configure_uses_rc3_parser_id_and_component_scoped_parameters():
    config = {"GeneralChunker:SixApplesFall": {"chunk_token_num": 512}}
    def handle(request):
        assert request.method == "PATCH"
        assert request.url.path == "/api/v1/datasets/kb-1/documents/doc-1"
        payload = json.loads(request.content)
        assert payload == {"parse_type": 1, "parser_id": "general", "meta_fields": {"state": "staging"}, "parser_config": config}
        assert "chunk_method" not in payload
        return success({"id": "doc-1", "parser_id": "general", "parser_config": config})
    await provider(handle).configure_document("doc-1", "general", {"state": "staging"}, config)


async def test_configure_default_template_omits_parser_config():
    def handle(request):
        assert "parser_config" not in json.loads(request.content)
        return success({"id": "doc-1", "parser_id": "paper"})
    await provider(handle).configure_document("doc-1", "paper", {})


async def test_configure_nested_overrides_allow_server_defaults():
    requested = {"Parser:HipSignsRhyme": {"pdf": {"parse_method": "DeepDOC"}}}
    effective = {"Parser:HipSignsRhyme": {"pdf": {"parse_method": "DeepDOC", "preprocess": ["main_content"]}, "outputs": {}}}
    p = provider(lambda _: success({"id": "doc-1", "parser_id": "paper", "parser_config": effective}))
    await p.configure_document("doc-1", "paper", {}, requested)


async def test_configure_rejects_legacy_parameters_before_network():
    with pytest.raises(ProviderError, match="作用域"):
        await provider(lambda _: pytest.fail("network called")).configure_document("doc-1", "general", {}, {"chunk_token_num": 512})


async def test_configure_rejects_silently_ignored_component_parameters():
    p = provider(lambda _: success({"id": "doc-1", "parser_id": "general", "parser_config": {}}))
    with pytest.raises(ProviderError, match="未应用"):
        await p.configure_document("doc-1", "general", {}, {"Wrong:Component": {"chunk_token_num": 512}})


async def test_start_parsing_uses_documents_ids_and_accepts_null_data():
    def handle(request):
        assert request.method == "POST"
        assert request.url.path == "/api/v1/datasets/kb-1/chunks"
        assert json.loads(request.content) == {"document_ids": ["doc-1"]}
        return success()
    await provider(handle).start_parsing("doc-1")


@pytest.mark.parametrize("remote,expected", [
    ("UNSTART", "queued"), ("CREATED", "queued"), ("SCHEDULED", "queued"),
    ("RUNNING", "running"), ("STOPPING", "running"), ("COMPLETED", "completed"),
    ("FAILED", "failed"), ("STOPPED", "cancelled"),
])
async def test_status_uses_rc3_ingestion_status_and_list_endpoint(remote, expected):
    def handle(request):
        assert request.url.path == "/api/v1/datasets/kb-1/documents"
        assert request.url.params["id"] == "doc-1"
        return success({"total": 1, "docs": [{"id": "doc-1", "ingestion_status": remote, "progress": .5, "progress_msg": KEY, "chunk_count": 2}]})
    result = await provider(handle).get_document("doc-1")
    assert result["status"] == expected
    assert result["progress"] == (1 if remote == "COMPLETED" else .5)
    assert result["chunk_count"] == 2
    assert KEY not in str(result)


@pytest.mark.parametrize("raw", [{"run": "DONE"}, {"ingestion_status": "DONE"}, {"ingestion_status": []}])
async def test_legacy_or_unknown_status_never_becomes_completed(raw):
    p = provider(lambda _: success({"total": 1, "docs": [{"id": "doc-1", **raw}]}))
    with pytest.raises(ProviderError, match="状态"):
        await p.get_document("doc-1")


async def test_chunks_paginate_and_preserve_disabled_flag():
    pages = []
    def handle(request):
        assert request.url.path == "/api/v1/datasets/kb-1/documents/doc-1/chunks"
        page = int(request.url.params["page"])
        pages.append(page)
        rows = [{"id": f"chunk-{i}", "content": "正文", "document_id": "doc-1", "available": i != 0}
                for i in (range(100) if page == 1 else [100])]
        return success({"total": 101, "chunks": rows})
    chunks = await provider(handle).list_chunks("doc-1")
    assert pages == [1, 2]
    assert len(chunks) == 101
    assert chunks[0]["enabled"] is False
    assert chunks[-1]["enabled"] is True


async def test_chunks_wrong_document_fails_closed():
    p = provider(lambda _: success({"total": 1, "chunks": [{"id": "c", "content": "正文", "document_id": "other", "available": True}]}))
    with pytest.raises(ProviderError):
        await p.list_chunks("doc-1")


async def test_empty_document_whitelist_never_calls_network_even_version():
    def handle(_):
        pytest.fail("must not call network")
    p = RAGFlowProvider("https://ragflow.example/api/v1", KEY, "kb-1",
                        client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    assert await p.retrieve("question", []) == []


async def test_retrieval_restricts_documents_disables_compilation_and_filters_response():
    def handle(request):
        assert request.url.path == "/api/v1/retrieval"
        body = json.loads(request.content)
        assert body["document_ids"] == ["doc-1"]
        assert body["dataset_ids"] == ["kb-1"]
        assert body["page_size"] == 12
        assert body["knn_top_k"] == 1024
        assert "top_k" not in body
        assert body["include_knowledge_compilation"] is False
        assert body["use_kg"] is False
        common = {"document_id": "doc-1", "content": "可靠证据", "similarity": .82}
        return success({"chunks": [
            {**common, "id": "real"}, {**common, "id": "real"},
            {**common, "id": "other", "document_id": "unapproved"},
            {**common, "id": "compiled", "compile_kwd": "summary"},
            {**common, "id": "graph", "knowledge_graph_kwd": "entity"},
            {**common, "id": "dataset-summary", "scope_kwd": "dataset"},
            {**common, "id": "invalid-score", "similarity": "bad"},
        ]})
    assert await provider(handle).retrieve("question", ["doc-1", "doc-1"]) == [
        {"document_id": "doc-1", "content": "可靠证据", "score": .82, "segment_id": "real"},
    ]


@pytest.mark.parametrize("response", [httpx.Response(404), httpx.Response(200, json={"code": 404, "message": KEY}), success({"deleted": 1})])
async def test_delete_sends_single_explicit_id_and_is_404_idempotent(response):
    def handle(request):
        assert request.method == "DELETE"
        assert request.url.path == "/api/v1/datasets/kb-1/documents"
        assert json.loads(request.content) == {"ids": ["doc-1"]}
        return response
    await provider(handle).delete_document("doc-1")
