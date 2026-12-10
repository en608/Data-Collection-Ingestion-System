import asyncio
import hmac
import importlib.util
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse, Response
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import demo
from .chat import NO_EVIDENCE, public_sources, retrieve_sources, validate_answer
from .config import get_settings
from .content import prepare_for_index
from .db import SessionLocal, init_db, now, session_dependency
from .jobs import enqueue
from .models import Conversation, Document, Job, Material, Message, WorkerHeartbeat, Topic
from .schemas import (ChatRequest, CollectionRequest, ConversationRequest, ImportRequest, TopicRequest,
                      MaterialUpdate, DocumentTopicsRequest, DocumentReviewRequest)
from .knowledge import (checked_topics, document_topics, ensure_space, normalized_name,
                        set_document_topics, scope_documents)
from .storage import read_source_file
from .routing import choose_parser, validate_parser
from .services import error_text
from . import services

settings = get_settings()
log = logging.getLogger(__name__)
active_conversations: set[str] = set()


@asynccontextmanager
async def lifespan(app):
    init_db()
    yield


app = FastAPI(title="Fieldnotes · 领域资料收集与问答", version="0.2.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins.split(","),
                   allow_methods=["GET", "POST", "PATCH", "DELETE"], allow_headers=["Content-Type", "Authorization"])


@app.middleware("http")
async def optional_auth(request: Request, call_next):
    if settings.service_token and request.url.path.startswith("/api/") and request.url.path != "/api/health":
        if request.method != "OPTIONS":
            supplied = request.headers.get("authorization", "")
            if not hmac.compare_digest(supplied, f"Bearer {settings.service_token}"):
                return JSONResponse(status_code=401, content={"detail": "需要服务访问令牌"})
    return await call_next(request)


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
    return {**data, "topic_ids": document_topics(db, doc.id), "has_file": bool(material.file_path),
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
    return {key: stamp(getattr(message, key)) for key in ("id", "role", "content", "sources", "scope", "created_at")}


def owned(db: Session, model, object_id: str):
    row = db.get(model, object_id)
    if not row or row.namespace != settings.namespace:
        raise HTTPException(404, "记录不存在或不属于当前运行模式")
    return row


def require_config(group: str):
    missing = settings.missing(group)
    if missing:
        raise HTTPException(503, f"真实模式尚未配置：{', '.join(missing)}。请在服务端 .env 配置并重启服务。")
    if group == "knowledge":
        with SessionLocal() as db:
            try:
                ensure_space(db)
                db.commit()
            except ValueError as error:
                raise HTTPException(409, str(error)) from None



@app.get("/api/health")
def health():
    return {"status": "ok", "version": "0.2.0", "mode": settings.app_mode}


@app.get("/api/config")
def config(db: Session = Depends(session_dependency)):
    last_seen = db.scalar(select(func.max(WorkerHeartbeat.last_seen)).where(WorkerHeartbeat.namespace == settings.namespace))
    live_crawl = importlib.util.find_spec("crawl4ai") is not None
    missing = settings.missing()
    if settings.app_mode == "live" and not live_crawl:
        missing += ["CRAWL4AI_DEPENDENCY"]
    binding_error = None
    try:
        ensure_space(db)
        db.commit()
    except ValueError as error:
        db.rollback()
        binding_error = str(error)
        missing += ["KNOWLEDGE_SPACE_BINDING"]
    return {
        "version": "0.2.0", "mode": settings.app_mode,
        "knowledge_space": {"id": settings.knowledge_space_id, "name": settings.knowledge_space_name},
        "knowledge_engine": "demo" if settings.app_mode == "demo" else "ragflow", "binding_error": binding_error,
        "ragflow_version": settings.ragflow_api_version,
        "capabilities": {"search": not settings.missing("search"), "crawl": settings.app_mode == "demo" or live_crawl,
                         "knowledge": not settings.missing("knowledge") and not binding_error, "llm": not settings.missing("llm")},
        "missing_config": missing, "worker": {"online": bool(last_seen and last_seen > now() - timedelta(seconds=20)), "last_seen": stamp(last_seen)},
        "counts": {"materials": db.scalar(select(func.count()).select_from(Material).where(Material.namespace == settings.namespace)),
                   "documents": db.scalar(select(func.count()).select_from(Document).where(Document.namespace == settings.namespace, Document.status != "deleted")),
                   "ready": db.scalar(select(func.count()).select_from(Document).where(Document.namespace == settings.namespace, Document.status == "ready"))},
        "limits": {"max_results": settings.max_results, "max_candidates": settings.max_candidates},
    }


@app.post("/api/collections", status_code=202)
def create_collection(body: CollectionRequest, db: Session = Depends(session_dependency)):
    require_config("search")
    if settings.missing("knowledge"):
        raise HTTPException(503, "收集记录按目标知识库隔离。请先配置 RAGFLOW_API_BASE、RAGFLOW_DATASET_ID 和 RAGFLOW_API_KEY，再开始真实收集。")
    if body.count > settings.max_results:
        raise HTTPException(422, f"单次最多收集 {settings.max_results} 份资料")
    if settings.app_mode == "live" and importlib.util.find_spec("crawl4ai") is None:
        raise HTTPException(503, "未安装 Crawl4AI，请按 README 安装 crawl 扩展与浏览器依赖")
    active = db.scalar(select(func.count()).select_from(Job).where(Job.namespace == settings.namespace, Job.kind == "collection", Job.status.in_(["queued", "running"])))
    if active >= 3:
        raise HTTPException(429, "已有 3 个收集任务等待处理，请稍后再试")
    require_config("knowledge")
    data = body.model_dump()
    data['requested_at'] = stamp(now())
    try:
        data["topic_ids"] = checked_topics(db, body.topic_ids)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    if data["time_range"] == "all":
        data["time_range"] = ""
    job = enqueue(db, "collection", data)
    db.commit()
    return job_json(job)


@app.get("/api/collections")
def list_collections(db: Session = Depends(session_dependency)):
    jobs = db.scalars(select(Job).where(Job.namespace == settings.namespace, Job.kind == "collection").order_by(Job.created_at.desc()).limit(100)).all()
    return [job_json(job) for job in jobs]


@app.get("/api/collections/{job_id}")
def collection_details(job_id: str, db: Session = Depends(session_dependency)):
    job = owned(db, Job, job_id)
    if job.kind != "collection":
        raise HTTPException(404, "收集任务不存在")
    rows = db.scalars(select(Material).where(Material.job_id == job_id).order_by(Material.created_at)).all()
    return {"job": job_json(job), "materials": [material_json(row, db) for row in rows]}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str, db: Session = Depends(session_dependency)):
    return job_json(owned(db, Job, job_id))


@app.get("/api/materials/{material_id}")
def material_details(material_id: str, db: Session = Depends(session_dependency)):
    return material_json(owned(db, Material, material_id), db, True)



def topic_json(topic):
    return {key: getattr(topic, key) for key in ('id', 'name', 'parent_id', 'aliases')}


@app.get('/api/topics')
def list_topics(db: Session = Depends(session_dependency)):
    return [topic_json(topic) for topic in db.scalars(select(Topic).where(Topic.namespace == settings.namespace).order_by(Topic.created_at)).all()]


@app.post('/api/topics', status_code=201)
def create_topic(body: TopicRequest, db: Session = Depends(session_dependency)):
    parent = owned(db, Topic, body.parent_id) if body.parent_id else None
    if parent and parent.parent_id:
        raise HTTPException(422, '首版主题最多两级，请选择顶级主题作为父级')
    name = normalized_name(body.name)
    aliases = list(dict.fromkeys(value.strip() for value in body.aliases if value.strip()))
    if any(len(value) > 80 for value in aliases):
        raise HTTPException(422, '主题别名最多 80 个字符')
    terms = {name, *(normalized_name(value) for value in aliases)}
    for topic in db.scalars(select(Topic).where(Topic.namespace == settings.namespace)).all():
        if terms & {topic.normalized_name, *(normalized_name(value) for value in topic.aliases)}:
            raise HTTPException(409, f'名称或别名已被主题「{topic.name}」使用，请选择已有主题')
    topic = Topic(namespace=settings.namespace, name=body.name, normalized_name=name, parent_id=body.parent_id, aliases=aliases)
    db.add(topic)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '主题已存在，请刷新后选择') from None
    return topic_json(topic)


@app.get('/api/materials/{material_id}/file')
def material_file(material_id: str, db: Session = Depends(session_dependency)):
    material = owned(db, Material, material_id)
    if not material.file_path:
        raise HTTPException(404, '该资料没有保存原文件')
    try:
        content = read_source_file(material.file_path, expected_sha256=material.file_sha256, data_dir=settings.data_dir)
    except (ValueError, OSError) as error:
        raise HTTPException(410, '原文件不可用或完整性验证失败') from error
    from urllib.parse import quote
    name = quote(material.file_name or 'material.bin', safe='')
    disposition = 'inline' if material.file_mime == 'application/pdf' else 'attachment'
    return Response(content, media_type=material.file_mime or 'application/octet-stream', headers={
        'Content-Disposition': f"{disposition}; filename*=UTF-8''{name}", 'X-Content-Type-Options': 'nosniff',
        'Cache-Control': 'no-store', 'Content-Security-Policy': "sandbox",
    })


@app.patch('/api/materials/{material_id}')
def update_material(material_id: str, body: MaterialUpdate, db: Session = Depends(session_dependency)):
    material = owned(db, Material, material_id)
    doc = db.scalar(select(Document).where(Document.namespace == settings.namespace, Document.content_hash == material.content_hash, Document.status != 'deleted'))
    if doc and (body.content_type is not None or body.parser_id is not None):
        raise HTTPException(409, '资料已提交入库；需检查的文档请在知识库中补充信息，其余请先删除后重新选择')
    try:
        if body.topic_ids is not None:
            material.topic_ids = checked_topics(db, body.topic_ids)
        if body.content_type is not None:
            material.declared_type = None if body.content_type == 'unknown' else body.content_type
        result = services.assessment(material, db.get(Job, material.job_id).payload)
        for key, value in result.items():
            if key != 'parser_id':
                setattr(material, key, value)
        proposed = body.parser_id or (choose_parser(material.content_type, material.file_mime) if body.content_type is not None else material.parser_id)
        if proposed != 'qa':
            material.qa_confirmed = False
        elif 'qa_confirmed' in body.model_fields_set:
            material.qa_confirmed = body.qa_confirmed
        material.parser_id = validate_parser(proposed, material.file_mime, material.content, material.qa_confirmed)
        db.commit()
    except ValueError as error:
        db.rollback()
        raise HTTPException(422, str(error)) from None
    return material_json(material, db, True)


@app.post("/api/imports", status_code=202)
def create_import(body: ImportRequest, db: Session = Depends(session_dependency)):
    require_config("knowledge")
    materials = [owned(db, Material, id_) for id_ in dict.fromkeys(body.material_ids)]
    if any(material.quality_status == "rejected" for material in materials):
        raise HTTPException(422, "所选资料包含已明确不符合条件的记录，请先修正；待核验资料可提交解析")
    for material in materials:
        try:
            validate_parser(material.parser_id, material.file_mime, material.content, material.qa_confirmed)
            checked_topics(db, material.topic_ids)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
    new_ids, all_ids, skipped = [], [], 0
    for material in materials:
        doc = db.scalar(select(Document).where(Document.namespace == settings.namespace, Document.content_hash == material.content_hash).with_for_update())
        if doc and doc.status in {'deleting', 'delete_failed'}:
            raise HTTPException(409, '此前删除同步尚未完成，请完成删除后再入库')
        if doc and doc.status != "deleted":
            set_document_topics(db, doc.id, material.topic_ids, merge=True)
            all_ids.append(doc.id)
            if doc.status == 'review' and doc.material_id != material.id:
                # A new explicit selection may carry different collection filters.
                # Reuse the same bytes/remote ID, but audit and revalidate the new
                # request. Merely matching a duplicate never grants ready status.
                history = list(doc.meta_fields.get('selection_history', []))
                history.append({'at': stamp(now()), 'previous_material_id': doc.material_id, 'material_id': material.id})
                doc.meta_fields = {**doc.meta_fields, 'selection_history': history[-20:]}
                doc.material_id = material.id
                doc.reindex_requested = doc.parser_id != material.parser_id
                doc.parser_id = material.parser_id
                doc.status, doc.error = 'indexing', None
                new_ids.append(doc.id)
                continue
            skipped += 1
            continue
        if doc:
            imports = db.scalars(select(Job).where(Job.namespace == settings.namespace, Job.kind == 'import',
                                                   Job.status.in_(['queued', 'running']))).all()
            if any(doc.id in job.payload.get('document_ids', []) for job in imports):
                raise HTTPException(409, '此前导入任务尚未结束，请等待其完成后重新入库')
            doc.status, doc.error = "queued", None
            doc.material_id = material.id
            doc.title, doc.url, doc.content_type = material.title, material.url, material.content_type
            doc.created_at = now()
            doc.provider_document_id, doc.batch = None, None
            doc.indexing_started_at, doc.reindex_requested = None, False
            doc.chunk_count, doc.meta_fields = 0, {}
            doc.parsing_requested = doc.parsing_confirmed = doc.parsing_uncertain = False
            doc.upload_attempted = doc.upload_uncertain = False
            doc.parsed_content, doc.validation_result = '', {}
            doc.parser_id = material.parser_id
            db.flush()
        else:
            try:
                with db.begin_nested():
                    doc = Document(namespace=settings.namespace, material_id=material.id, title=material.title,
                                   url=material.url, content_hash=material.content_hash, content_type=material.content_type, parser_id=material.parser_id)
                    db.add(doc)
                    db.flush()
            except IntegrityError:
                doc = db.scalar(select(Document).where(Document.namespace == settings.namespace, Document.content_hash == material.content_hash))
                set_document_topics(db, doc.id, material.topic_ids, merge=True)
                skipped += 1
                all_ids.append(doc.id)
                continue
        all_ids.append(doc.id)
        new_ids.append(doc.id)
        set_document_topics(db, doc.id, material.topic_ids)
    job = enqueue(db, "import", {"document_ids": new_ids})
    if not new_ids:
        job.status, job.progress, job.stage, job.message = "succeeded", 100, "完成", "所选资料已存在，未重复导入"
    db.commit()
    return {"job": job_json(job), "document_ids": all_ids, "skipped": skipped}


@app.get("/api/documents")
def list_documents(db: Session = Depends(session_dependency)):
    rows = db.scalars(select(Document).where(Document.namespace == settings.namespace, Document.status != "deleted").order_by(Document.created_at.desc())).all()
    return [document_json(doc, db) for doc in rows]


@app.get("/api/documents/{document_id}")
def document_details(document_id: str, db: Session = Depends(session_dependency)):
    doc = owned(db, Document, document_id)
    return {**document_json(doc, db), "content": doc.parsed_content or db.get(Material, doc.material_id).content}


@app.get("/api/documents/{document_id}/chunks")
async def document_chunks(document_id: str, db: Session = Depends(session_dependency)):
    require_config("knowledge")
    doc = owned(db, Document, document_id)
    if doc.status not in {"ready", "review"}:
        raise HTTPException(409, "资料尚未解析或已停止使用，暂不可查看切片")
    if settings.app_mode == "demo":
        material = db.get(Material, doc.material_id)
        normalized, _ = prepare_for_index(doc.title, material.content, doc.content_type)
        chunks = [{"content": part, "enabled": True} for part in normalized.split("\n\n") if part.strip()]
    else:
        try:
            chunks = await services.ragflow().list_chunks(doc.provider_document_id)
        except Exception as error:
            raise HTTPException(502, error_text(error)) from None
    # Preview is bounded; this endpoint does not change retrieval eligibility.
    return {"engine": "demo" if settings.app_mode == "demo" else "ragflow", "total": len(chunks),
            "items": [{"position": i + 1, "content": str(chunk.get("content", "")),
                       "enabled": bool(chunk.get("enabled", True))} for i, chunk in enumerate(chunks[:50])]}



@app.patch('/api/documents/{document_id}/topics')
def update_document_topics(document_id: str, body: DocumentTopicsRequest, db: Session = Depends(session_dependency)):
    doc = owned(db, Document, document_id)
    if doc.status in services.TOMBSTONES:
        raise HTTPException(409, '资料已停止使用，不能调整主题')
    try:
        set_document_topics(db, doc.id, body.topic_ids)
        db.commit()
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    return document_json(doc, db)


@app.post('/api/documents/{document_id}/review', status_code=202)
def review_document(document_id: str, body: DocumentReviewRequest, db: Session = Depends(session_dependency)):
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
    job = enqueue(db, 'import', {'document_ids': [doc.id]})
    db.commit()
    return {'job_id': job.id, 'document_id': doc.id}


@app.delete("/api/documents/{document_id}", status_code=202)
def delete_document(document_id: str, db: Session = Depends(session_dependency)):
    require_config("knowledge")
    doc = owned(db, Document, document_id)
    if doc.status == "deleting":
        raise HTTPException(409, "删除任务正在执行，请等待结果")
    job = enqueue(db, "delete", {"document_ids": [document_id]})
    if doc.status == "deleted":
        job.status, job.progress, job.message = "succeeded", 100, "资料已删除"
    else:
        doc.status, doc.error = "deleting", None
    db.commit()
    return {"job": job_json(job)}


@app.post("/api/documents/{document_id}/retry", status_code=202)
def retry_document(document_id: str, db: Session = Depends(session_dependency)):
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
    job = enqueue(db, kind, {"document_ids": [document_id]})
    db.commit()
    return {"job": job_json(job)}


@app.get("/api/conversations")
def list_conversations(db: Session = Depends(session_dependency)):
    rows = db.scalars(select(Conversation).where(Conversation.namespace == settings.namespace).order_by(Conversation.updated_at.desc()).limit(100)).all()
    return [conversation_json(row) for row in rows]


@app.post("/api/conversations", status_code=201)
def create_conversation(body: ConversationRequest, db: Session = Depends(session_dependency)):
    conversation = Conversation(namespace=settings.namespace, title=body.title or "新对话")
    db.add(conversation)
    db.commit()
    return conversation_json(conversation)


@app.get("/api/conversations/{conversation_id}")
def conversation_details(conversation_id: str, db: Session = Depends(session_dependency)):
    conversation = owned(db, Conversation, conversation_id)
    messages = db.scalars(select(Message).where(Message.conversation_id == conversation_id).order_by(Message.created_at)).all()
    rows = []
    for message in messages:
        data = message_json(message)
        # Historical evidence remains visible, but explicitly marked if withdrawn.
        data["sources"] = [{**source, "available": bool((doc := db.get(Document, source.get("document_id"))) and doc.status == "ready")}
                           for source in (message.sources or [])]
        rows.append(data)
    return {"conversation": conversation_json(conversation), "messages": rows}


def event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.post("/api/chat/messages")
async def chat(body: ChatRequest, request: Request):
    require_config("knowledge")
    require_config("llm")
    scope = {'scope': body.scope, 'topic_ids': sorted(set(body.topic_ids)) if body.scope == 'topics' else [],
             'document_ids': sorted(set(body.document_ids)) if body.scope == 'documents' else []}
    with SessionLocal() as db:
        try:
            if body.scope == 'topics':
                checked_topics(db, body.topic_ids)
            elif body.scope == 'documents':
                for id_ in body.document_ids:
                    owned(db, Document, id_)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        if body.conversation_id:
            conversation = owned(db, Conversation, body.conversation_id)
        else:
            conversation = Conversation(namespace=settings.namespace, title=body.question[:45])
            db.add(conversation)
            db.flush()
        conversation_id = conversation.id
        if conversation_id in active_conversations:
            raise HTTPException(409, "该对话正在生成回答，请稍后再试")
        history_rows = db.scalars(select(Message).where(Message.conversation_id == conversation_id, Message.role == "user").order_by(Message.created_at.desc()).limit(2)).all()
        history = [{"role": row.role, "content": row.content} for row in reversed(history_rows) if row.scope == scope]
        if conversation.title == "新对话":
            conversation.title = body.question[:45]
        conversation.updated_at = now()
        db.add(Message(conversation_id=conversation_id, role="user", content=body.question, sources=[], scope=scope))
        db.commit()
    active_conversations.add(conversation_id)

    async def generate():
        try:
            yield event("meta", {"conversation_id": conversation_id})
            yield event("status", {"message": "正在检索已确认且索引完成的资料…"})
            query = body.question
            # Small follow-ups may need the prior user topic. Past model answers
            # are never supplied as authoritative evidence.
            if history and len(body.question) < 20 and any(word in body.question for word in ("它", "这个", "具体", "继续", "展开")):
                query = history[-1]["content"] + " " + body.question
            sources = await retrieve_sources(query, **scope)
            if not sources:
                answer = NO_EVIDENCE
            elif settings.app_mode == "demo":
                answer = demo.answer(body.question, sources)
            else:
                from .providers.llm import LLMProvider
                model = LLMProvider(settings.llm_api_base, settings.llm_api_key, settings.llm_model)
                yield event("status", {"message": "已找到证据，正在生成并校验引用…"})
                # Buffer the upstream stream until citation IDs and source state
                # are checked. The UI shows progress, not unverified answer tokens.
                chunks = []
                async for part in model.stream(question=body.question, sources=sources, history=history):
                    if await request.is_disconnected():
                        return
                    chunks.append(part)
                answer = validate_answer("".join(chunks), sources)
            with SessionLocal() as db:
                current_ids = {doc.id for doc in scope_documents(db, **scope)}
                if any(source["document_id"] not in current_ids for source in sources):
                    sources = []
                    answer = "回答期间部分来源已移除、变更主题或暂不可用，本次回答未发布。请重新提问以使用最新知识库。"
                message = Message(conversation_id=conversation_id, role="assistant", content=answer, sources=public_sources(sources), scope=scope)
                db.add(message)
                db.get(Conversation, conversation_id).updated_at = now()
                db.commit()
                output = message_json(message)
            yield event("sources", {"sources": public_sources(sources)})
            yield event("delta", {"text": answer})
            yield event("done", {"message": output})
        except asyncio.CancelledError:
            raise
        except Exception as error:
            log.warning("Chat failed (%s)", type(error).__name__)
            yield event("error", {"message": error_text(error)})
        finally:
            active_conversations.discard(conversation_id)

    return StreamingResponse(generate(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
