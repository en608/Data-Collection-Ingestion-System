import asyncio
import hmac
import importlib.util
import json
import logging
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import demo
from .catalog import router as catalog_router
from .chat import NO_EVIDENCE, evaluate_answer, retrieve_sources, publish_answer
from .api_support import (conversation_json, document_json, historical_message, job_json, material_json,
                          message_json, owned, require_config, stamp)
from .operations import RequestKey, find, interrupt_chat, reserve
from .task_routes import router as task_router
from .config import get_settings
from .content import prepare_for_index
from .db import SessionLocal, init_db, now, session_dependency
from .models import Conversation, Document, Job, Material, Message, WorkerHeartbeat, Topic
from .schemas import ChatRequest, ConversationRequest, TopicRequest, MaterialUpdate, DocumentTopicsRequest
from .knowledge import binding_state, checked_topics, normalized_name, set_document_topics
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
    interrupt_chat(startup=True)
    yield


app = FastAPI(title="Fieldnotes · 领域资料收集与问答", version="0.2.0", lifespan=lifespan)
app.include_router(catalog_router)
app.include_router(task_router)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins.split(","),
                   allow_methods=["GET", "POST", "PATCH", "DELETE"],
                   expose_headers=["X-Operation-State"],
                   allow_headers=["Content-Type", "Authorization", "Idempotency-Key"])


@app.middleware("http")
async def optional_auth(request: Request, call_next):
    if settings.service_token and request.url.path.startswith("/api/") and request.url.path != "/api/health":
        if request.method != "OPTIONS":
            supplied = request.headers.get("authorization", "")
            if not hmac.compare_digest(supplied, f"Bearer {settings.service_token}"):
                return JSONResponse(status_code=401, content={"detail": "需要服务访问令牌"})
    return await call_next(request)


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
    binding = binding_state(db)
    if binding.error:
        missing += ["KNOWLEDGE_SPACE_BINDING"]
    return {
        "version": "0.2.0", "mode": settings.app_mode,
        "knowledge_space": {"id": settings.knowledge_space_id, "name": settings.knowledge_space_name},
        "knowledge_engine": "demo" if settings.app_mode == "demo" else "ragflow", "binding_error": binding.error,
        "binding": {"status": binding.status, "verified_at": stamp(binding.verified_at)},
        "ragflow_version": settings.ragflow_api_version,
        "capabilities": {"search": not settings.missing("search"), "crawl": settings.app_mode == "demo" or live_crawl,
                         "knowledge": not settings.missing("knowledge") and not binding.error, "llm": not settings.missing("llm")},
        "missing_config": missing, "worker": {"online": bool(last_seen and last_seen > now() - timedelta(seconds=20)), "last_seen": stamp(last_seen)},
        "counts": {"materials": db.scalar(select(func.count()).select_from(Material).where(Material.namespace == settings.namespace)),
                   "documents": db.scalar(select(func.count()).select_from(Document).where(Document.namespace == settings.namespace, Document.status != "deleted")),
                   "ready": db.scalar(select(func.count()).select_from(Document).where(Document.namespace == settings.namespace, Document.status == "ready"))},
        "limits": {"max_results": settings.max_results, "max_candidates": settings.max_candidates},
    }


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
        services.refresh_candidate(material, owned(db, Job, material.job_id), stage="edit")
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


@app.get("/api/conversations")
def list_conversations(db: Session = Depends(session_dependency)):
    rows = db.scalars(select(Conversation).where(Conversation.namespace == settings.namespace).order_by(Conversation.updated_at.desc()).limit(100)).all()
    return [conversation_json(row) for row in rows]


@app.post("/api/conversations", status_code=201)
def create_conversation(body: ConversationRequest, key: RequestKey = None, db: Session = Depends(session_dependency)):
    receipt, replay = reserve(db, "conversation", key, body.model_dump())
    if replay:
        return conversation_json(owned(db, Conversation, receipt.conversation_id))
    conversation = Conversation(namespace=settings.namespace, title=body.title or "新对话")
    db.add(conversation)
    if receipt:
        db.flush()
        receipt.conversation_id, receipt.status = conversation.id, "completed"
    db.commit()
    return conversation_json(conversation)


@app.get("/api/conversations/{conversation_id}")
def conversation_details(conversation_id: str, db: Session = Depends(session_dependency)):
    conversation = owned(db, Conversation, conversation_id)
    messages = db.scalars(select(Message).where(Message.conversation_id == conversation_id).order_by(Message.created_at)).all()
    return {"conversation": conversation_json(conversation),
            "messages": [historical_message(db, message) for message in messages]}


def event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def saved_answer(db: Session, receipt):
    if receipt.answer_id is None:
        return None
    owned(db, Conversation, receipt.conversation_id)
    message = db.get(Message, receipt.answer_id)
    if not message or message.conversation_id != receipt.conversation_id or message.role != "assistant":
        raise HTTPException(409, "未找到该请求对应的回答，请核对历史会话。")
    return historical_message(db, message)


@app.get("/api/operations/{action}/{request_id}")
def operation_status(action: str, request_id: str, db: Session = Depends(session_dependency)):
    receipt = find(db, action, request_id)
    if not receipt:
        raise HTTPException(404, "当前空间没有该请求记录")
    job = owned(db, Job, receipt.job_id) if receipt.job_id else None
    return {"action": receipt.action, "request_id": receipt.request_id, "status": receipt.status,
            "job_id": receipt.job_id, "job": job_json(job) if job else None, "result": receipt.result,
            "conversation_id": receipt.conversation_id, "user_message_id": receipt.user_message_id,
            "message": saved_answer(db, receipt)}


SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def replay_chat(db: Session, receipt):
    if receipt.status == "running":
        raise HTTPException(409, "该请求仍在生成回答，请按请求号查询结果。",
                            headers={"X-Operation-State": "running"})
    message = saved_answer(db, receipt)
    frames = [event("meta", {"conversation_id": receipt.conversation_id, "request_id": receipt.request_id})]
    if not message:
        frames.append(event("error", {"message": "回答已中断，问题仍保存在对话中。请重新提问。"}))
    elif receipt.status == "error":
        frames.append(event("error", {"message": message["content"], "answer_status": "error"}))
    else:
        frames.extend([event("sources", {"sources": message["sources"]}),
                       event("delta", {"text": message["content"]}), event("done", {"message": message})])
    return StreamingResponse(iter(frames), media_type="text/event-stream", headers=SSE_HEADERS)


@app.post("/api/chat/messages")
async def chat(body: ChatRequest, request: Request, key: RequestKey = None):
    scope = {'scope': body.scope, 'topic_ids': sorted(set(body.topic_ids)) if body.scope == 'topics' else [],
             'document_ids': sorted(set(body.document_ids)) if body.scope == 'documents' else []}
    with SessionLocal() as db:
        receipt, replay = reserve(db, "chat", key, body.model_dump())
        if replay:
            return replay_chat(db, receipt)
        require_config("knowledge")
        require_config("llm")
        receipt_id = receipt.id if receipt else None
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
        message = Message(conversation_id=conversation_id, role="user", content=body.question, sources=[], scope=scope)
        db.add(message)
        if receipt:
            db.flush()
            receipt.conversation_id, receipt.user_message_id = conversation_id, message.id
        db.commit()
    active_conversations.add(conversation_id)

    async def generate():
        saved = False
        try:
            yield event("meta", {"conversation_id": conversation_id, **({"request_id": key} if key else {})})
            yield event("status", {"message": "正在检索已确认且索引完成的资料…"})
            query = body.question
            # Small follow-ups may need the prior user topic. Past model answers
            # are never supplied as authoritative evidence.
            if history and len(body.question) < 20 and any(word in body.question for word in ("它", "这个", "具体", "继续", "展开")):
                query = history[-1]["content"] + " " + body.question
            sources = await retrieve_sources(query, **scope)
            if not sources:
                answer, status, used = NO_EVIDENCE, "no_evidence", []
            elif settings.app_mode == "demo":
                answer, status, used = demo.answer(body.question, sources), "answered", sources[:3]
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
                answer, status, used = evaluate_answer("".join(chunks), sources)
            output = message_json(publish_answer(conversation_id, scope, answer, status, sources, used,
                                                 receipt_id=receipt_id))
            saved = True
            yield event("sources", {"sources": output["sources"]})
            yield event("delta", {"text": output["content"]})
            yield event("done", {"message": output})
        except asyncio.CancelledError:
            raise
        except Exception as error:
            log.warning("Chat failed (%s)", type(error).__name__)
            try:
                publish_answer(conversation_id, scope, "问答服务暂不可用，请稍后重试。", "error", [], [],
                               receipt_id=receipt_id)
                saved = True
            except Exception as storage_error:
                log.warning("Could not save chat failure (%s)", type(storage_error).__name__)
            yield event("error", {"message": error_text(error), "answer_status": "error"})
        finally:
            active_conversations.discard(conversation_id)
            if receipt_id and not saved:
                interrupt_chat(receipt_id)

    return StreamingResponse(generate(), media_type="text/event-stream", headers=SSE_HEADERS)
