import json

import httpx
import pytest

from app import check_ragflow as diagnostics
from app.config import Settings


KEY = "diagnostic-secret-must-not-appear"


def settings(**overrides):
    return Settings(_env_file=None, app_mode="demo", ragflow_api_base="https://ragflow.example/api/v1",
                    ragflow_api_key=KEY, ragflow_dataset_id="dataset-1", **overrides)


def response(data):
    return httpx.Response(200, json={"code": 0, "data": data})


async def run(handler, configured=None):
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        return await diagnostics.check_ragflow(configured or settings(), client=client)


async def test_success_checks_public_version_then_authenticated_exact_dataset_and_documents():
    requests = []
    def handler(request):
        requests.append(request)
        assert request.method == "GET"
        assert request.headers["authorization"] == f"Bearer {KEY}"
        if request.url.path.endswith("/system/version"):
            return response("v1.0.0-rc3")
        if request.url.path.endswith("/datasets/dataset-1"):
            return response({"id": "dataset-1", "name": "Do not echo dataset data"})
        assert request.url.path == "/api/v1/datasets/dataset-1/documents"
        assert dict(request.url.params) == {"page": "1", "page_size": "1"}
        return response({"docs": [{"id": "private-document", "name": KEY}], "total": 7})
    report = await run(handler)
    assert report == {"status": "ok", "version": "v1.0.0-rc3", "document_count": 7,
                      "steps": [{"name": name, "status": "ok"} for name in ("configuration", "version", "dataset", "documents")]}
    assert len(requests) == 3
    output = json.dumps(report)
    assert KEY not in output and "private-document" not in output


async def test_empty_dataset_is_successful_access_not_missing_permissions():
    def handler(request):
        if request.url.path.endswith("/version"):
            return response("1.0.0-rc3")
        if request.url.path.endswith("/documents"):
            return response({"docs": [], "total": 0})
        return response({"id": "dataset-1"})
    report = await run(handler)
    assert report["status"] == "ok" and report["document_count"] == 0


async def test_demo_missing_config_is_explicit_and_never_calls_network():
    configured = Settings(_env_file=None, app_mode="demo", ragflow_api_base="", ragflow_api_key=" ", ragflow_dataset_id="")
    report = await run(lambda _: pytest.fail("missing configuration must not call network"), configured)
    assert report["status"] == "error"
    assert report["missing_config"] == ["RAGFLOW_API_BASE", "RAGFLOW_API_KEY", "RAGFLOW_DATASET_ID"]
    assert all(name in report["message"] for name in report["missing_config"])


@pytest.mark.parametrize("version", ["v0.27.0", "v1.0.0-rc2", "unknown", {"version": "v1.0.0-rc3"}])
async def test_unsupported_version_stops_before_dataset_access(version):
    requests = []
    def handler(request):
        requests.append(request)
        return response(version)
    report = await run(handler)
    assert report["status"] == "error" and report["steps"][-1]["name"] == "version"
    assert len(requests) == 1 and "v1.0.0-rc3" in report["message"]


@pytest.mark.parametrize("failure", ["http401", "business109", "business102", "timeout", "invalid-json"])
async def test_dataset_failures_are_actionable_and_do_not_leak_upstream_data(failure):
    requests = []
    def handler(request):
        requests.append(request)
        if request.url.path.endswith("/version"):
            return response("v1.0.0-rc3")
        if failure == "http401":
            return httpx.Response(401, text=KEY)
        if failure.startswith("business"):
            return httpx.Response(200, json={"code": int(failure[8:]), "message": KEY})
        if failure == "timeout":
            raise httpx.ReadTimeout(KEY, request=request)
        return httpx.Response(200, text=KEY)
    report = await run(handler)
    assert report["status"] == "error" and report["steps"][-1] == {"name": "dataset", "status": "error"}
    assert "RAGFLOW_API_KEY" in report["message"]
    assert KEY not in json.dumps(report) and len(requests) == 2


@pytest.mark.parametrize("dataset", [{"id": "wrong-dataset"}, [{"id": "dataset-1"}], {}, None])
async def test_dataset_response_must_match_requested_id_exactly(dataset):
    def handler(request):
        return response("v1.0.0-rc3" if request.url.path.endswith("/version") else dataset)
    report = await run(handler)
    assert report["status"] == "error" and report["steps"][-1]["name"] == "dataset"


@pytest.mark.parametrize("listing", [None, {"docs": [], "total": "0"}, {"docs": [], "total": True},
                                     {"docs": [], "total": -1}, {"docs": ["bad"], "total": 1},
                                     {"docs": [{}], "total": 0}, {"data": [], "total": 0}])
async def test_document_list_requires_current_pagination_contract(listing):
    def handler(request):
        if request.url.path.endswith("/version"):
            return response("v1.0.0-rc3")
        return response(listing if request.url.path.endswith("/documents") else {"id": "dataset-1"})
    report = await run(handler)
    assert report["status"] == "error" and report["steps"][-1]["name"] == "documents"


async def test_version_and_dataset_success_do_not_hide_document_permission_failure():
    def handler(request):
        if request.url.path.endswith("/version"):
            return response("v1.0.0-rc3")
        if request.url.path.endswith("/documents"):
            return httpx.Response(200, json={"code": 108, "message": KEY})
        return response({"id": "dataset-1"})
    report = await run(handler)
    assert report["status"] == "error" and "文档读取权限" in report["message"]
    assert KEY not in json.dumps(report)


@pytest.mark.parametrize("ok,exit_code", [(True, 0), (False, 1)])
def test_cli_json_and_exit_codes(monkeypatch, capsys, ok, exit_code):
    report = {"status": "ok" if ok else "error", "steps": [], "message": "诊断结果"}
    async def check():
        return report
    monkeypatch.setattr(diagnostics, "check_ragflow", check)
    assert diagnostics.main() == exit_code
    captured = capsys.readouterr()
    assert json.loads(captured.out) == report and not captured.err


async def test_bad_settings_never_echo_raw_validation_exception(monkeypatch):
    def broken():
        raise ValueError(KEY)
    monkeypatch.setattr(diagnostics, "get_settings", broken)
    report = await diagnostics.check_ragflow()
    assert report["status"] == "error" and KEY not in json.dumps(report)
