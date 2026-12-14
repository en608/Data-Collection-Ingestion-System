"""Conservative retention for unselected candidate material."""
from datetime import timedelta

from sqlalchemy import delete, select

from .config import get_settings
from .db import SessionLocal, now
from .models import Document, DocumentVersion, Job, Material


def cleanup_expired_materials() -> int:
    """Delete expired, unreferenced candidates from completed collections.

    A non-positive retention disables cleanup. Any Document reference protects
    its source material, including failed imports and soft-deleted documents.
    The predicates are evaluated in one DELETE statement rather than selecting
    IDs first, so a later write cannot use a stale eligibility list.
    """
    settings = get_settings()
    if settings.material_retention_days <= 0:
        return 0
    cutoff = now() - timedelta(days=settings.material_retention_days)
    finished_collection = select(Job.id).where(
        Job.id == Material.job_id,
        Job.namespace == settings.namespace,
        Job.kind == "collection",
        Job.status.in_(("succeeded", "partial", "failed")),
    ).exists()
    has_document = select(Document.id).where(Document.material_id == Material.id).exists()
    has_version = select(DocumentVersion.id).where(DocumentVersion.material_id == Material.id).exists()
    statement = delete(Material).where(
        Material.namespace == settings.namespace,
        Material.created_at < cutoff,
        finished_collection,
        ~has_document,
        ~has_version,
    ).execution_options(synchronize_session=False)
    with SessionLocal() as db:
        result = db.execute(statement)
        db.commit()
        return result.rowcount


def cleanup_orphan_source_files() -> int:
    """Remove only old, unreferenced originals across all modes/spaces.

    Saves touch mtime under the same lock, so an original waiting for its new
    Material transaction to commit is protected by the retention grace period.
    """
    import fcntl
    import os
    import re
    import stat
    import time
    from .storage import _source_fd

    settings = get_settings()
    if settings.material_retention_days <= 0:
        return 0
    try:
        fd = _source_fd(settings.data_dir)
    except FileNotFoundError:
        return 0
    removed = 0
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        with SessionLocal() as db:
            referenced = set(db.scalars(select(Material.file_path).where(Material.file_path.is_not(None))).all())
        cutoff = time.time() - max(1, settings.material_retention_days) * 86400
        for name in os.listdir(fd):
            if not re.fullmatch(r'[a-f0-9]{64}\.[a-z0-9]{1,10}', name) or f'source_files/{name}' in referenced:
                continue
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISREG(info.st_mode) and info.st_mtime < cutoff:
                os.unlink(name, dir_fd=fd)
                removed += 1
        return removed
    finally:
        os.close(fd)
