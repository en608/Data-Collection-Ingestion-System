"""Turn a manual selection into document versions and one atomic import job."""
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import get_settings
from .db import now, reserve_sqlite_writer
from .jobs import enqueue_documents
from .knowledge import checked_topics, set_document_topics
from .models import Document, Job, Material
from .routing import validate_parser
from .services import refresh_candidate
from .versions import start_version


class ImportConflict(Exception):
    pass


class MissingCandidate(Exception):
    pass


def _selection(db: Session, ids: list[str]) -> list[Material]:
    namespace = get_settings().namespace
    reserve_sqlite_writer(db)
    rows = db.scalars(select(Material).where(
        Material.id.in_(ids), Material.namespace == namespace,
    ).order_by(Material.id).with_for_update())
    found = {row.id: row for row in rows}
    if set(ids) != found.keys():
        raise MissingCandidate("记录不存在或不属于当前知识空间")
    materials = [found[key] for key in dict.fromkeys(ids)]
    for material in materials:
        job = db.get(Job, material.job_id)
        if not job or job.namespace != namespace:
            raise MissingCandidate("原采集任务不存在或不属于当前知识空间")
        previously_rejected = material.quality_status == "rejected"
        refresh_candidate(material, job, stage="submit")
        if previously_rejected or material.quality_status == "rejected":
            raise ValueError("所选资料包含已明确不符合条件的记录，请先修正。待核验资料仍可提交解析。")
        validate_parser(material.parser_id, material.file_mime, material.content, material.qa_confirmed)
        checked_topics(db, material.topic_ids)
    return materials


def _find_or_create(db: Session, material: Material) -> tuple[Document, bool]:
    query = select(Document).where(
        Document.namespace == material.namespace, Document.content_hash == material.content_hash,
    ).with_for_update()
    doc = db.scalar(query)
    if doc:
        return doc, False
    try:
        with db.begin_nested():
            doc = Document(namespace=material.namespace, material_id=material.id, title=material.title,
                           url=material.url, content_hash=material.content_hash, content_type=material.content_type,
                           parser_id=material.parser_id)
            db.add(doc)
            db.flush()
        return doc, True
    except IntegrityError:
        # Another transaction may have inserted the same content first.
        doc = db.scalar(query)
        if not doc:
            raise
        return doc, False


def _reopen(db: Session, doc: Document):
    unfinished = db.scalars(select(Job.payload).where(
        Job.namespace == doc.namespace, Job.kind.in_(("import", "delete")),
        Job.status.in_(("queued", "running")),
    ))
    if any(doc.id in payload.get("document_ids", []) for payload in unfinished):
        raise ImportConflict("此前导入或删除任务尚未结束，请等待其完成后重新入库")
    doc.status, doc.error, doc.created_at = "queued", None, now()
    doc.provider_document_id, doc.batch = None, None
    doc.indexing_started_at, doc.reindex_requested = None, False
    doc.chunk_count, doc.meta_fields = 0, {}
    doc.parsing_requested = doc.parsing_confirmed = doc.parsing_uncertain = False
    doc.upload_attempted = doc.upload_uncertain = False
    doc.parsed_content, doc.validation_result = "", {}


def _select_document(db: Session, material: Material) -> tuple[Document, bool]:
    doc, created = _find_or_create(db, material)
    if doc.status in {"deleting", "delete_failed"}:
        raise ImportConflict("此前删除同步尚未完成，请完成删除后再入库")
    merge = not created and doc.status != "deleted"
    if merge:
        set_document_topics(db, doc.id, material.topic_ids, merge=True)
        if doc.status != "review" or doc.material_id == material.id:
            return doc, False
        # A different source may have a different URL, date or collection
        # policy. Reuse the remote bytes, but never the old evidence identity.
        history = list(doc.meta_fields.get("selection_history", []))
        history.append({"at": now().isoformat(timespec="milliseconds") + "Z",
                        "previous_material_id": doc.material_id, "material_id": material.id})
        doc.meta_fields = {**doc.meta_fields, "selection_history": history[-20:]}
        doc.reindex_requested = doc.parser_id != material.parser_id
        doc.status, doc.error = "indexing", None
    elif not created:
        _reopen(db, doc)
    doc.material_id = material.id
    doc.title, doc.url = material.title, material.url
    doc.content_type, doc.parser_id = material.content_type, material.parser_id
    doc.chunk_policy = f"ragflow:{doc.parser_id}:default"
    start_version(db, doc, material)
    if not merge:
        set_document_topics(db, doc.id, material.topic_ids)
    return doc, True


def schedule_import(db: Session, material_ids: list[str]) -> tuple[Job, list[str], int]:
    """Caller commits only after every selection and the job have succeeded."""
    materials = _selection(db, material_ids)
    # Acquire locks in digest order across requests, retaining input order
    # for the response and for duplicate selections of a single document.
    decisions = {m.id: _select_document(db, m) for m in sorted(materials, key=lambda m: m.content_hash)}
    all_ids = [decisions[m.id][0].id for m in materials]
    pending = [decisions[m.id][0] for m in materials if decisions[m.id][1]]
    job = enqueue_documents(db, "import", pending)
    if not pending:
        job.status, job.progress, job.stage, job.message = "succeeded", 100, "完成", "所选资料已存在，未重复导入"
    return job, all_ids, len(all_ids) - len(pending)
