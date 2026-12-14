"""Explicit PostgreSQL-only acceptance cases for competing writes."""
import asyncio
import time
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app import chat, services
from app.db import SessionLocal, engine
from app.main import app
from app.models import Document, DocumentVersion, Job
from app.versions import withdraw_version
from test_evidence_versions import ask, candidate, history, ingest, library  # noqa: F401

pytestmark = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Set ZHIYU_TEST_POSTGRES=1")


@pytest.mark.parametrize("same_candidate", [True, False])
def test_concurrent_selection_creates_one_version(client, library, same_candidate):
    first = candidate()
    second = first if same_candidate else candidate()
    barrier = Barrier(2)

    def submit(material_id):
        barrier.wait(timeout=6)
        response = client.post("/api/imports", json={"material_ids": [material_id]})
        assert response.status_code == 202, response.text
        return response.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, [first, second]))
    assert sorted(row["skipped"] for row in results) == [0, 1]
    assert results[0]["document_ids"] == results[1]["document_ids"]
    with SessionLocal() as db:
        doc = db.scalars(select(Document)).one()
        version = db.scalars(select(DocumentVersion)).one()
        assert doc.version_id == version.id
        job = db.scalars(select(Job).where(Job.kind == "import", Job.status == "queued")).one()
    asyncio.run(services.run_job(job.id))
    assert library.uploads == [version.id]
    assert ask(client)["sources"][0]["version_id"] == version.id


def _wait_for_blocked_transaction(pid):
    """Prove the other request reached the row lock before releasing it."""
    query = text("""
        SELECT EXISTS (
            SELECT 1 FROM pg_stat_activity
            WHERE datname = current_database() AND wait_event_type = 'Lock'
              AND :blocker = ANY(pg_blocking_pids(pid))
        )
    """)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        with SessionLocal() as db:
            if db.scalar(query, {"blocker": pid}):
                return
        time.sleep(0.02)
    pytest.fail("No PostgreSQL lock wait observed")


def test_withdrawal_before_publication_blocks_answer(client, library):
    doc = ingest(client, candidate())
    with ThreadPoolExecutor(max_workers=1) as pool:
        with SessionLocal.begin() as db:
            row = db.get(Document, doc["id"], with_for_update=True)
            pid = db.scalar(text("SELECT pg_backend_pid()"))
            withdraw_version(db, row)
            row.status = "deleting"
            db.flush()
            publication = pool.submit(ask, client)
            _wait_for_blocked_transaction(pid)
        answer = publication.result(timeout=9)
    assert answer["answer_status"] == "withdrawn" and not answer["sources"]
    assert history(client)["answer_status"] == "withdrawn"


def test_publication_before_withdrawal_preserves_only_history(client, library, monkeypatch):
    doc = ingest(client, candidate())
    acquired = Future()
    release = Event()
    lock = chat.lock_evidence

    def pause(db, sources):
        lock(db, sources)
        acquired.set_result(db.scalar(text("SELECT pg_backend_pid()")))
        assert release.wait(timeout=12)

    def submit_delete():
        # The publisher is paused on the first client's event loop.
        with TestClient(app) as other:
            return other.delete("/api/documents/" + doc["id"])

    monkeypatch.setattr(chat, "lock_evidence", pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        publication = pool.submit(ask, client)
        try:
            pid = acquired.result(timeout=6)
            deletion = pool.submit(submit_delete)
            _wait_for_blocked_transaction(pid)
        finally:
            release.set()
        assert publication.result(timeout=8)["answer_status"] == "answered"
        assert deletion.result(timeout=8).status_code == 202
    assert history(client)["sources"][0]["availability"] == "withdrawn"
