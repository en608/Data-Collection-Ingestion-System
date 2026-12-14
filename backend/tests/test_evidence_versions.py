"""Exercise authorization, revisions and reply publication through the real HTTP routes."""
import asyncio
import hashlib
import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import chat, services
from app.config import get_settings
from app.db import SessionLocal, now
from app.jobs import enqueue
from app.knowledge import bind_verified_space
from app.maintenance import cleanup_expired_materials
from app.models import Document, DocumentVersion, Job, Material, Message
from app.providers.llm import LLMProvider


BODY = "图神经网络在学习节点表示时，通过汇总相邻节点的信息，更新网络中的节点特征。" * 9


class Library:
    def __init__(self):
        self.uploads = []
        self.deletions = []
        self.result = '{"status":"answered","claims":[{"text":"节点汇总相邻节点信息。","citations":["2"]}]}'
        self.during_generation = None

    async def upload_document(self, marker, *args):
        self.uploads.append(marker)
        return {"document_id": f"remote-{len(self.uploads)}"}

    async def configure_document(self, *args):
        pass

    async def start_parsing(self, *args):
        pass

    async def get_document(self, remote):
        return {"document_id": remote, "status": "completed"}

    async def list_chunks(self, remote):
        return [{"id": remote + "/1", "content": BODY, "enabled": True}]

    async def delete_document(self, remote):
        self.deletions.append(remote)

    async def retrieve(self, question, document_ids, top_k):
        assert len(document_ids) == 1
        remote = document_ids[0]
        return [{"document_id": remote, "segment_id": remote + "/" + str(i),
                 "content": excerpt, "score": 1 / i}
                for i, excerpt in enumerate(["节点表示", BODY], 1)]


@pytest.fixture
def library(monkeypatch):
    cfg = get_settings()
    for name, value in dict(app_mode="live", ragflow_api_base="https://knowledge.invalid",
                            ragflow_dataset_id="test", ragflow_api_key="fixture",
                            llm_api_base="https://llm.invalid", llm_api_key="fixture", llm_model="test").items():
        monkeypatch.setattr(cfg, name, value)
    with SessionLocal.begin() as db:
        bind_verified_space(db, cfg)
    lib = Library()

    async def stream(self, **kwargs):
        if lib.during_generation:
            lib.during_generation()
        if lib.result is None:
            raise RuntimeError("model offline")
        yield lib.result

    monkeypatch.setattr(LLMProvider, "stream", stream)
    monkeypatch.setattr(services, "ragflow", lambda: lib)
    monkeypatch.setattr(chat, "ragflow", lambda: lib)
    return lib


def candidate():
    with SessionLocal.begin() as db:
        job = enqueue(db, "collection", {"topic": "图神经网络", "count": 1, "language": "zh"})
        job.status = "succeeded"
    assert services.save_material(job.id, {"title": "图神经网络", "content": BODY,
                                           "url": "https://source.invalid"}, "图神经网络")
    with SessionLocal() as db:
        return db.scalar(select(Material.id).where(Material.job_id == job.id))


def ingest(client, material_id):
    response = client.post("/api/imports", json={"material_ids": [material_id]})
    assert response.status_code == 202, response.text
    asyncio.run(services.run_job(response.json()["job"]["id"]))
    doc = client.get("/api/documents").json()[0]
    assert doc["status"] == "ready"
    return doc


def ask(client):
    response = client.post("/api/chat/messages", json={"question": "图神经网络怎样更新节点特征？"})
    assert "event: done" in response.text, response.text
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")][-1]["message"]


def history(client):
    cid = client.get("/api/conversations").json()[0]["id"]
    return client.get(f"/api/conversations/{cid}").json()["messages"][-1]


def test_reentry_does_not_reactivate_old_citations_or_discard_originals(client, library):
    material = candidate()
    first = ingest(client, material)
    answer = ask(client)
    assert answer["answer_status"] == "answered"
    assert len(answer["sources"]) == 1
    source = answer["sources"][0]
    assert source["version_id"] == first["version_id"]
    assert source["id"] == "2" and source["segment_id"] == "remote-1/2"
    assert source["excerpt_sha256"] == hashlib.sha256(source["excerpt"].encode()).hexdigest()
    assert history(client)["sources"][0]["availability"] == "current"
    job = client.delete("/api/documents/" + first["id"]).json()["job"]
    assert not history(client)["sources"][0]["available"]
    asyncio.run(services.run_job(job["id"]))
    second = ingest(client, candidate())
    assert second["id"] == first["id"] and second["version_id"] != first["version_id"]
    assert library.uploads == [first["version_id"], second["version_id"]]
    assert history(client)["sources"][0]["availability"] == "withdrawn"
    assert history(client)["sources"][0]["excerpt"] == source["excerpt"]
    assert ask(client)["sources"][0]["version_id"] == second["version_id"]
    with SessionLocal.begin() as db:
        old = db.get(DocumentVersion, first["version_id"])
        assert old.withdrawn_at and old.provider_document_id == "remote-1"
        db.get(Material, material).created_at = now() - timedelta(days=60)
    assert cleanup_expired_materials() == 0
    assert client.get(f"/api/materials/{material}/file").status_code == 200


def test_old_or_mutated_citation_is_never_silently_verified(client, library):
    ingest(client, candidate())
    answer = ask(client)
    for key in ("excerpt_sha256", "version_id", "segment_id"):
        with SessionLocal.begin() as db:
            source = dict(answer["sources"][0])
            source.pop(key)
            db.get(Message, answer["id"]).sources = [source]
        old = history(client)["sources"][0]
        assert old["availability"] == "unverified" and not old["available"]


def test_recovered_delete_cannot_target_a_replacement_version(client, library):
    material = candidate()
    first = ingest(client, material)
    path = "/api/documents/" + first["id"]
    old = client.delete(path).json()["job"]
    asyncio.run(services.run_job(old["id"]))
    # Crash after remote/local deletion but before marking the task complete.
    with SessionLocal.begin() as db:
        db.get(Job, old["id"]).status = "running"
    assert client.post("/api/imports", json={"material_ids": [material]}).status_code == 409
    asyncio.run(services.run_job(old["id"]))
    second = ingest(client, material)
    asyncio.run(services.run_job(old["id"]))
    assert client.get(path).json()["status"] == "ready"
    new = client.delete(path).json()["job"]
    asyncio.run(services.run_job(old["id"]))
    assert client.get(path).json()["status"] == "deleting"
    assert library.deletions == ["remote-1"]
    assert new["payload"]["version_ids"][first["id"]] == second["version_id"]
    asyncio.run(services.run_job(new["id"]))
    assert library.deletions == ["remote-1", "remote-2"]


def test_reselecting_a_different_source_uses_its_metadata_and_preserves_the_original(client, library):
    first = ingest(client, candidate())
    other = candidate()
    with SessionLocal.begin() as db:
        db.get(Document, first["id"]).status = "review"
        source = db.get(Material, other)
        source.title, source.url = "图神经网络新来源", "https://second.invalid/article"
    second = ingest(client, other)
    ref = ask(client)["sources"][0]
    assert ref["title"] == source.title and ref["url"] == source.url
    assert ref["version_id"] == second["version_id"] != first["version_id"]
    assert len(library.uploads) == 1
    with SessionLocal() as db:
        assert db.get(DocumentVersion, second["version_id"]).material_id == other
        assert db.get(DocumentVersion, first["version_id"]).withdrawn_at


def test_version_change_while_generating_blocks_all_answer_tokens(client, library):
    doc = ingest(client, candidate())
    def replace():
        from app.versions import start_version
        with SessionLocal.begin() as db:
            row = db.get(Document, doc["id"])
            start_version(db, row, db.get(Material, row.material_id))

    library.during_generation = replace
    answer = ask(client)
    assert answer["answer_status"] == "withdrawn"
    assert not answer["sources"] and "相邻节点信息" not in answer["content"]


@pytest.mark.parametrize("output,status", [
    ('{"status":"insufficient"}', "insufficient"),
    ("当前知识库资料不足。", "insufficient"),
    ("伪造的说法 [9]", "invalid_citations"),
    ("未经引用的说法", "invalid_citations"),
    ('{"status":"partial","claims":[{"text":"只回答第一问。","citations":["1"]}]}', "partial"),
])
def test_refusals_and_failures_do_not_present_uncited_retrievals(client, library, output, status):
    ingest(client, candidate())
    library.result = output
    answer = ask(client)
    assert answer["answer_status"] == history(client)["answer_status"] == status
    assert len(answer["sources"]) == int(status == "partial")


def test_model_error_is_separate_from_refusal(client, library):
    ingest(client, candidate())
    library.result = None
    response = client.post("/api/chat/messages", json={"question": "图神经网络"})
    assert "event: error" in response.text and "event: delta" not in response.text
    assert history(client)["answer_status"] == "error"
    assert not history(client)["sources"]
