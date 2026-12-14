"""HTTP projections and common checks shared by the API routers."""
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import SessionLocal
from .knowledge import BindingError, document_topics, require_bound_space
from .models import Document, Job, Material
from .versions import with_availability

settings = get_settings()


def stamp(value):
    return value.isoformat(timespec="milliseconds") + "Z" if isinstance(value, datetime) else value


def job_json(job: Job):
    return {key: stamp(getattr(job, key)) for key in (
        "id", "kind", "status", "progress", "stage", "message", "error", "created_at", "updated_at", "payload",
    )}


def document_json(doc: Document, db: Session):
    material = db.get(Material, doc.material_id)
    data = {key: stamp(getattr(doc, key)) for key in (
        "id", "material_id", "title", "url", "content_type", "parser_id", "status", "error", "chunk_policy", "chunk_count", "created_at", "updated_at", "validation_result",
    )}
    return {**data, "version_id": doc.version_id, "topic_ids": document_topics(db, doc.id), "has_file": bool(material.file_path),
            "file_name": material.file_name, "file_mime": material.file_mime, "file_size": material.file_size,
            "detected_language": doc.validation_result.get('detected_language', material.detected_language),
            "published_at": material.published_at, "quality_notes": doc.validation_result.get('quality_notes', material.quality_notes),
            "filter_results": doc.validation_result.get('filter_results', material.filter_results)}


def material_json(material: Material, db: Session, include_content=False):
    data = {key: stamp(getattr(material, key)) for key in (
        "id", "job_id", "title", "url", "source_domain", "published_at", "summary", "relevance_reason",
        "content_type", "word_count", "quality_status", "quality_notes", "content_hash",
        "topic_ids", "parser_id", "detected_language", "extraction_status", "filter_results", "file_name", "file_mime", "file_size", "qa_confirmed",
    )}
    data["has_file"] = bool(material.file_path)
    existing = db.scalar(select(Document).where(
        Document.namespace == settings.namespace, Document.content_hash == material.content_hash, Document.status != "deleted",
    ))
    data['document_id'] = existing.id if existing else None
    data['document_status'] = existing.status if existing else None
    data['can_reselect'] = bool(existing and existing.status == 'review' and existing.material_id != material.id)
    if include_content:
        data["content"] = material.content
    return data


def conversation_json(conversation):
    return {key: stamp(getattr(conversation, key)) for key in ("id", "title", "created_at", "updated_at")}


def message_json(message):
    return {key: stamp(getattr(message, key)) for key in ("id", "role", "content", "sources", "scope", "answer_status", "created_at")}


def owned(db: Session, model, object_id: str):
    row = db.get(model, object_id)
    if not row or row.namespace != settings.namespace:
        raise HTTPException(404, "记录不存在或不属于当前知识空间")
    return row


def require_config(group: str):
    missing = settings.missing(group)
    if missing:
        raise HTTPException(503, f"服务尚未配置：{', '.join(missing)}。请在服务端 .env 配置并重启服务。")
    if group == "knowledge":
        with SessionLocal() as db:
            try:
                require_bound_space(db)
            except BindingError as error:
                raise HTTPException(409, str(error)) from None


def historical_message(db: Session, message):
    data = message_json(message)
    data["sources"] = [with_availability(db, source) for source in message.sources or []
                       if isinstance(source, dict)]
    return data
