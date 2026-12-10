from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from app import maintenance
from app.db import SessionLocal
from app.models import Document, Job, Material


INSTANT = datetime(2026, 11, 3, 12, 0, 0)


@pytest.fixture(autouse=True)
def maintenance_settings(monkeypatch):
    settings = SimpleNamespace(namespace="demo", material_retention_days=7)
    monkeypatch.setattr(maintenance, "get_settings", lambda: settings)
    monkeypatch.setattr(maintenance, "now", lambda: INSTANT)
    return settings


def add_material(*, namespace="demo", age=timedelta(days=8), job_status="succeeded",
                 job_kind="collection", job_namespace=None, document_status=None,
                 document_namespace=None):
    with SessionLocal() as db:
        job = Job(namespace=job_namespace or namespace, kind=job_kind, status=job_status)
        db.add(job)
        db.flush()
        material = Material(
            namespace=namespace, job_id=job.id, title="Retention test",
            url="https://example.org/retention", source_domain="example.org",
            content="Original source evidence", content_hash=uuid4().hex,
            summary="Source", relevance_reason="Test", content_type="article",
            word_count=24, created_at=INSTANT - age,
        )
        db.add(material)
        db.flush()
        if document_status:
            db.add(Document(
                namespace=document_namespace or namespace, material_id=material.id,
                title=material.title, url=material.url, content_hash=material.content_hash,
                content_type=material.content_type, status=document_status,
            ))
        db.commit()
        return material.id


def remaining_ids():
    with SessionLocal() as db:
        return set(db.scalars(select(Material.id)).all())


@pytest.mark.parametrize("status", ["succeeded", "partial", "failed"])
def test_removes_only_expired_candidates_of_finished_collections(status):
    expired = add_material(job_status=status)
    recent = add_material(age=timedelta(days=6))
    exact_boundary = add_material(age=timedelta(days=7))

    assert maintenance.cleanup_expired_materials() == 1
    assert expired not in remaining_ids()
    assert remaining_ids() == {recent, exact_boundary}
    assert maintenance.cleanup_expired_materials() == 0


@pytest.mark.parametrize("status", ["queued", "indexing", "ready", "failed", "deleted"])
def test_any_document_reference_protects_source_material(status):
    protected = add_material(document_status=status, document_namespace="another-namespace")
    expired = add_material()

    assert maintenance.cleanup_expired_materials() == 1
    assert remaining_ids() == {protected}
    assert expired not in remaining_ids()


@pytest.mark.parametrize("status", ["queued", "running"])
def test_preserves_material_from_unfinished_collection(status):
    protected = add_material(job_status=status, age=timedelta(days=30))

    assert maintenance.cleanup_expired_materials() == 0
    assert remaining_ids() == {protected}


def test_preserves_other_namespace_and_non_collection_records():
    other = add_material(namespace="live:other")
    other_job = add_material(job_namespace="live:other")
    non_collection = add_material(job_kind="import")
    expired = add_material()

    assert maintenance.cleanup_expired_materials() == 1
    assert remaining_ids() == {other, other_job, non_collection}
    assert expired not in remaining_ids()


@pytest.mark.parametrize("retention", [0, -1])
def test_non_positive_retention_disables_cleanup(maintenance_settings, retention):
    maintenance_settings.material_retention_days = retention
    old = add_material(age=timedelta(days=365))

    assert maintenance.cleanup_expired_materials() == 0
    assert remaining_ids() == {old}


def test_orphan_files_preserve_references_recent_and_reused_originals(monkeypatch, tmp_path, maintenance_settings):
    import os
    import time
    from app.storage import save_source_file
    maintenance_settings.data_dir = tmp_path
    old = save_source_file(b'old orphan', 'old.md', file_mime='text/markdown', data_dir=tmp_path)
    referenced = save_source_file(b'referenced elsewhere', 'keep.pdf', file_mime='application/pdf', data_dir=tmp_path)
    reused = save_source_file(b'reused', 'reuse.md', file_mime='text/markdown', data_dir=tmp_path)
    fresh = save_source_file(b'fresh', 'fresh.md', file_mime='text/markdown', data_dir=tmp_path)
    past = time.time() - 86400 * 8
    for item in (old, referenced, reused):
        os.utime(tmp_path / item['file_path'], (past, past))
    material_id = add_material(namespace='archived:other')
    with SessionLocal() as db:
        db.get(Material, material_id).file_path = referenced['file_path']
        db.commit()
    save_source_file(b'reused', 'reuse.md', file_mime='text/markdown', data_dir=tmp_path)
    assert maintenance.cleanup_orphan_source_files() == 1
    assert not (tmp_path / old['file_path']).exists()
    assert all((tmp_path / item['file_path']).exists() for item in (referenced, reused, fresh))
