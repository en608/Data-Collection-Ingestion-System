"""Real-service entry points cannot be turned into sample providers by configuration."""
import json

import pytest
from sqlalchemy import func, select

from app import chat, demo, main
from app.config import Settings, get_settings
from app.db import SessionLocal, now
from app.jobs import claim_job
from app.knowledge import bind_verified_space
from app.models import Conversation, Document, Job, Material, Message, Topic, WorkerHeartbeat


PROVIDER_KEYS = (
    "TAVILY_API_KEY", "RAGFLOW_API_BASE", "RAGFLOW_DATASET_ID", "RAGFLOW_API_KEY",
    "LLM_API_BASE", "LLM_API_KEY", "LLM_MODEL",
)


def runtime_settings(monkeypatch, tmp_path, *, env_mode=None, file_mode=None):
    config_file = tmp_path / "runtime.env"
    config_file.write_text(f"APP_MODE={file_mode}\n" if file_mode else "", encoding="utf-8")
    monkeypatch.setitem(Settings.model_config, "env_file", config_file)
    if env_mode is None:
        monkeypatch.delenv("APP_MODE", raising=False)
    else:
        monkeypatch.setenv("APP_MODE", env_mode)
    for key in PROVIDER_KEYS:
        monkeypatch.setenv(key, "")
    # Bypass only the process cache populated by conftest's explicit demo fixture.
    # This executes the actual production settings factory, with normal env loading.
    return get_settings.__wrapped__()


@pytest.mark.parametrize("env_mode,file_mode", [(None, None), ("demo", None), (None, "demo")])
def test_runtime_factory_always_uses_real_services(monkeypatch, tmp_path, env_mode, file_mode):
    settings = runtime_settings(monkeypatch, tmp_path, env_mode=env_mode, file_mode=file_mode)
    assert settings.app_mode == "live"
    assert settings.namespace == f"ragflow:{settings.knowledge_space_id}"
    assert set(settings.missing()) == set(PROVIDER_KEYS)
    if env_mode is None and file_mode is None:
        assert Settings(_env_file=None).app_mode == "live"


@pytest.fixture
def production(monkeypatch, tmp_path):
    configured = runtime_settings(monkeypatch, tmp_path, env_mode="demo", file_mode="demo")
    shared = get_settings()
    for field, value in configured.model_dump().items():
        monkeypatch.setattr(shared, field, value)
    find_spec = main.importlib.util.find_spec
    monkeypatch.setattr(main.importlib.util, "find_spec", lambda name: None if name == "crawl4ai" else find_spec(name))
    return shared


def configure_knowledge(monkeypatch, settings):
    for key, value in {
        "ragflow_api_base": "https://ragflow.invalid/api/v1",
        "ragflow_dataset_id": "production-test-dataset",
        "ragflow_api_key": "test-ragflow-key",
    }.items():
        monkeypatch.setattr(settings, key, value)


def configure_llm(monkeypatch, settings):
    for key, value in {
        "llm_api_base": "https://llm.invalid/v1",
        "llm_api_key": "test-llm-key",
        "llm_model": "test-model",
    }.items():
        monkeypatch.setattr(settings, key, value)


def test_missing_credentials_and_dependencies_are_not_reported_as_ready(client, production, monkeypatch):
    for key in PROVIDER_KEYS:
        monkeypatch.setattr(production, key.lower(), " \t ")
    response = client.get("/api/config")
    assert response.status_code == 200
    data = response.json()
    assert data["mode"] == "live"
    assert data["knowledge_engine"] == "ragflow"
    assert data["capabilities"] == {"search": False, "crawl": False, "knowledge": False, "llm": False}
    assert set(data["missing_config"]) == {*PROVIDER_KEYS, "CRAWL4AI_DEPENDENCY"}
    assert data["worker"]["online"] is False
    assert client.get("/api/health").json()["mode"] == "live"


def test_collection_requires_each_real_dependency_and_never_queues_samples(client, production, monkeypatch):
    def samples_are_forbidden(*args, **kwargs):
        pytest.fail("A production request must not use sample documents")

    monkeypatch.setattr(demo, "corpus", samples_are_forbidden)
    body = {"topic": "RAG", "count": 2}
    missing_search = client.post("/api/collections", json=body)
    assert missing_search.status_code == 503
    assert "TAVILY_API_KEY" in missing_search.json()["detail"]
    monkeypatch.setattr(production, "tavily_api_key", "test-search-key")
    missing_knowledge = client.post("/api/collections", json=body)
    assert missing_knowledge.status_code == 503
    assert "RAGFLOW_DATASET_ID" in missing_knowledge.json()["detail"]
    configure_knowledge(monkeypatch, production)
    missing_crawler = client.post("/api/collections", json=body)
    assert missing_crawler.status_code == 503
    assert "Crawl4AI" in missing_crawler.json()["detail"]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Job)) == 0
        assert db.scalar(select(func.count()).select_from(Material)) == 0


def test_chat_requires_real_knowledge_and_generation_configuration(client, production, monkeypatch):
    missing_knowledge = client.post("/api/chat/messages", json={"question": "什么是 RAG？"})
    assert missing_knowledge.status_code == 503
    assert "RAGFLOW_API_BASE" in missing_knowledge.json()["detail"]
    configure_knowledge(monkeypatch, production)
    with SessionLocal.begin() as db:
        bind_verified_space(db, production)
    missing_llm = client.post("/api/chat/messages", json={"question": "什么是 RAG？"})
    assert missing_llm.status_code == 503
    assert all(key in missing_llm.json()["detail"] for key in ("LLM_API_BASE", "LLM_API_KEY", "LLM_MODEL"))
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Conversation)) == 0
        assert db.scalar(select(func.count()).select_from(Message)) == 0


def test_old_sample_data_stays_hidden_and_cannot_supply_a_real_answer(client, production, monkeypatch):
    configure_knowledge(monkeypatch, production)
    configure_llm(monkeypatch, production)
    with SessionLocal() as db:
        bind_verified_space(db, production)
        job = Job(namespace="demo", kind="collection", payload={"topic": "RAG", "count": 1})
        db.add(job)
        db.flush()
        material = Material(namespace="demo", job_id=job.id, title="旧测试资料", url="https://example.org/test",
                            source_domain="example.org", content="仅用于测试的 RAG 资料", content_hash="old-demo-hash",
                            summary="旧样例", relevance_reason="测试夹具", content_type="article", word_count=20)
        conversation = Conversation(namespace="demo", title="旧样例对话")
        db.add_all([material, conversation, Topic(namespace="demo", name="旧样例主题", normalized_name="旧样例主题"),
                    WorkerHeartbeat(id="old-demo-worker", namespace="demo", last_seen=now())])
        db.flush()
        document = Document(namespace="demo", material_id=material.id, title=material.title, url=material.url,
                            content_type="article", content_hash=material.content_hash, status="ready", provider_document_id="demo:old")
        db.add_all([document, Message(conversation_id=conversation.id, role="assistant", content="旧样例回答", sources=[])])
        db.commit()
        ids = {"collections": job.id, "jobs": job.id, "materials": material.id, "documents": document.id, "conversations": conversation.id}

    def external_or_sample_calls_are_forbidden(*args, **kwargs):
        pytest.fail("An empty real knowledge space must not call retrieval, generation or sample answers")

    monkeypatch.setattr(chat, "ragflow", external_or_sample_calls_are_forbidden)
    monkeypatch.setattr(demo, "answer", external_or_sample_calls_are_forbidden)
    from app.providers import llm
    monkeypatch.setattr(llm, "LLMProvider", external_or_sample_calls_are_forbidden)

    for endpoint in ("collections", "documents", "conversations", "topics"):
        assert client.get(f"/api/{endpoint}").json() == []
    for endpoint, identifier in ids.items():
        assert client.get(f"/api/{endpoint}/{identifier}").status_code == 404
    config = client.get("/api/config").json()
    assert config["counts"] == {"materials": 0, "documents": 0, "ready": 0}
    assert config["worker"]["online"] is False
    assert claim_job("production-worker") is None

    response = client.post("/api/chat/messages", json={"question": "什么是 RAG？"})
    assert response.status_code == 200
    frames = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    answer = frames[-1]["message"]
    assert answer["content"] == chat.NO_EVIDENCE
    assert answer["sources"] == []
    with SessionLocal() as db:
        assert db.get(Document, ids["documents"]).status == "ready"  # Old data is preserved, not migrated or deleted.
        assert db.get(Job, ids["jobs"]).status == "queued"
        live_conversation = db.scalar(select(Conversation).where(Conversation.namespace == production.namespace))
        assert live_conversation is not None
        assert live_conversation.id != ids["conversations"]
