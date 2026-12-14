"""Configuration, workers and ordinary requests cannot initialize a Dataset."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier

import httpx
import pytest
from sqlalchemy import event, select

from app import bind_space, main, services
from app.config import get_settings
from app.db import SessionLocal, engine
from app.knowledge import BindingError, bind_verified_space
from app.models import Conversation, Job, KnowledgeSpace

SECRET = "binding-key-not-for-display"


@pytest.fixture
def target(monkeypatch):
    settings = get_settings()
    for key, value in {
        "app_mode": "live", "knowledge_space_id": "isolated-binding-test",
        "ragflow_api_base": "https://ragflow.invalid/proxy/api/v1/",
        "ragflow_api_key": SECRET, "ragflow_dataset_id": "dataset-a",
        "tavily_api_key": "test-search", "llm_api_base": "https://llm.invalid",
        "llm_api_key": "test-llm", "llm_model": "test-model",
    }.items():
        monkeypatch.setattr(settings, key, value)
    return settings


def test_config_polling_is_read_only_and_runtime_paths_cannot_bind(client, target, monkeypatch):
    statements = []

    def record(_conn, _cursor, sql, *_args):
        statements.append(sql.lstrip().split()[0])

    event.listen(engine, "before_cursor_execute", record)
    try:
        for dataset in ("dataset-a", "dataset-b"):
            monkeypatch.setattr(target, "ragflow_dataset_id", dataset)
            response = client.get("/api/config")
            assert response.status_code == 200
            data = response.json()
            assert data["binding"] == {"status": "unbound", "verified_at": None}
            assert data["capabilities"]["knowledge"] is False
            assert "app.bind_space" in data["binding_error"]
            assert dataset not in response.text and SECRET not in response.text
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert statements and set(statements) == {"SELECT"}

    find_spec = main.importlib.util.find_spec
    monkeypatch.setattr(main.importlib.util, "find_spec", lambda name: True if name == "crawl4ai" else find_spec(name))
    for path, body in [
        ("/api/chat/messages", {"question": "什么是 RAG？"}),
        ("/api/collections", {"topic": "RAG", "count": 1}),
        ("/api/imports", {"material_ids": ["absent"]}),
    ]:
        response = client.post(path, json=body)
        assert response.status_code == 409 and "app.bind_space" in response.json()["detail"]
    with pytest.raises(BindingError, match="app.bind_space"):
        services.ragflow()
    assert client.get("/api/documents").json() == []
    with SessionLocal() as db:
        for model in (KnowledgeSpace, Job, Conversation):
            assert db.scalar(select(model)) is None


async def initialize(*, fail=None, yes=True):
    paths = []

    def respond(request):
        assert request.method == "GET"
        paths.append(request.url.path)
        if request.url.path.endswith("/version"):
            data = "v1.0.0-rc2" if fail == "version" else "v1.0.0-rc3"
        elif request.url.path.endswith("/documents"):
            if fail == "documents":
                return httpx.Response(403, text=SECRET)
            data = {"total": 0, "docs": []}
        else:
            data = {"id": "wrong" if fail == "dataset" else "dataset-a"}
        return httpx.Response(200, json={"code": 0, "data": data})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as remote:
        report = await bind_space.initialize_space(yes=yes, client=remote)
    assert SECRET not in json.dumps(report)
    return report, paths


@pytest.mark.parametrize("fail", ["version", "dataset", "documents"])
async def test_incomplete_diagnostics_never_touch_database(target, monkeypatch, fail):
    monkeypatch.setattr("app.db.init_db", lambda: pytest.fail("failed probe must not initialize the database"))
    report, _ = await initialize(fail=fail)
    assert report["status"] == "error" and report["steps"][-1]["name"] == fail
    with SessionLocal() as db:
        assert db.get(KnowledgeSpace, target.namespace) is None


async def test_confirmation_precedes_network_and_does_not_show_credentials(target, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda: "no")
    report, paths = await initialize(yes=False)
    assert report["status"] == "cancelled" and paths == []
    prompt = capsys.readouterr().err
    assert SECRET not in prompt and target.knowledge_space_id in prompt and target.ragflow_dataset_id in prompt
    with SessionLocal() as db:
        assert db.get(KnowledgeSpace, target.namespace) is None


async def test_binding_checks_target_and_preserves_success_across_failures(client, target, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda: "yes")
    report, paths = await initialize(yes=False)
    assert paths == ["/proxy/api/v1/system/version", "/proxy/api/v1/datasets/dataset-a",
                     "/proxy/api/v1/datasets/dataset-a/documents"]
    assert report["status"] == "ok"
    state = client.get("/api/config").json()["binding"]
    assert state == report["binding"]
    assert state["status"] == "bound" and state["verified_at"].endswith("Z")
    assert services.ragflow().dataset_id == target.ragflow_dataset_id
    failed, _ = await initialize(fail="documents")
    assert failed["status"] == "error"
    assert client.get("/api/config").json()["binding"] == state

    monkeypatch.setattr(target, "ragflow_api_base", "https://other.invalid/api/v1")
    conflict, _ = await initialize()
    assert conflict["status"] == "error" and "已绑定其他" in conflict["message"]
    changed = client.get("/api/config").json()
    assert changed["binding"] == {"status": "conflict", "verified_at": None}
    assert changed["capabilities"]["knowledge"] is False
    with pytest.raises(BindingError, match="已绑定其他"):
        services.ragflow()
    assert client.post("/api/chat/messages", json={"question": "什么是 RAG？"}).status_code == 409
    with SessionLocal() as db:
        saved = db.get(KnowledgeSpace, target.namespace)
        assert saved.provider_base == "https://ragflow.invalid/proxy"
        assert saved.verified_at.isoformat(timespec="milliseconds") + "Z" == state["verified_at"]


async def test_legacy_binding_remains_valid_and_can_be_reverified_after_key_rotation(client, target, monkeypatch):
    with SessionLocal.begin() as db:
        db.add(KnowledgeSpace(namespace=target.namespace, provider_base="https://ragflow.invalid/proxy",
                              name="已有空间", provider_dataset_id=target.ragflow_dataset_id))
    monkeypatch.setattr(target, "ragflow_api_key", "rotated-test-key")
    config = client.get("/api/config").json()
    assert config["binding"] == {"status": "bound", "verified_at": None}
    assert config["capabilities"]["knowledge"] is True
    assert services.ragflow().dataset_id == "dataset-a"
    report, _ = await initialize()
    assert report["status"] == "ok"
    with SessionLocal() as db:
        space = db.get(KnowledgeSpace, target.namespace)
        assert space.name == "已有空间" and space.verified_at is not None


@pytest.mark.parametrize("placeholder", [False, True])
def test_concurrent_different_targets_never_overwrite_each_other(target, placeholder):
    if placeholder:
        with SessionLocal.begin() as db:
            db.add(KnowledgeSpace(namespace=target.namespace, name="旧版预留空间"))
    barrier = Barrier(2)

    def write(dataset):
        settings = target.model_copy(update={"ragflow_dataset_id": dataset})
        with SessionLocal.begin() as db:
            barrier.wait(timeout=5)
            try:
                return bind_verified_space(db, settings).provider_dataset_id
            except BindingError:
                return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(write, ["dataset-a", "dataset-b"]))
    assert results.count(None) == 1
    with SessionLocal() as db:
        winner = db.get(KnowledgeSpace, target.namespace)
        assert winner.provider_dataset_id == next(value for value in results if value)


def test_cli_rejects_missing_configuration_without_prompt_or_database(target, monkeypatch, capsys):
    monkeypatch.setattr(target, "ragflow_dataset_id", "")
    monkeypatch.setattr("builtins.input", lambda: pytest.fail("missing configuration cannot be confirmed"))
    assert bind_space.main([]) == 1
    captured = capsys.readouterr()
    assert not captured.err and SECRET not in captured.out
    assert json.loads(captured.out)["missing_config"] == ["RAGFLOW_DATASET_ID"]


def test_cli_explicit_noninteractive_binding_reports_local_failure_without_leaking_detail(target, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda: pytest.fail("explicit --yes cannot require input"))

    async def check(settings, *, client):
        assert settings.namespace == target.namespace
        return {"status": "ok", "steps": []}

    def fail():
        raise RuntimeError(SECRET)

    monkeypatch.setattr(bind_space, "check_ragflow", check)
    monkeypatch.setattr("app.db.init_db", fail)
    assert bind_space.main(["--yes"]) == 1
    captured = capsys.readouterr()
    assert not captured.err and SECRET not in captured.out
    assert json.loads(captured.out)["status"] == "error"
    with SessionLocal() as db:
        assert db.get(KnowledgeSpace, target.namespace) is None
