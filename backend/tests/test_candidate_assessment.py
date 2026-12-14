"""Verify the same collection constraints before and after human decisions."""
from datetime import datetime

import pytest
from sqlalchemy import select

from app import services
from app.config import get_settings
from app.db import SessionLocal
from app.jobs import enqueue
from app.models import Document, Job, KnowledgeSpace, Material
from app.storage import save_source_file


TOPIC = "图神经网络"
RELATED = "图神经网络通过网络中相邻节点的消息传递来更新特征。研究者根据目标任务选择节点分类或链路预测指标。" * 6
UNRELATED = "在庭院观察植物的叶片和花朵，记录每周的温度和降雨量。春季阳光增加时，树苗长出的新叶颜色偏浅。" * 6
ANCHOR = "2024-03-10T12:00:00Z"
PUBLISHED = "2024-03-08T12:00:00Z"


@pytest.fixture
def bound_space(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "app_mode", "live")
    monkeypatch.setattr(settings, "ragflow_api_base", "https://ragflow.example/api/v1")
    monkeypatch.setattr(settings, "ragflow_api_key", "test")
    monkeypatch.setattr(settings, "ragflow_dataset_id", "dataset")
    with SessionLocal() as db:
        db.add(KnowledgeSpace(namespace=settings.namespace, name=settings.knowledge_space_name,
                              provider_base="https://ragflow.example", provider_dataset_id="dataset"))
        db.commit()


def candidate(content, *, published_at=PUBLISHED):
    with SessionLocal() as db:
        job = enqueue(db, "collection", {"topic": TOPIC, "count": 1, "language": "zh",
                                         "time_range": "week", "requested_at": ANCHOR})
        db.commit()
    row = {"title": "观察记录", "url": "https://example.org/notes", "content": content,
           "published_at": published_at, "notes": ["已保留原件，请核对排版。"]}
    if not content:
        row.update(save_source_file(b"%PDF-fixture", "paper.pdf", file_mime="application/pdf"))
        row["extraction_status"] = "pending"
    counted = services.save_material(job.id, row, TOPIC)
    with SessionLocal() as db:
        material = db.scalars(select(Material).where(Material.job_id == job.id)).one()
        assert counted == (material.quality_status == "eligible")
        return material.id


def test_unrelated_candidate_remains_rejected_after_edits(bound_space, client):
    item = candidate(UNRELATED)
    path = f"/api/materials/{item}"
    initial = client.get(path).json()
    assert initial["quality_status"] == "rejected"
    for body in ({"content_type": "article"}, {"topic_ids": []}, {"parser_id": "general"}):
        edited = client.patch(path, json=body)
        assert edited.status_code == 200
        row = edited.json()
        assert row["quality_status"] == "rejected"
        assert row["filter_results"]["relevance"]["score"] == 0
        assert row["filter_results"]["relevance"]["status"] == "rejected"
        assert row["filter_results"]["relevance"]["reason"] in row["quality_notes"]
        assert "已保留原件，请核对排版。" in row["quality_notes"]
    assert client.post("/api/imports", json={"material_ids": [item]}).status_code == 422


def test_submission_rechecks_stale_eligibility_before_any_import(bound_space, client):
    good, unrelated = candidate(RELATED), candidate(UNRELATED)
    with SessionLocal() as db:
        # A candidate saved by the legacy editor may have lost its relevance result.
        old = db.get(Material, unrelated)
        old.quality_status, old.quality_notes, old.filter_results = "eligible", [], {}
        db.commit()
    response = client.post("/api/imports", json={"material_ids": [good, unrelated]})
    assert response.status_code == 422
    with SessionLocal() as db:
        assert db.scalar(select(Document.id)) is None
        assert db.scalar(select(Job.id).where(Job.kind == "import")) is None


def test_pending_pdf_uses_enabled_chunks_and_original_filters(bound_space, client):
    item = candidate("")
    path = f"/api/materials/{item}"
    captured = client.get(path).json()
    assert captured["quality_status"] == "pending"
    edited = client.patch(path, json={"content_type": "paper"}).json()
    assert edited["quality_status"] == "pending"
    assert edited["parser_id"] == "paper"
    response = client.post("/api/imports", json={"material_ids": [item]})
    assert response.status_code == 202
    submitted = client.get(path).json()
    doc_id = response.json()["document_ids"][0]
    services.update_doc(doc_id, status="indexing", provider_document_id="remote",
                        upload_attempted=True, parsing_requested=True, parsing_confirmed=True)
    services.validate_parsed(doc_id, [{"content": RELATED, "enabled": False}, {"content": UNRELATED}])
    doc = services.doc_snapshot(doc_id)
    assert doc["status"] == "review"
    assert doc["validation_result"]["filter_results"]["relevance"]["status"] == "pending"
    review = client.post(f"/api/documents/{doc_id}/review", json={"content_type": "paper"})
    assert review.status_code == 202
    services.validate_parsed(doc_id, [{"content": RELATED}])
    doc = services.doc_snapshot(doc_id)
    assert doc["status"] == "ready"
    assert doc["meta_fields"]["review_history"][-1]["confirmed"] == {"content_type": "paper"}
    result = doc["validation_result"]
    assert result["filter_results"]["relevance"]["status"] == "passed"
    assert result["filter_results"]["type"]["classification_source"] == "manual"
    version = captured["filter_results"]["policy"]["rule_version"]
    assert version
    for stage, row in (("capture", captured), ("edit", edited), ("submit", submitted), ("parsed", result)):
        filters = row["filter_results"]
        assert filters["policy"]["rule_version"] == version
        assert filters["policy"]["stage"] == stage
        assert filters["policy"]["requested_at"] == ANCHOR
        assert filters["policy"]["evidence"] == ("chunks" if stage == "parsed" else "source")
        assert filters["time_range"]["status"] == "passed"


def test_legacy_collection_anchors_fallback_to_creation_time(bound_space, client):
    item = candidate(RELATED)
    with SessionLocal() as db:
        job = db.get(Job, db.get(Material, item).job_id)
        job.payload = {key: value for key, value in job.payload.items() if key != "requested_at"}
        job.created_at = datetime(2024, 3, 10, 12)
        db.commit()
    response = client.patch(f"/api/materials/{item}", json={"content_type": "article"})
    assert response.status_code == 200
    assert response.json()["quality_status"] == "eligible"
    assert response.json()["filter_results"]["policy"]["requested_at"] == ANCHOR
    assert client.post("/api/imports", json={"material_ids": [item]}).status_code == 202


def test_type_edit_does_not_override_an_expired_window(bound_space, client):
    item = candidate(RELATED, published_at="2024-02-05T00:00:00Z")
    response = client.patch(f"/api/materials/{item}", json={"content_type": "article"})
    assert response.status_code == 200
    row = response.json()
    assert row["filter_results"]["type"]["status"] == "passed"
    assert row["filter_results"]["time_range"]["status"] == "rejected"
    assert row["quality_status"] == "rejected"
    assert client.post("/api/imports", json={"material_ids": [item]}).status_code == 422


@pytest.mark.parametrize("invalid, check", [({"requested_at": "invalid"}, "time_range"), ({"topic": None}, "relevance")])
def test_unverifiable_original_conditions_never_grant_ready(bound_space, client, invalid, check):
    item = candidate(RELATED)
    with SessionLocal() as db:
        job = db.get(Job, db.get(Material, item).job_id)
        job.payload = {**job.payload, **invalid}
        db.commit()
    submitted = client.post("/api/imports", json={"material_ids": [item]})
    assert submitted.status_code == 202
    doc_id = submitted.json()["document_ids"][0]
    services.update_doc(doc_id, status="indexing", provider_document_id="remote",
                        upload_attempted=True, parsing_requested=True, parsing_confirmed=True)
    services.validate_parsed(doc_id, [{"content": RELATED}])
    doc = services.doc_snapshot(doc_id)
    assert doc["status"] == "review"
    assert doc["validation_result"]["filter_results"][check]["status"] == "pending"
