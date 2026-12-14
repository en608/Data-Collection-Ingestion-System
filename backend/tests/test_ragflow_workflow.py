"""Independent boundary review of the RAGFlow business workflow."""
import asyncio
import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import chat, main, services
from app.config import get_settings
from app.db import SessionLocal, now
from app.jobs import enqueue
from app.knowledge import bind_verified_space, set_document_topics
from app.models import Document, Job, Material, Message, Topic
from app.providers.errors import ImportUncertain, ProviderError
from app.storage import save_source_file
from app.versions import start_version, excerpt_hash


BODY = "RAG 检索增强生成需要先确认资料来源、发表日期和正文语言，完整保留段落结构与问题答案，再依据已核验的证据回答用户问题。" * 8
ENGLISH = "The RAG system retrieves evidence from the source documents and checks the content before the answer is generated. Each document should have a reliable source and the original text must be preserved for review. " * 5


@pytest.fixture
def live(monkeypatch):
    settings = get_settings()
    for name, value in {
        "app_mode": "live", "ragflow_api_base": "https://ragflow.example/api/v1",
        "ragflow_api_key": "test", "ragflow_dataset_id": "dataset",
        "llm_api_base": "https://llm.example/v1", "llm_api_key": "test", "llm_model": "test",
    }.items():
        monkeypatch.setattr(settings, name, value)
    with SessionLocal.begin() as db:
        bind_verified_space(db, settings)


def seed(*, status="queued", content=BODY, mime="text/markdown", parser_id="general",
         request=None, remote=None, quality="pending", namespace=None, qa_confirmed=False,
         confirmed=False):
    with SessionLocal() as db:
        job = enqueue(db, "collection", {"topic": "RAG", "count": 1, "language": "all", **(request or {})})
        stored = save_source_file(content.encode() if content else b"%PDF-original", "source.pdf" if mime == "application/pdf" else "source.md", file_mime=mime)
        material = Material(namespace=namespace or get_settings().namespace, job_id=job.id,
                            title="RAG 证据", url="https://example.org/evidence", source_domain="example.org",
                            content=content, content_hash=job.id, summary="RAG", relevance_reason="正文相关",
                            content_type="article", parser_id=parser_id, word_count=len(content),
                            quality_status=quality, quality_notes=[], qa_confirmed=qa_confirmed, **stored)
        db.add(material)
        db.flush()
        doc = Document(namespace=namespace or get_settings().namespace, material_id=material.id,
                       title=material.title, url=material.url, content_hash=material.content_hash,
                       content_type=material.content_type, parser_id=parser_id, status=status,
                       provider_document_id=remote, parsing_requested=confirmed,
                       parsing_confirmed=confirmed, upload_attempted=bool(remote))
        db.add(doc)
        if get_settings().app_mode == "live":
            db.flush()
            start_version(db, doc, material)
        db.commit()
        return doc.id, material.id


class Remote:
    def __init__(self, content=BODY):
        self.calls = []
        self.content = content
        self.status = "completed"
        self.upload_error = None
        self.parse_error = None
        self.recovered = None

    async def upload_document(self, local_id, title, filename, content, mime):
        self.calls.append("upload")
        if self.upload_error:
            raise self.upload_error
        return {"document_id": "remote"}

    async def reconcile_document(self, local_id):
        self.calls.append("reconcile")
        return self.recovered

    async def configure_document(self, document_id, parser_id, metadata, parser_config=None):
        self.calls.append("configure")

    async def start_parsing(self, document_id):
        self.calls.append("parse")
        if self.parse_error:
            raise self.parse_error

    async def get_document(self, document_id):
        self.calls.append("status")
        return {"document_id": document_id, "status": self.status, "progress": 1,
                "chunk_count": 1, "error": None}

    async def list_chunks(self, document_id):
        self.calls.append("chunks")
        return [{"id": "chunk", "document_id": document_id, "content": self.content, "enabled": True}]


def json_events(response):
    assert response.status_code == 200, response.text
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


@pytest.mark.asyncio
async def test_definite_parse_rejection_can_retry_unstarted_document(live, client, monkeypatch):
    doc_id, _ = seed()
    remote = Remote()
    remote.parse_error = ProviderError("RAGFlow HTTP 400：参数错误", status_code=400)
    remote.status = "queued"  # rc3 UNSTART before the first accepted parse.
    monkeypatch.setattr(services, "ragflow", lambda: remote)
    await services.import_one(doc_id)
    assert services.doc_snapshot(doc_id)["status"] == "failed"
    remote.parse_error = None
    response = client.post(f"/api/documents/{doc_id}/retry")
    assert response.status_code == 202
    await services.import_one(doc_id)
    assert remote.calls.count("parse") == 2


@pytest.mark.asyncio
async def test_known_upload_rejection_clears_intent_and_allows_user_retry(live, client, monkeypatch):
    doc_id, _ = seed()
    remote = Remote()
    remote.upload_error = ProviderError("RAGFlow HTTP 400：文件无效", status_code=400)
    monkeypatch.setattr(services, "ragflow", lambda: remote)
    await services.import_one(doc_id)
    doc = services.doc_snapshot(doc_id)
    assert doc["status"] == "failed" and doc["upload_attempted"] is False
    remote.upload_error = None
    assert client.post(f"/api/documents/{doc_id}/retry").status_code == 202
    await services.import_one(doc_id)
    assert services.doc_snapshot(doc_id)["status"] == "ready"
    assert remote.calls.count("upload") == 2
    assert "reconcile" not in remote.calls


@pytest.mark.asyncio
async def test_ambiguous_upload_recovery_uses_existing_file_once(live, monkeypatch):
    doc_id, _ = seed()
    remote = Remote()
    remote.upload_error = ImportUncertain("上传结果待核对")
    monkeypatch.setattr(services, "ragflow", lambda: remote)
    await services.import_one(doc_id)
    assert services.doc_snapshot(doc_id)["upload_attempted"] is True
    remote.recovered = {"document_id": "remote"}
    await services.import_one(doc_id)
    assert services.doc_snapshot(doc_id)["status"] == "ready"
    assert remote.calls.count("upload") == 1
    assert remote.calls.count("reconcile") == 1
    assert remote.calls.count("parse") == 1


@pytest.mark.asyncio
async def test_restored_qa_job_checks_saved_confirmation_before_upload(live, monkeypatch):
    doc_id, _ = seed(parser_id="qa", qa_confirmed=False)
    remote = Remote()
    monkeypatch.setattr(services, "ragflow", lambda: remote)
    await services.import_one(doc_id)
    assert services.doc_snapshot(doc_id)["status"] == "failed"
    assert remote.calls == []


@pytest.mark.asyncio
async def test_deleted_before_upload_intent_does_not_create_orphan_remote_file(live, monkeypatch):
    doc_id, _ = seed()
    remote = Remote()
    monkeypatch.setattr(services, "ragflow", lambda: remote)
    real_read = services.read_source_file
    def read_then_delete(*args, **kwargs):
        data = real_read(*args, **kwargs)
        # Another worker finishes deletion after import's snapshot but before POST intent.
        services.update_doc(doc_id, status="deleted", provider_document_id=None)
        return data
    monkeypatch.setattr(services, "read_source_file", read_then_delete)
    await services.import_one(doc_id)
    snapshot = services.doc_snapshot(doc_id)
    assert snapshot["status"] == "deleted"
    assert snapshot["provider_document_id"] is None
    assert "upload" not in remote.calls


@pytest.mark.asyncio
async def test_reimport_waits_for_old_import_to_finish_before_reusing_document_id(live, client, monkeypatch):
    doc_id, material_id = seed(status="indexing", remote="remote", confirmed=True)
    with SessionLocal() as db:
        old_job = enqueue(db, "import", {"document_ids": [doc_id]})
        old_job.status = "running"
        old_job_id = old_job.id
        db.commit()
    responses = []
    class RacingRemote(Remote):
        async def list_chunks(self, document_id):
            # An independent deletion completes while this old request is in flight.
            services.update_doc(doc_id, status="deleted", provider_document_id=None)
            responses.append(client.post("/api/imports", json={"material_ids": [material_id]}))
            return await super().list_chunks(document_id)
    monkeypatch.setattr(services, "ragflow", lambda: RacingRemote())
    await services.import_one(doc_id)
    assert responses[0].status_code == 409, responses[0].text
    assert services.doc_snapshot(doc_id)["status"] == "deleted"
    assert services.doc_snapshot(doc_id)["provider_document_id"] is None
    with SessionLocal() as db:
        db.get(Job, old_job_id).status = "succeeded"
        db.commit()
    response = client.post("/api/imports", json={"material_ids": [material_id]})
    assert response.status_code == 202, response.text
    assert response.json()["document_ids"] == [doc_id]
    assert services.doc_snapshot(doc_id)["status"] == "queued"
    assert services.doc_snapshot(doc_id)["parsed_content"] == ""


@pytest.mark.parametrize("state", ["deleting", "delete_failed"])
def test_reimport_during_unfinished_deletion_is_not_reported_as_success(live, client, state):
    _, material_id = seed(status=state, remote="remote", confirmed=True)
    response = client.post("/api/imports", json={"material_ids": [material_id]})
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_pending_pdf_is_reviewed_using_original_language_filter(live, client, monkeypatch):
    doc_id, _ = seed(content="", mime="application/pdf", request={"language": "zh"})
    remote = Remote(ENGLISH)
    monkeypatch.setattr(services, "ragflow", lambda: remote)
    await services.import_one(doc_id)
    doc = services.doc_snapshot(doc_id)
    assert doc["status"] == "review"
    assert doc["validation_result"]["filter_results"]["language"]["status"] == "rejected"
    response = client.post(f"/api/documents/{doc_id}/review", json={"content_type": "article", "published_at": now().isoformat()})
    assert response.status_code == 202
    await services.import_one(doc_id)
    assert services.doc_snapshot(doc_id)["status"] == "review"
    assert remote.calls.count("upload") == 1 and remote.calls.count("parse") == 1


@pytest.mark.asyncio
async def test_missing_date_review_can_become_ready_without_reparse(live, client, monkeypatch):
    doc_id, _ = seed(request={"language": "zh", "time_range": "week"})
    remote = Remote()
    monkeypatch.setattr(services, "ragflow", lambda: remote)
    await services.import_one(doc_id)
    assert services.doc_snapshot(doc_id)["status"] == "review"
    response = client.post(f"/api/documents/{doc_id}/review", json={"published_at": (now() - timedelta(days=1)).isoformat()})
    assert response.status_code == 202
    await services.import_one(doc_id)
    assert services.doc_snapshot(doc_id)["status"] == "ready"
    assert remote.calls.count("upload") == 1 and remote.calls.count("parse") == 1


def test_qa_topic_only_edit_preserves_existing_explicit_confirmation(client):
    content = "# 什么是 RAG？\n" + BODY
    doc_id, material_id = seed(parser_id="qa", qa_confirmed=True, content=content)
    with SessionLocal() as db:
        db.delete(db.get(Document, doc_id))
        db.commit()
    response = client.patch(f"/api/materials/{material_id}", json={"topic_ids": []})
    assert response.status_code == 200, response.text
    assert response.json()["qa_confirmed"] is True


def test_original_file_route_checks_space_and_content_integrity(client, monkeypatch):
    _, material_id = seed()
    response = client.get(f"/api/materials/{material_id}/file")
    assert response.status_code == 200 and response.content == BODY.encode()
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-security-policy"] == "sandbox"
    with SessionLocal() as db:
        db.get(Material, material_id).file_sha256 = "0" * 64
        db.commit()
    assert client.get(f"/api/materials/{material_id}/file").status_code == 410
    monkeypatch.setattr(get_settings(), "app_mode", "live")
    assert client.get(f"/api/materials/{material_id}/file").status_code == 404


@pytest.mark.asyncio
async def test_topic_scope_expands_descendants_without_other_topics(live, monkeypatch):
    own, _ = seed(status="ready", remote="remote-own")
    other, _ = seed(status="ready", remote="remote-other")
    with SessionLocal() as db:
        parent = Topic(namespace=get_settings().namespace, name="RAG", normalized_name="rag")
        db.add(parent)
        db.flush()
        child = Topic(namespace=get_settings().namespace, name="检索", normalized_name="retrieval", parent_id=parent.id)
        unrelated = Topic(namespace=get_settings().namespace, name="安全", normalized_name="safety")
        db.add_all([child, unrelated])
        db.flush()
        set_document_topics(db, own, [child.id])
        set_document_topics(db, other, [unrelated.id])
        parent_id = parent.id
        db.commit()
    class Search:
        async def retrieve(self, question, document_ids, top_k):
            assert document_ids == ["remote-own"]
            return [{"document_id": "remote-own", "segment_id": "s1", "content": BODY, "score": .9},
                    {"document_id": "remote-other", "content": "越界", "score": 1}]
    monkeypatch.setattr(chat, "ragflow", lambda: Search())
    result = await chat.retrieve_sources("RAG", scope="topics", topic_ids=[parent_id])
    assert [row["document_id"] for row in result] == [own]


@pytest.mark.parametrize("change", ["delete", "topic"])
def test_final_answer_rechecks_source_scope_before_any_answer_tokens(live, client, monkeypatch, change):
    doc_id, _ = seed(status="ready", remote="remote")
    with SessionLocal() as db:
        topic = Topic(namespace=get_settings().namespace, name="RAG", normalized_name="rag")
        db.add(topic)
        db.flush()
        set_document_topics(db, doc_id, [topic.id])
        topic_id = topic.id
        db.commit()
    async def retrieve(*args, **kwargs):
        return [{"id": "1", "document_id": doc_id, "title": "RAG", "url": "https://example.org",
                 "version_id": services.doc_snapshot(doc_id)["version_id"], "segment_id": "s1",
                 "content": BODY, "excerpt": BODY, "excerpt_sha256": excerpt_hash(BODY)}]
    monkeypatch.setattr(main, "retrieve_sources", retrieve)
    from app.providers.llm import LLMProvider
    async def stream(self, **kwargs):
        yield "这段不应发布的答案"
        if change == "delete":
            services.update_doc(doc_id, status="deleting")
        else:
            with SessionLocal() as db:
                set_document_topics(db, doc_id, [])
                db.commit()
        yield "[1]"
    monkeypatch.setattr(LLMProvider, "stream", stream)
    response = client.post("/api/chat/messages", json={"question": "RAG如何工作", "scope": "topics", "topic_ids": [topic_id]})
    events = json_events(response)
    assert "这段不应发布的答案" not in response.text
    answer = events[-1]["message"]
    assert answer["sources"] == [] and "本次回答未发布" in answer["content"]
    with SessionLocal() as db:
        saved = db.scalars(select(Message).where(Message.role == "assistant")).all()
        assert len(saved) == 1 and saved[0].sources == []


@pytest.mark.parametrize("body", [
    {"question": "RAG", "scope": "documents", "document_ids": []},
    {"question": "RAG", "scope": "topics", "topic_ids": []},
    {"question": " ", "scope": "all"},
    {"question": "RAG", "scope": "unknown"},
])
def test_invalid_chat_scope_is_rejected_before_query(client, monkeypatch, body):
    async def forbidden(*args, **kwargs):
        pytest.fail("invalid scope must not retrieve")
    monkeypatch.setattr(main, "retrieve_sources", forbidden)
    assert client.post("/api/chat/messages", json=body).status_code == 422


@pytest.mark.asyncio
async def test_new_explicit_selection_revalidates_review_without_duplicate_upload(live, client, monkeypatch):
    old_doc_id, old_material_id = seed(request={'language': 'en'})
    remote = Remote(content=BODY)
    monkeypatch.setattr(services, 'ragflow', lambda: remote)
    await services.import_one(old_doc_id)
    assert services.doc_snapshot(old_doc_id)['status'] == 'review'
    # The user collects again with no language restriction and selects identical evidence.
    with SessionLocal() as db:
        old = db.get(Material, old_material_id)
        job = enqueue(db, 'collection', {'topic': 'RAG', 'count': 1, 'language': 'all'})
        duplicate = Material(namespace=old.namespace, job_id=job.id, title=old.title, url=old.url,
                             source_domain=old.source_domain, content=old.content, content_hash=old.content_hash,
                             summary=old.summary, relevance_reason=old.relevance_reason, content_type=old.content_type,
                             parser_id='general', word_count=len(old.content), quality_status='eligible',
                             file_path=old.file_path, file_name=old.file_name, file_mime=old.file_mime, file_sha256=old.file_sha256)
        db.add(duplicate); db.commit(); duplicate_id=duplicate.id
    assert client.get(f'/api/materials/{duplicate_id}').json()['can_reselect'] is True
    response = client.post('/api/imports', json={'material_ids': [duplicate_id]})
    assert response.status_code == 202
    assert response.json()['document_ids'] == [old_doc_id]
    assert services.doc_snapshot(old_doc_id)['status'] == 'indexing'
    await services.run_job(response.json()['job']['id'])
    doc = services.doc_snapshot(old_doc_id)
    assert doc['status'] == 'ready' and doc['material_id'] == duplicate_id
    assert client.get(f'/api/materials/{duplicate_id}').json()['can_reselect'] is False
    assert doc['meta_fields']['selection_history'][-1]['previous_material_id'] == old_material_id
    assert remote.calls.count('upload') == 1 and remote.calls.count('parse') == 1
