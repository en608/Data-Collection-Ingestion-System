"""Collection, import, review and deletion commands plus task polling."""
import importlib.util

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from . import jobs
from .api_support import job_json, owned, require_config, stamp
from .catalog import collection_candidates
from .config import get_settings
from .db import now, reserve_sqlite_writer, session_dependency
from .ingestion import ImportConflict, MissingCandidate, schedule_import
from .jobs import enqueue, enqueue_documents
from .knowledge import checked_topics
from .models import Conversation, Document, Job, Material
from .operations import RequestKey, accept_job, reserve
from .schemas import CollectionRequest, DocumentReviewRequest, ImportRequest
from .versions import withdraw_version

router = APIRouter(tags=["tasks"])
settings = get_settings()


@router.post("/api/collections", status_code=202)
def create_collection(body: CollectionRequest, key: RequestKey = None, db: Session = Depends(session_dependency)):
    receipt, replay = reserve(db, "collection", key, body.model_dump())
    if replay:
        return job_json(owned(db, Job, receipt.job_id))
    require_config("search")
    if settings.missing("knowledge"):
        raise HTTPException(503, "收集记录按目标知识库隔离。请先配置 RAGFLOW_API_BASE、RAGFLOW_DATASET_ID 和 RAGFLOW_API_KEY，再开始收集。")
    if body.count > settings.max_results:
        raise HTTPException(422, f"单次最多收集 {settings.max_results} 份资料")
    if settings.app_mode == "live" and importlib.util.find_spec("crawl4ai") is None:
        raise HTTPException(503, "未安装 Crawl4AI，请按 README 安装 crawl 扩展与浏览器依赖")
    active = db.scalar(select(func.count()).select_from(Job).where(Job.namespace == settings.namespace, Job.kind == "collection", Job.status.in_(["queued", "running"])))
    if active >= 3:
        raise HTTPException(429, "已有 3 个收集任务等待处理，请稍后再试")
    require_config("knowledge")
    if body.conversation_id:
        owned(db, Conversation, body.conversation_id)
    data = body.model_dump(exclude_none=True)
    data['requested_at'] = stamp(now())
    try:
        data["topic_ids"] = checked_topics(db, body.topic_ids)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    if data["time_range"] == "all":
        data["time_range"] = ""
    job = enqueue(db, "collection", data)
    accept_job(db, receipt, job)
    return job_json(job)


@router.get("/api/collections")
def list_collections(db: Session = Depends(session_dependency)):
    page = db.scalars(select(Job).where(Job.namespace == settings.namespace, Job.kind == "collection")
                      .order_by(Job.created_at.desc(), Job.id.desc()).limit(100)).all()
    summaries = jobs.step_summaries(db, page)
    return [{**job_json(job), "step_summary": summaries[job.id]} for job in page]


@router.get("/api/collections/{job_id}")
def collection_details(job_id: str, db: Session = Depends(session_dependency)):
    job = owned(db, Job, job_id)
    if job.kind != "collection":
        raise HTTPException(404, "收集任务不存在")
    return {"job": {**job_json(job), "step_summary": jobs.step_summary(db, job_id)},
            "materials": collection_candidates(db, job_id)}


@router.post("/api/collections/{job_id}/retry", status_code=202)
def retry_collection(job_id: str, key: RequestKey = None, db: Session = Depends(session_dependency)):
    receipt, replay = reserve(db, "collection_retry", key, {"job_id": job_id})
    if replay:
        return job_json(owned(db, Job, receipt.job_id))
    require_config("search")
    require_config("knowledge")
    owned(db, Job, job_id)
    try:
        job = jobs.retry_collection(db, job_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    accept_job(db, receipt, job)
    return job_json(job)


@router.get("/api/jobs")
def active_jobs(active: bool = True, db: Session = Depends(session_dependency)):
    query = select(Job).where(Job.namespace == settings.namespace)
    if active:
        query = query.where(Job.status.in_(("queued", "running")))
    else:
        query = query.limit(100)
    page = db.scalars(query.order_by(Job.updated_at.desc(), Job.id.desc())).all()
    summaries = jobs.step_summaries(db, page)
    return [{**job_json(job), "step_summary": summaries[job.id]} for job in page]


@router.get("/api/jobs/{job_id}")
def get_job(job_id: str, db: Session = Depends(session_dependency)):
    return {**job_json(owned(db, Job, job_id)), "step_summary": jobs.step_summary(db, job_id)}


@router.post("/api/imports", status_code=202)
def create_import(body: ImportRequest, key: RequestKey = None, db: Session = Depends(session_dependency)):
    receipt, replay = reserve(db, "import", key, body.model_dump())
    if replay:
        return {"job": job_json(owned(db, Job, receipt.job_id)), **receipt.result}
    require_config("knowledge")
    try:
        job, all_ids, skipped = schedule_import(db, body.material_ids)
    except MissingCandidate as error:
        raise HTTPException(404, str(error)) from None
    except ImportConflict as error:
        raise HTTPException(409, str(error)) from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    accept_job(db, receipt, job, document_ids=all_ids, skipped=skipped)
    return {"job": job_json(job), "document_ids": all_ids, "skipped": skipped}


@router.post('/api/documents/{document_id}/review', status_code=202)
def review_document(document_id: str, body: DocumentReviewRequest, key: RequestKey = None,
                    db: Session = Depends(session_dependency)):
    receipt, replay = reserve(db, "review", key, {"document_id": document_id, **body.model_dump()})
    if replay:
        return {"job_id": receipt.job_id, "document_id": document_id}
    require_config('knowledge')
    doc = owned(db, Document, document_id)
    if doc.status != 'review':
        raise HTTPException(409, '只有需检查的文档可以补充信息后重新核验')
    material = db.get(Material, doc.material_id)
    previous = {'content_type': material.declared_type, 'published_at': material.published_at}
    if body.content_type is not None:
        material.declared_type = None if body.content_type == 'unknown' else body.content_type
    if body.published_at is not None:
        material.published_at = body.published_at
    changes = body.model_dump(exclude_none=True)
    if changes:
        history = list(doc.meta_fields.get('review_history', []))
        history.append({'at': stamp(now()), 'previous': previous, 'confirmed': changes})
        doc.meta_fields = {**doc.meta_fields, 'review_history': history[-20:]}
    # A review re-reads indexed chunks and verifies the original collection filters.
    # It never declares success merely because the user supplied a date or type.
    changed = db.execute(update(Document).where(Document.id == doc.id, Document.status == 'review').values(
        status='indexing', error=None, reindex_requested=False, updated_at=now()))
    if not changed.rowcount:
        raise HTTPException(409, '资料状态已变化，请刷新')
    job = enqueue_documents(db, "import", [doc])
    accept_job(db, receipt, job, document_id=document_id)
    return {'job_id': job.id, 'document_id': doc.id}


@router.delete("/api/documents/{document_id}", status_code=202)
def delete_document(document_id: str, key: RequestKey = None, db: Session = Depends(session_dependency)):
    receipt, replay = reserve(db, "delete", key, {"document_id": document_id})
    if replay:
        return {"job": job_json(owned(db, Job, receipt.job_id))}
    require_config("knowledge")
    reserve_sqlite_writer(db)
    doc = db.scalar(select(Document).where(Document.id == document_id,
                                           Document.namespace == settings.namespace).with_for_update())
    if not doc:
        raise HTTPException(404, "记录不存在或不属于当前知识空间")
    if doc.status == "deleting":
        raise HTTPException(409, "删除任务正在执行，请等待结果")
    job = enqueue_documents(db, "delete", [doc])
    if doc.status == "deleted":
        job.status, job.progress, job.message = "succeeded", 100, "资料已删除"
    else:
        withdraw_version(db, doc)
        doc.status, doc.error = "deleting", None
    accept_job(db, receipt, job)
    return {"job": job_json(job)}


@router.post("/api/documents/{document_id}/retry", status_code=202)
def retry_document(document_id: str, key: RequestKey = None, db: Session = Depends(session_dependency)):
    receipt, replay = reserve(db, "retry", key, {"document_id": document_id})
    if replay:
        return {"job": job_json(owned(db, Job, receipt.job_id))}
    require_config("knowledge")
    doc = owned(db, Document, document_id)
    if doc.status not in {"failed", "uncertain", "delete_failed"}:
        raise HTTPException(409, "当前状态无需重试")
    previous = doc.status
    kind = "delete" if previous == "delete_failed" else "import"
    status = "deleting" if kind == "delete" else (
        "indexing" if doc.provider_document_id else ("importing" if previous == "uncertain" else "queued")
    )
    changed = db.execute(update(Document).where(Document.id == document_id, Document.status == previous).values(
        status=status, reindex_requested=previous == "failed" and bool(doc.provider_document_id),
        indexing_started_at=now(), error=None, updated_at=now(),
    ))
    if not changed.rowcount:
        raise HTTPException(409, "资料状态已变化，请刷新后再试")
    job = enqueue_documents(db, kind, [doc], retry=True)
    accept_job(db, receipt, job)
    return {"job": job_json(job)}


