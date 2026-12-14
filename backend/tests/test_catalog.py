"""Exercise the published list contracts through FastAPI and both supported databases."""
from datetime import datetime, timedelta

import pytest

from app.config import get_settings
from app.db import SessionLocal
from app.generate_catalog_types import OUTPUT, render_types
from app.models import Document, DocumentTopic, Job, Material, Topic

MATERIALS = "/api/materials"
DOCUMENTS = "/api/v2/documents"
WHEN = datetime(2026, 1, 1, 12, 30, 0, 123400)


def add_row(db, key, status=None, *, quality="eligible", job="a", digest=None, namespace=None, at=WHEN):
    fields = dict(namespace=namespace or get_settings().namespace, title=f"测试记录 {key}", created_at=at,
                  url=f"https://example.org/{key}", content_hash=digest or key, content_type="article")
    item = Material(**fields, id=key, job_id=job, quality_status=quality, source_domain="example.org",
                    summary="摘录", content="原始文字", relevance_reason="相关", word_count=4)
    db.add(item)
    db.flush()
    if status:
        db.add(Document(**fields, id="d-" + key, material_id=key, status=status, parsed_content="解析正文"))
    return item


@pytest.fixture
def catalog():
    ns = get_settings().namespace
    with SessionLocal.begin() as db:
        db.add_all(Job(id=key, kind="collection", namespace=ns) for key in ("a", "b"))
        db.add(Job(id="c", kind="collection", namespace="ragflow:other"))
        db.add(Topic(id="t", name="主题", normalized_name="主题", namespace=ns))
        db.flush()
        ready = add_row(db, "1", "ready")
        ready.file_path, ready.file_name = "internal/path", "Article_Test.pdf"
        ready.topic_ids = ["t"]
        add_row(db, "2", "review")
        add_row(db, "3", job="b", digest="2", quality="pending")
        add_row(db, "4", "deleted")
        add_row(db, "5", "indexing")
        add_row(db, "6", "delete_failed")
        add_row(db, "7", "uncertain")
        add_row(db, "8", quality="rejected")
        add_row(db, "9", quality="pending", job="b").title = "进度 95%"
        add_row(db, "x", "ready", digest="9", namespace="ragflow:other", job="c", at=WHEN + timedelta(days=2))
        db.flush()
        db.add(DocumentTopic(document_id="d-1", topic_id="t"))
        db.get(Document, "d-1").validation_result = {
            "detected_language": "zh", "quality_notes": ["解析通过"], "filter_results": {"quality": True},
        }


def page(client, path, **params):
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("path,params,expected", [
    (MATERIALS, {"status": "pending"}, ["9", "4", "3"]),
    (MATERIALS, {"status": "submitted"}, ["7", "6", "5", "2", "1"]),
    (MATERIALS, {"status": "rejected"}, ["8"]),
    (MATERIALS, {"job_id": "b", "q": "EXAMPLE.ORG"}, ["9", "3"]),
    (MATERIALS, {"q": " 95% "}, ["9"]),
    (MATERIALS, {"job_id": "c"}, []),
    (MATERIALS, {"ids": ["1", "x", "7", "7"]}, ["7", "1"]),
    (DOCUMENTS, {"ids": ["d-x", "d-1"]}, ["d-1"]),
    (DOCUMENTS, {"status": "processing"}, ["d-5"]),
    (DOCUMENTS, {"status": "failed"}, ["d-7", "d-6"]),
    (DOCUMENTS, {"status": "ready"}, ["d-1"]),
    (DOCUMENTS, {"status": "review"}, ["d-2"]),
    (DOCUMENTS, {"q": "ARTICLE_"}, ["d-1"]),
    (DOCUMENTS, {"q": "_"}, ["d-1"]),
    (DOCUMENTS, {"q": "example.org/6", "status": "failed"}, ["d-6"]),
    (DOCUMENTS, {"q": "解析正文"}, []),
])
def test_filters_never_widen_the_space(client, catalog, path, params, expected):
    result = page(client, path, **params)
    assert [row["id"] for row in result["items"]] == expected
    assert result["total"] == len(expected) and result["next_cursor"] is None
    if path == DOCUMENTS:
        assert result["counts"] == {"documents": 5, "ready": 1, "processing": 1}
        assert result["latest_import_at"] == "2026-01-01T12:30:00.123Z"


def test_legacy_and_paged_shapes_agree_without_loading_bodies(client, catalog):
    legacy = {doc["id"]: doc for doc in client.get("/api/documents").json()}
    assert set(legacy) == {"d-1", "d-2", "d-5", "d-6", "d-7"}
    for doc_id, doc in legacy.items():
        detail = client.get("/api/documents/" + doc_id).json()
        assert detail.pop("content") == "解析正文"
        assert doc == detail
    assert legacy["d-1"]["quality_notes"] == ["解析通过"]
    for doc in page(client, DOCUMENTS)["items"]:
        assert all(value == legacy[doc["id"]][key] for key, value in doc.items())
        assert "validation_result" not in doc
    materials = {m["id"]: m for m in page(client, MATERIALS)["items"]}
    assert len(materials) == 9
    assert materials["1"]["topic_ids"] == ["t"] and materials["1"]["has_file"]
    assert materials["3"]["can_reselect"] and materials["3"]["document_id"] == "d-2"
    assert materials["4"]["document_id"] is None
    assert materials["9"]["document_id"] is None
    for candidate in materials.values():
        detail = client.get(MATERIALS + "/" + candidate["id"]).json()
        assert detail.pop("content") == "原始文字"
        assert {k: v for k, v in candidate.items() if k != "created_at"} == detail


@pytest.mark.parametrize("path", [MATERIALS, DOCUMENTS])
def test_cursor_survives_new_rows_and_deletion_of_anchor(client, catalog, path):
    with SessionLocal.begin() as db:
        add_row(db, "0", "ready", at=WHEN + timedelta(microseconds=1))
    first = page(client, path, limit=1)
    assert first["items"][0]["id"] == ("0" if path == MATERIALS else "d-0")
    with SessionLocal.begin() as db:
        db.delete(db.get(Document, "d-0"))
        db.flush()
        db.delete(db.get(Material, "0"))
        add_row(db, "new", "ready", at=WHEN + timedelta(seconds=10))
    tail = page(client, path, cursor=first["next_cursor"])
    assert tail["total"] == first["total"]
    assert len(tail["items"]) == first["total"] - 1
    assert all("new" not in row["id"] for row in tail["items"])


def test_cursor_cannot_cross_endpoint_namespace_or_filters(client, catalog, monkeypatch):
    cursor = page(client, MATERIALS, limit=1)["next_cursor"]
    for path, params in [(MATERIALS, {"status": "pending"}), (MATERIALS, {"job_id": "a"}),
                         (MATERIALS, {"q": "测试"}), (DOCUMENTS, {}), (MATERIALS, {"ids": "1"})]:
        assert client.get(path, params={"cursor": cursor, **params}).status_code == 422
    monkeypatch.setattr(get_settings(), "app_mode", "live")
    assert client.get(MATERIALS, params={"cursor": cursor}).status_code == 422


@pytest.mark.parametrize("params", [
    {"limit": 0}, {"limit": 101}, {"cursor": "bad"}, {"cursor": "W10="}, {"status": "invalid"},
    {"q": "a" * 201}, {"q": "x\x00y"}, {"ids": ["x"] * 21}, {"ids": [""]},
])
def test_bad_parameters_are_not_silently_ignored(client, params):
    for path in (MATERIALS, DOCUMENTS):
        assert client.get(path, params=params).status_code == 422


def test_catalog_types_match_the_api(client):
    assert OUTPUT.read_text(encoding="utf-8") == render_types()
    paths = client.get("/openapi.json").json()["paths"]
    for path, schema in [(MATERIALS, "MaterialPage"), (DOCUMENTS, "DocumentPage")]:
        response = paths[path]["get"]["responses"]["200"]
        assert response["content"]["application/json"]["schema"] == {"$ref": f"#/components/schemas/{schema}"}
        assert page(client, path)["items"] == []
    assert page(client, DOCUMENTS)["latest_import_at"] is None
