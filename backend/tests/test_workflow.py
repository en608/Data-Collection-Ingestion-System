import asyncio
import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import chat, services
from app.config import get_settings
from app.content import fingerprint
from app.db import SessionLocal, now
from app.jobs import LostLease, active_lease, claim_job, enqueue, enqueue_documents, finish
from app.knowledge import bind_verified_space
from app.models import Document, Job, Material
from app.providers.errors import ImportUncertain
from app.versions import start_version


SEED_CONTENT = "RAG 检索增强生成中的问题与答案应该保持完整，文档切分需要保留章节结构和来源信息，以便检索结果能够核对具体证据。" * 10


def events(response):
    assert response.status_code == 200, response.text
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def seed_doc(status="queued", namespace=None, remote=None):
    with SessionLocal() as db:
        job = enqueue(db, "collection", {"topic": "RAG", "count": 1})
        material = Material(namespace=namespace or get_settings().namespace, job_id=job.id,
                            title="切分资料", url="https://example.org/chunks", source_domain="example.org",
                            content=SEED_CONTENT, content_hash=f"hash-{status}-{remote}",
                            summary="切分资料", relevance_reason="正文相关", content_type="article", word_count=360,
                            quality_status="eligible", quality_notes=[])
        db.add(material)
        db.flush()
        doc = Document(namespace=namespace or get_settings().namespace, material_id=material.id,
                       title=material.title, url=material.url, content_type="article", content_hash=material.content_hash,
                       status=status, provider_document_id=remote)
        db.add(doc)
        db.flush()
        start_version(db, doc, material)
        db.commit()
        return doc.id


def test_full_demo_flow_requires_selection_and_prevents_duplicate_import(client):
    before = events(client.post("/api/chat/messages", json={"question": "什么是RAG"}))
    assert "资料不足" in before[-1]["message"]["content"]
    created = client.post("/api/collections", json={"topic": "RAG", "count": 3})
    assert created.status_code == 202
    job = created.json()
    asyncio.run(services.run_job(job["id"]))
    collection = client.get(f"/api/collections/{job['id']}").json()
    assert collection["job"]["status"] == "succeeded"
    assert len(collection["materials"]) == 3
    assert client.get("/api/documents").json() == []
    assert all("本地" in item["relevance_reason"] for item in collection["materials"])

    chosen = collection["materials"][1]["id"]
    first = client.post("/api/imports", json={"material_ids": [chosen]}).json()
    second = client.post("/api/imports", json={"material_ids": [chosen, chosen]}).json()
    assert second["skipped"] == 1
    assert second["document_ids"] == first["document_ids"]
    assert len(client.get("/api/documents").json()) == 1
    # Queued documents cannot supply evidence.
    pending = events(client.post("/api/chat/messages", json={"question": "文档切分应该怎么做"}))
    assert pending[-1]["message"]["sources"] == []
    asyncio.run(services.run_job(first["job"]["id"]))
    ready = client.get("/api/documents").json()[0]
    assert ready["status"] == "ready"
    preview = client.get(f"/api/documents/{ready['id']}/chunks").json()
    assert preview["engine"] == "demo" and preview["total"] == ready["chunk_count"]
    assert all(part["content"] for part in preview["items"])
    answer = events(client.post("/api/chat/messages", json={"question": "文档切分应该怎么做"}))[-1]["message"]
    assert answer["sources"] and answer["sources"][0]["document_id"] == ready["id"]
    assert "演示" in answer["content"]

    removal = client.delete(f"/api/documents/{ready['id']}").json()
    assert client.get(f"/api/documents/{ready['id']}/chunks").status_code == 409
    # Tombstone applies before remote deletion finishes.
    assert asyncio.run(chat.retrieve_sources("文档切分")) == []
    asyncio.run(services.run_job(removal["job"]["id"]))
    assert client.get("/api/documents").json() == []


def test_demo_reports_partial_instead_of_inventing_more_sources(client):
    response = client.post("/api/collections", json={"topic": "任意主题", "count": 15}).json()
    asyncio.run(services.run_job(response["id"]))
    result = client.get(f"/api/collections/{response['id']}").json()
    assert result["job"]["status"] == "partial"
    assert len(result["materials"]) == 12
    assert "演示" in result["job"]["message"]


def test_mode_namespaces_do_not_mix(client, monkeypatch):
    seed_doc("ready", remote="demo:1")
    assert len(client.get("/api/documents").json()) == 1
    monkeypatch.setattr(get_settings(), "app_mode", "live")
    assert client.get("/api/documents").json() == []
    assert asyncio.run(chat.retrieve_sources("切分资料")) == []


def test_live_config_does_not_fallback_to_demo(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "app_mode", "live")
    monkeypatch.setattr(get_settings(), "tavily_api_key", "")
    response = client.post("/api/collections", json={"topic": "真实主题", "count": 2})
    assert response.status_code == 503
    assert "TAVILY_API_KEY" in response.json()["detail"]
    assert client.get("/api/collections").json() == []


@pytest.mark.asyncio
async def test_local_whitelist_protects_against_ignored_remote_filters(monkeypatch):
    monkeypatch.setattr(get_settings(), "app_mode", "live")
    approved = seed_doc("ready", remote="remote-ready")
    seed_doc("indexing", remote="remote-pending")

    class FakeRAGFlow:
        async def retrieve(self, query, document_ids, top_k):
            assert document_ids == ["remote-ready"]
            return [{"document_id": "remote-ready", "segment_id": "s1", "content": "完整证据", "score": 0.8},
                    {"document_id": "remote-pending", "content": "未批准的证据", "score": 0.99},
                    {"document_id": "foreign-document", "content": "别的资料", "score": 1}]

    monkeypatch.setattr(chat, "ragflow", lambda: FakeRAGFlow())
    sources = await chat.retrieve_sources("切分" * 1000)
    assert len(sources) == 1 and sources[0]["document_id"] == approved


@pytest.mark.asyncio
async def test_deletion_during_remote_retrieval_removes_evidence(monkeypatch):
    monkeypatch.setattr(get_settings(), "app_mode", "live")
    local_id = seed_doc("ready", remote="remote-ready")

    class FakeRAGFlow:
        async def retrieve(self, query, document_ids, top_k):
            assert document_ids == ["remote-ready"]
            services.update_doc(local_id, status="deleting")
            return [{"document_id": "remote-ready", "segment_id": "s1", "content": "过时证据", "score": 1}]

    monkeypatch.setattr(chat, "ragflow", lambda: FakeRAGFlow())
    assert await chat.retrieve_sources("切分") == []


class FakeImport:
    def __init__(self, uncertain=False, empty=False):
        self.created = 0
        self.parsed = 0
        self.uncertain, self.empty = uncertain, empty
        self.configurations = []

    async def upload_document(self, local_id, title, filename, content, mime):
        self.created += 1
        assert filename.endswith(".md")
        assert isinstance(content, bytes) and SEED_CONTENT.encode() in content
        assert mime == "text/markdown"
        if self.uncertain:
            raise ImportUncertain("创建超时，结果待核对")
        return {"document_id": "remote"}

    async def reconcile_document(self, local_id):
        return None

    async def configure_document(self, document_id, parser_id, metadata, parser_config=None):
        assert document_id == "remote"
        assert parser_id == "general"
        self.configurations.append(metadata)

    async def start_parsing(self, document_id):
        assert document_id == "remote"
        self.parsed += 1

    async def get_document(self, document_id):
        return {"document_id": document_id, "status": "completed", "progress": 1,
                "error": None, "chunk_count": 0 if self.empty else 1}

    async def list_chunks(self, doc_id):
        return [] if self.empty else [{"id": "chunk-1", "content": SEED_CONTENT,
                                      "enabled": True, "document_id": doc_id}]


@pytest.mark.asyncio
async def test_import_timeout_reconciles_without_duplicate_post(monkeypatch):
    monkeypatch.setattr(get_settings(), "app_mode", "live")
    local_id = seed_doc()
    provider = FakeImport(uncertain=True)
    monkeypatch.setattr(services, "ragflow", lambda: provider)
    await services.import_one(local_id)
    assert services.doc_snapshot(local_id)["status"] == "uncertain"
    await services.import_one(local_id)
    assert provider.created == 1


@pytest.mark.asyncio
async def test_indexing_requires_nonempty_evidence_before_ready(monkeypatch):
    monkeypatch.setattr(get_settings(), "app_mode", "live")
    local_id = seed_doc()
    provider = FakeImport(empty=True)
    monkeypatch.setattr(services, "ragflow", lambda: provider)
    await services.import_one(local_id)
    assert services.doc_snapshot(local_id)["status"] == "failed"
    assert provider.created == 1 and provider.parsed == 1
    assert len(provider.configurations) == 1


@pytest.mark.asyncio
async def test_successful_import_sets_ready_after_chunk_check(monkeypatch):
    monkeypatch.setattr(get_settings(), "app_mode", "live")
    local_id = seed_doc()
    provider = FakeImport()
    monkeypatch.setattr(services, "ragflow", lambda: provider)
    await services.import_one(local_id)
    assert services.doc_snapshot(local_id)["status"] == "ready"
    assert provider.created == 1 and provider.parsed == 1
    assert len(provider.configurations) == 1


def test_late_import_cannot_resurrect_deleted_document():
    local_id = seed_doc("deleting")
    services.update_doc(local_id, status="ready", provider_document_id="late-remote", chunk_count=2)
    snapshot = services.doc_snapshot(local_id)
    assert snapshot["status"] == "deleting"
    assert snapshot["provider_document_id"] == "late-remote"


def test_job_lease_fences_stale_worker():
    with SessionLocal() as db:
        job = enqueue(db, "import", {"document_ids": []})
        db.commit()
        id_ = job.id
    assert claim_job("first") == id_
    assert claim_job("second") is None
    with SessionLocal() as db:
        db.get(Job, id_).lease_until = now() - timedelta(seconds=1)
        db.commit()
    assert claim_job("second") == id_
    token = active_lease.set((id_, "first"))
    try:
        with pytest.raises(LostLease):
            finish(id_, "failed", "stale writer")
    finally:
        active_lease.reset(token)
    with SessionLocal() as db:
        assert db.get(Job, id_).lease_owner == "second"
        assert db.get(Job, id_).status == "running"


def test_citation_validator_rejects_invented_or_missing_ids():
    sources = [{"id": "1"}]
    assert chat.validate_answer("事实 [1]", sources) == "事实 [1]"
    assert "没有发布" in chat.validate_answer("事实 [2]", sources)
    assert "没有发布" in chat.validate_answer("没有引用的答案", sources)


def test_service_token_and_input_validation(client, monkeypatch):
    assert client.post("/api/collections", json={"topic": " ", "count": 50}).status_code == 422
    monkeypatch.setattr(get_settings(), "service_token", "test-access")
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/documents").status_code == 401
    assert client.get("/api/documents", headers={"Authorization": "Bearer test-access"}).status_code == 200


def test_failed_remote_import_retry_rebuilds_existing_document(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "app_mode", "live")
    monkeypatch.setattr(get_settings(), "ragflow_api_base", "https://example.org/api/v1")
    monkeypatch.setattr(get_settings(), "ragflow_dataset_id", "test")
    monkeypatch.setattr(get_settings(), "ragflow_api_key", "test")
    with SessionLocal.begin() as db:
        bind_verified_space(db, get_settings())
    local_id = seed_doc("failed", remote="remote")

    provider = FakeImport()
    monkeypatch.setattr(services, "ragflow", lambda: provider)
    response = client.post(f"/api/documents/{local_id}/retry")
    assert response.status_code == 202
    assert client.post(f"/api/documents/{local_id}/retry").status_code == 409
    asyncio.run(services.run_job(response.json()["job"]["id"]))
    assert services.doc_snapshot(local_id)["status"] == "ready"
    assert provider.parsed == 1 and provider.created == 0


@pytest.mark.asyncio
async def test_reparse_timeout_never_blindly_repeats_start(monkeypatch):
    monkeypatch.setattr(get_settings(), "app_mode", "live")
    local_id = seed_doc("indexing", remote="remote")
    services.update_doc(local_id, reindex_requested=True)

    class Reindex(FakeImport):
        remote_status = "completed"

        async def start_parsing(self, document_id):
            self.parsed += 1
            raise ImportUncertain("解析提交结果待核对")

        async def get_document(self, document_id):
            result = await super().get_document(document_id)
            result["status"] = self.remote_status
            return result

    provider = Reindex()
    monkeypatch.setattr(services, "ragflow", lambda: provider)
    await services.import_one(local_id)
    assert services.doc_snapshot(local_id)["status"] == "uncertain"
    await services.import_one(local_id)
    # The previous successful run cannot confirm a timed-out reparse.
    assert services.doc_snapshot(local_id)["status"] == "uncertain"
    provider.remote_status = "running"
    assert await services.import_one(local_id) is True
    assert services.doc_snapshot(local_id)["status"] == "indexing"
    provider.remote_status = "completed"
    await services.import_one(local_id)
    assert services.doc_snapshot(local_id)["status"] == "ready"
    assert provider.parsed == 1 and provider.created == 0


@pytest.mark.asyncio
async def test_uncertain_creation_cannot_claim_remote_deletion_succeeded(monkeypatch):
    monkeypatch.setattr(get_settings(), "app_mode", "live")
    local_id = seed_doc("deleting")
    services.update_doc(local_id, indexing_started_at=now(), upload_attempted=True, upload_uncertain=True)
    provider = FakeImport()
    monkeypatch.setattr(services, "ragflow", lambda: provider)
    with SessionLocal() as db:
        job = enqueue_documents(db, "delete", [db.get(Document, local_id)])
        db.commit()
        job_id = job.id
    await services.delete_documents(job_id)
    assert services.doc_snapshot(local_id)["status"] == "delete_failed"
    assert await chat.retrieve_sources("切分") == []


def test_dedup_preserves_changed_numbers_and_code_indentation():
    assert fingerprint("if valid:\n    return True\nreturn False") != fingerprint("if valid:\n    return True\n    return False")
    with SessionLocal() as db:
        job = enqueue(db, "collection", {"topic": "Benchmark", "count": 2})
        db.commit()
        job_id = job.id
    template = "# Benchmark\nYear: {year}\nLatency: {latency} ms\nAccuracy: {accuracy}%\n" + (
        "The benchmark measures retrieval with the same corpus and fixed execution configuration. " * 4
    )
    first = {"url": "https://example.org/old", "title": "Benchmark", "content": template.format(year=2024, latency=120, accuracy=87)}
    second = {"url": "https://example.org/new", "title": "Benchmark", "content": template.format(year=2025, latency=40, accuracy=96)}
    assert services.save_material(job_id, first, "Benchmark")
    assert services.save_material(job_id, second, "Benchmark")
    assert not services.save_material(job_id, second, "Benchmark")
    with SessionLocal() as db:
        rows = db.scalars(select(Material).where(Material.job_id == job_id)).all()
        assert len(rows) == 2
        assert any(row.quality_notes for row in rows)


def test_live_collection_requires_target_knowledge_configuration(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "app_mode", "live")
    monkeypatch.setattr(get_settings(), "tavily_api_key", "configured")
    monkeypatch.setattr(get_settings(), "ragflow_dataset_id", "")
    response = client.post("/api/collections", json={"topic": "机器学习", "count": 2})
    assert response.status_code == 503
    assert "先配置" in response.json()["detail"]
    assert client.get("/api/collections").json() == []
