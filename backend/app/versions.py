"""Ingestion identities and the lifetime of evidence. All writes use the caller's transaction."""
from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import now, reserve_sqlite_writer
from .models import Document, DocumentVersion, Material, uid


def withdraw_version(db: Session, doc: Document):
    version = db.get(DocumentVersion, doc.version_id) if doc.version_id else None
    if version and version.document_id == doc.id and not version.withdrawn_at:
        version.withdrawn_at = now()


def start_version(db: Session, doc: Document, material: Material):
    if (doc.namespace != material.namespace or doc.content_hash != material.content_hash
            or doc.material_id != material.id):
        raise ValueError("资料与版本归属不一致")
    withdraw_version(db, doc)
    doc.version_id = uid()
    db.add(DocumentVersion(
        id=doc.version_id, document_id=doc.id, material_id=material.id,
        content_hash=material.content_hash, file_sha256=material.file_sha256,
        parser_id=doc.parser_id, chunk_policy=f"ragflow:{doc.parser_id}:default",
        provider_document_id=doc.provider_document_id,
    ))
    db.flush()


def record_index(db: Session, doc: Document):
    """Fill remote identity once. Deletion never erases the historical ID."""
    if not doc.version_id:
        return
    version = db.get(DocumentVersion, doc.version_id)
    if not version or version.document_id != doc.id:
        raise ValueError("文档入库版本不匹配")
    if doc.provider_document_id:
        if version.provider_document_id and version.provider_document_id != doc.provider_document_id:
            raise ValueError("远端文档标识已变更，请核对入库版本")
        version.provider_document_id = doc.provider_document_id
    if doc.parsing_requested or doc.parsing_confirmed:
        version.chunk_policy = doc.chunk_policy
    if doc.status in {"deleted", "deleting", "delete_failed"}:
        withdraw_version(db, doc)


def excerpt_hash(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def source_state(db: Session, source: dict) -> str:
    """An old citation with no version proof remains a readable snapshot only."""
    vid = source.get("version_id")
    excerpt = source.get("excerpt")
    if (not isinstance(vid, str) or not vid or not source.get("segment_id") or not isinstance(excerpt, str)
            or source.get("excerpt_sha256") != excerpt_hash(excerpt)):
        return "unverified"
    version = db.get(DocumentVersion, vid)
    if not version or version.document_id != source.get("document_id"):
        return "unverified"
    doc = db.get(Document, version.document_id)
    if not doc or doc.namespace != get_settings().namespace:
        return "unverified"
    if version.withdrawn_at or doc.version_id != vid or doc.status != "ready":
        return "withdrawn"
    if (not version.provider_document_id or version.provider_document_id != doc.provider_document_id
            or version.content_hash != doc.content_hash or version.parser_id != doc.parser_id):
        return "unverified"
    return "current"


def with_availability(db: Session, source: dict) -> dict:
    status = source_state(db, source)
    return {**source, "available": status == "current", "availability": status}


def lock_evidence(db: Session, sources: list[dict]):
    """Serialize final scope checks with delete, re-index and topic changes."""
    if db.get_bind().dialect.name == "sqlite":
        reserve_sqlite_writer(db)
    else:
        ids = {s["document_id"] for s in sources}
        db.execute(select(Document.id).where(Document.id.in_(ids),
                   Document.namespace == get_settings().namespace)
                   .order_by(Document.id).with_for_update()).all()
