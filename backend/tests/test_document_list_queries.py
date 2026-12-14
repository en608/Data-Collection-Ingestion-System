"""Use SQL counts and row content rather than machine-dependent timing limits."""
from contextlib import contextmanager
from datetime import datetime, timedelta
import re

import pytest
from sqlalchemy import event, insert

from app.config import get_settings
from app.db import SessionLocal, engine
from app.models import Document, DocumentTopic, Job, Material, Topic


@contextmanager
def track_selects():
    statements = []

    def observe(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", observe)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", observe)

    assert all(not re.search(r"\b(materials\.content|documents\.parsed_content|documents\.meta_fields)\b", sql)
               for sql in statements)


def seed(size):
    namespace = get_settings().namespace
    created = datetime(2026, 1, 1)
    jobs, materials, documents, links = [], [], [], []
    for i in range(size):
        jid, mid, did = f"j-{i // 10:03d}", f"m-{i:04d}", f"d-{i:04d}"
        if i % 10 == 0:
            jobs.append(dict(id=jid, namespace=namespace, kind="collection", status="succeeded"))
        common = dict(namespace=namespace, content_hash=f"{i:064x}", content_type="article",
                      title=f"RAG {i}", url=f"https://example.org/{i}", created_at=created + timedelta(seconds=i // 10))
        materials.append(dict(**common, id=mid, job_id=jid, source_domain="example.org", summary="合成摘录",
                              content="full-body-sentinel" * 50, relevance_reason="测试", word_count=50))
        documents.append(dict(**common, id=did, material_id=mid, status="ready" if i == 0 else "queued",
                              parsed_content="full-body-sentinel" * 50))
        links.append(dict(document_id=did, topic_id="topic"))
    with SessionLocal.begin() as db:
        db.execute(insert(Job), jobs)
        db.execute(insert(Material), materials)
        db.execute(insert(Document), documents)
        db.execute(insert(Topic), [dict(id="topic", namespace=namespace, name="test", normalized_name="test")])
        db.execute(insert(DocumentTopic), links)


@pytest.mark.parametrize("size", [1, 20])
@pytest.mark.parametrize("path", ["/api/documents", "/api/v2/documents"])
def test_document_list_select_budget(client, size, path, record_property):
    seed(size)
    with track_selects() as queries:
        response = client.get(path)
    assert response.status_code == 200
    assert "full-body-sentinel" not in response.text
    rows = response.json() if path == "/api/documents" else response.json()["items"]
    assert len(rows) == size
    assert sum(row["status"] == "ready" for row in rows) == 1
    assert len({row["material_id"] for row in rows}) == size
    assert all(row["topic_ids"] == ["topic"] for row in rows)
    record_property("document_list_selects", len(queries))
    assert 0 < len(queries) <= 5


def test_one_first_page_request_across_100_jobs_and_1000_materials(client, record_property):
    seed(1000)
    for path in ("/api/materials", "/api/v2/documents"):
        with track_selects() as queries:
            response = client.get(path)
        assert response.status_code == 200, response.text
        assert "full-body-sentinel" not in response.text
        page = response.json()
        assert page["total"] == 1000 and len(page["items"]) == 20 and page["next_cursor"]
        record_property(f"{path}_selects", len(queries))
        assert 0 < len(queries) <= 5

        # Ten-way ties on created_at cross page boundaries at this page size.
        ids = [row["id"] for row in page["items"]]
        while page["next_cursor"]:
            page = client.get(path, params={"cursor": page["next_cursor"], "limit": 97}).json()
            assert page["total"] == 1000
            ids.extend(row["id"] for row in page["items"])
            assert len(ids) <= 1000
        prefix = "m" if path == "/api/materials" else "d"
        assert ids == [f"{prefix}-{i:04d}" for i in reversed(range(1000))]

    old_job = client.get("/api/materials", params={"job_id": "j-000"}).json()
    assert old_job["total"] == 10
    assert all(row["job_id"] == "j-000" for row in old_job["items"])
