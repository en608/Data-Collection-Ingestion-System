"""Use a separate database with the schema from before versioned citations."""
import sqlite3

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session

from app import db
from app.migrations import BASELINE, TASKS
from app.models import (Conversation, Document, DocumentVersion, Job, Material,
                        Message, SchemaMigration)


@pytest.fixture
def legacy(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    monkeypatch.setattr(db, "engine", engine)
    monkeypatch.setattr(db.settings, "data_dir", tmp_path)
    db.Base.metadata.create_all(engine)
    with Session(engine) as session, session.begin():
        session.add(Conversation(namespace="ragflow:a", id="conversation"))
        session.flush()
        session.add(Message(conversation_id="conversation", role="assistant", content="旧回答",
                            sources=[{"document_id": "ready", "excerpt": "快照"}]))
        for key, namespace in [("ready", "ragflow:a"), ("uncertain", "ragflow:a"),
                               ("deleted", "ragflow:b"), ("sample", "demo"), ("legacy", "live:dify")]:
            session.add(Job(id=key, namespace=namespace, kind="collection"))
            session.flush()
            shared = dict(namespace=namespace, title="资料", url="https://example.invalid",
                          content_hash=key, content_type="article")
            session.add(Material(id=key, job_id=key, source_domain="example.invalid", content="测试",
                                 summary="", relevance_reason="", word_count=2, file_sha256="sha", **shared))
            session.flush()
            session.add(Document(id=key, material_id=key, status=key if namespace.startswith("ragflow:") else "ready",
                                 upload_attempted=True, provider_document_id="remote" if key == "ready" else None,
                                 **shared))
    with engine.begin() as connection:
        for table in ("document_versions", "schema_migrations"):
            connection.exec_driver_sql(f"DROP TABLE {table}")
        for table, column in (("documents", "version_id"), ("messages", "answer_status"),
                              ("knowledge_spaces", "verified_at")):
            connection.exec_driver_sql(f"ALTER TABLE {table} DROP COLUMN {column}")
    yield engine
    engine.dispose()


def test_sqlite_baseline_is_idempotent_persists_markers_and_backs_up_first(legacy, tmp_path):
    db.init_db()
    db.init_db()
    backup, = (tmp_path / "backups").glob("*.sqlite")
    with sqlite3.connect(backup) as previous:
        assert previous.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert "version_id" not in [row[1] for row in previous.execute("PRAGMA table_info(documents)")]
        assert previous.execute("SELECT count(*) FROM documents").fetchone()[0] == 5
    with Session(legacy) as session:
        assert set(session.scalars(select(SchemaMigration.revision))) == {BASELINE, TASKS}
        assert set(session.scalars(select(DocumentVersion.id))) == {"ready", "uncertain"}
        assert session.get(Document, "uncertain").version_id == "uncertain"
        assert session.get(DocumentVersion, "ready").provider_document_id == "remote"
        assert session.get(DocumentVersion, "ready").file_sha256 == "sha"
        assert all(session.get(Document, key).version_id is None for key in ("deleted", "sample", "legacy"))
        answer = session.scalar(select(Message))
        assert answer.sources == [{"document_id": "ready", "excerpt": "快照"}]
        assert answer.content == "旧回答" and answer.answer_status is None


def test_sqlite_invalid_origin_rolls_back_ddl_and_allows_retry(legacy):
    with legacy.begin() as conn:
        conn.exec_driver_sql("UPDATE documents SET content_hash='mismatch' WHERE id='ready'")
    with pytest.raises(RuntimeError, match="升级已中止"):
        db.init_db()
    assert not inspect(legacy).has_table("document_versions")
    assert "version_id" not in {c["name"] for c in inspect(legacy).get_columns("documents")}
    with legacy.begin() as conn:
        conn.exec_driver_sql("UPDATE documents SET content_hash='ready' WHERE id='ready'")
    db.init_db()
    with Session(legacy) as session:
        assert session.get(DocumentVersion, "ready").provider_document_id == "remote"


def test_phase_two_only_upgrade_is_backed_up_and_repeatable(legacy, tmp_path):
    from app.models import PAGING_INDEXES

    db.init_db()
    with legacy.begin() as conn:
        for table in ("operations", "job_steps"):
            conn.exec_driver_sql(f"DROP TABLE {table}")
        for index in PAGING_INDEXES:
            index.drop(conn)
        conn.exec_driver_sql("DELETE FROM schema_migrations WHERE revision=?", (TASKS,))
        baseline_time = conn.exec_driver_sql("SELECT applied_at FROM schema_migrations").scalar_one()
        conn.exec_driver_sql("UPDATE jobs SET status='running',attempts=7 WHERE id='ready'")
    previous = set((tmp_path / "backups").glob("*.sqlite"))
    db.init_db()
    db.init_db()
    backup, = set((tmp_path / "backups").glob("*.sqlite")) - previous
    with sqlite3.connect(backup) as old:
        assert old.execute("SELECT revision FROM schema_migrations").fetchall() == [(BASELINE,)]
        assert not old.execute("SELECT 1 FROM sqlite_master WHERE name='operations'").fetchone()
    inspector = inspect(legacy)
    assert {"operations", "job_steps"} <= set(inspector.get_table_names())
    for index in PAGING_INDEXES:
        assert index.name in {i["name"] for i in inspector.get_indexes(index.table.name)}
    with Session(legacy) as db_session:
        assert db_session.get(Job, "ready").attempts == 7
        assert db_session.get(Document, "ready").version_id == "ready"
        assert db_session.get(SchemaMigration, TASKS) is not None
        assert db_session.connection().exec_driver_sql(
            "SELECT applied_at FROM schema_migrations WHERE revision=?", (BASELINE,)
        ).scalar_one() == baseline_time
