import asyncio
import logging
from typing import Literal
from urllib.parse import urlsplit

from sqlalchemy import select

from . import demo
from .config import get_settings
from .content import canonical_url, clean_content, excerpt, fingerprint, prepare_for_index
from .db import SessionLocal, now, reserve_sqlite_writer
from .filtering import assess_material
from .jobs import (LostLease, document_steps, finish, guard_lease, progress, running_step,
                   start_batch, targets_version)
from .steps import JobStep
from .work_items import (active_document, failed_read, finish_batch, finish_document,
                         mark_document, save_search)
from .knowledge import require_bound_space, document_topics
from .models import Document, Job, Material
from .storage import read_source_file, save_source_file
from .versions import record_index
from .routing import choose_parser, validate_parser

log = logging.getLogger(__name__)
TOMBSTONES = {'deleting', 'deleted', 'delete_failed'}


def ragflow():
    from .providers.ragflow import RAGFlowProvider
    settings = get_settings()
    with SessionLocal() as db:
        require_bound_space(db)
    return RAGFlowProvider(settings.ragflow_api_base, settings.ragflow_api_key, settings.ragflow_dataset_id)


def error_text(error: Exception) -> str:
    text = str(error)[:1800] or type(error).__name__
    settings = get_settings()
    for key in (settings.tavily_api_key, settings.ragflow_api_key, settings.llm_api_key, settings.service_token):
        if key:
            text = text.replace(key, '[REDACTED]')
    return text


def job_payload(job_id: str) -> dict:
    with SessionLocal() as db:
        return dict(db.get(Job, job_id).payload)


def collection_conditions(job: Job) -> dict:
    # Older collections have no requested_at. Anchor them to their original
    # creation time instead of moving the date window on every review.
    conditions = dict(job.payload)
    if not conditions.get("requested_at"):
        conditions["requested_at"] = job.created_at.isoformat() + "Z"
    return conditions


def refresh_candidate(material: Material, job: Job, *, stage: Literal["edit", "submit"]) -> None:
    result = assess_material(material.content, material.title, material.url, collection_conditions(job),
                             published_at=material.published_at, extraction_status=material.extraction_status,
                             declared_type=material.declared_type, stage=stage,
                             check_relevance=get_settings().app_mode == "live")
    # Keep acquisition and similarity warnings separate from transient rule failures.
    source_notes = material.filter_results.get("policy", {}).get("source_notes", [])
    result["filter_results"]["policy"]["source_notes"] = source_notes
    material.quality_notes = list(dict.fromkeys(result["quality_notes"] + source_notes))
    material.quality_status = result["quality_status"]
    material.filter_results = result["filter_results"]
    material.detected_language = result["detected_language"]
    material.content_type = result["content_type"]


def save_material(job_id: str, row: dict, topic: str, is_demo=False, *, item: JobStep | None = None) -> bool:
    settings = get_settings()
    content = clean_content(row.get('content') or '')
    title = row.get('title') or urlsplit(row['url']).hostname or '未命名资料'
    with SessionLocal() as db:
        request = collection_conditions(db.get(Job, job_id))
    request.setdefault("topic", topic)
    result = assess_material(content, title, row['url'], request, row.get('published_at'),
                             row.get('extraction_status', 'available'), stage="capture", check_relevance=not is_demo)
    source_notes = list(row.get('notes', []))
    file_fields = {key: row.get(key) for key in ('file_path', 'file_name', 'file_mime', 'file_size', 'file_sha256')}
    if not file_fields['file_path'] and content:
        file_fields = save_source_file(content.encode('utf-8'), 'material.md', file_mime='text/markdown', data_dir=settings.data_dir)
    # PDFs use original bytes: two scanned documents with no preview must not collide.
    digest = file_fields['file_sha256'] if file_fields['file_mime'] == 'application/pdf' else fingerprint(content)
    if not digest or (not content and not file_fields['file_path']):
        if item:
            raise ValueError("未取得可保存的原件")
        return False
    with SessionLocal.begin() as db:
        step = running_step(db, item) if item else None
        if not step:
            guard_lease(db, job_id)
        if db.scalar(select(Material.id).where(Material.job_id == job_id, Material.content_hash == digest)):
            if step:
                step.status, step.error, step.result = "succeeded", None, {"outcome": "duplicate"}
            return False
        from .content import terms
        new_terms = terms(content)
        for old in db.scalars(select(Material).where(Material.job_id == job_id)).all():
            old_terms = terms(old.content)
            if len(new_terms & old_terms) / max(1, len(new_terms | old_terms)) > 0.9:
                source_notes.append('与本次其他资料文字相似，请核对数字、日期与代码差异')
                break
        result["filter_results"]["policy"]["source_notes"] = source_notes
        notes = result["quality_notes"] + source_notes
        material = Material(namespace=settings.namespace, job_id=job_id, title=title,
                        url=canonical_url(row['url']), source_domain=urlsplit(row['url']).hostname or '',
                        published_at=row.get('published_at'), content=content, content_hash=digest,
                        summary=excerpt(content) if content else '原文件已保留，等待 RAGFlow 解析后核验正文',
                        relevance_reason=('本地编写的 RAG 演示资料；未进行网络搜索' if is_demo else '实际正文规则核验；未知信息保留待核验，摘要为正文摘录'),
                        content_type=result['content_type'], parser_id=choose_parser(result['content_type'], file_fields['file_mime']), detected_language=result['detected_language'],
                        word_count=len(content), quality_status=result['quality_status'], quality_notes=list(dict.fromkeys(notes)),
                        filter_results=result['filter_results'], topic_ids=request.get('topic_ids', []),
                        extraction_status=row.get('extraction_status', 'available'), **file_fields)
        db.add(material)
        if step:
            db.flush()
            step.status, step.error = "succeeded", None
            step.result = {"outcome": material.quality_status, "material_id": material.id}
    return result['quality_status'] == 'eligible'


async def collect(job_id: str):
    settings, payload = get_settings(), job_payload(job_id)
    target = payload['count']
    if settings.app_mode == 'demo':
        progress(job_id, 15, '加载演示资料', '固定本地 RAG 示例；不联网，仍执行所选语言、日期和类型核验')
        found = 0
        for index, row in enumerate(demo.corpus(min(target, 12))):
            found += save_material(job_id, row, 'RAG', is_demo=True)
            progress(job_id, 20 + int(70 * (index + 1) / min(target, 12)), '整理示例资料', f'已整理 {index + 1} 份，合格 {found} 份')
            await asyncio.sleep(0.02)
        finish(job_id, 'succeeded' if found == target else 'partial', f'完成 {found}/{target} 份合格本地 RAG 演示资料。最多 12 份示例；待核验与不符合条件的资料不计入完成数。')
        return
    with SessionLocal() as db:
        require_bound_space(db)
    from .providers.search import TavilyProvider
    from .providers.crawler import CrawlerProvider
    search, crawler = TavilyProvider(settings.tavily_api_key), CrawlerProvider(data_dir=settings.data_dir)
    topic = payload['topic']
    english = payload.get('language') == 'en'
    language = {'zh': '中文', 'en': 'English', 'all': ''}.get(payload.get('language'), '')
    preferences = ({'article': 'article tutorial', 'paper': 'research paper', 'technical': 'technical documentation', 'faq': 'FAQ questions answers'}
                   if english else {'article': '文章 教程', 'paper': '论文 研究', 'technical': '技术文档', 'faq': '常见问题 FAQ'})
    base = ' '.join(filter(None, [topic, payload.get('purpose'), language, preferences.get(payload.get('material_type'), '')]))
    queries = [base, base + (' practical guide' if english else ' 实践 指南'), base + (' research principles' if english else ' 原理 研究')]

    def plan(job):
        return [JobStep(job_id=job.id, kind="search", key=f"search:{i}", position=i,
                        payload={"query": query}) for i, query in enumerate(queries)]

    async def fetch(item):
        row = item.payload
        try:
            result = await asyncio.wait_for(crawler.fetch(row["url"]), timeout=75)
            result["title"] = result.get("title") or row.get("title")
            result["published_at"] = result.get("published_at") or row.get("published_at")
            save_material(job_id, result, topic, item=item)
        except LostLease:
            raise
        except Exception as error:
            failed_read(item, error, error_text(error))

    while True:
        batch = start_batch(job_id, plan, settings.crawl_concurrency)
        if batch and batch[0].kind == "search":
            item = batch[0]
            progress(job_id, 5 + item.position * 5, "搜索候选链接", f"第 {item.position + 1} 组搜索")
            try:
                rows = await search.search(item.payload["query"], max_results=min(20, max(10, target * 2)),
                                           time_range=payload.get("time_range") or None)
                save_search(item, rows)
            except LostLease:
                raise
            except Exception as error:
                failed_read(item, error, error_text(error))
        elif batch:
            # Results commit as they arrive. A slow peer cannot delay another
            # URL's checkpoint, and cancellation leaves unfinished rows resumable.
            try:
                async with asyncio.TaskGroup() as group:
                    tasks = [group.create_task(fetch(item)) for item in batch]
                if any(task.cancelled() for task in tasks):
                    raise asyncio.CancelledError
            except* LostLease as errors:
                raise LostLease("抓取任务租约已过期") from errors
        if not finish_batch(job_id):
            return


def doc_snapshot(document_id: str) -> dict:
    with SessionLocal() as db:
        doc = db.get(Document, document_id)
        material = db.get(Material, doc.material_id)
        values = {column.name: getattr(doc, column.name) for column in Document.__table__.columns}
        values.update(content=material.content, file_path=material.file_path, file_name=material.file_name,
                      file_mime=material.file_mime, file_sha256=material.file_sha256,
                      topic_ids=document_topics(db, doc.id), qa_confirmed=material.qa_confirmed)
        return values


def update_doc(document_id: str, **values):
    with SessionLocal() as db:
        reserve_sqlite_writer(db)
        item = active_document.get()
        task = guard_lease(db, item.job_id if item else None)
        step = running_step(db, item, job=task) if item else None
        doc = db.scalar(select(Document).where(Document.id == document_id).with_for_update())
        if task and (task.namespace != doc.namespace or not targets_version(task.payload, document_id, doc.version_id)):
            return "deleted"  # The task's own version is no longer current.
        if doc.status in TOMBSTONES and values.get('status') not in TOMBSTONES:
            # An unseen upload intent must not force deletion to reconcile a
            # request we never sent. Keep late upload IDs or definite rejection.
            if (values.get("status") == "importing" and values.get("upload_attempted")) or values.get("parsing_requested"):
                return doc.status
            values = {k: v for k, v in values.items()
                      if k in {"provider_document_id", "upload_attempted", "upload_uncertain"}}
            if not values or doc.status == "deleted":
                return doc.status
        for key, value in values.items():
            setattr(doc, key, value)
        record_index(db, doc)
        if step and doc.status in {"ready", "review", "failed", "uncertain", "deleted", "delete_failed"}:
            mark_document(step, doc.status, doc.error)
        doc.updated_at = now()
        db.commit()
        return doc.status


def validate_parsed(document_id: str, chunks: list[dict]):
    usable = [str(chunk.get('content', '')).strip() for chunk in chunks if chunk.get('enabled', True) and str(chunk.get('content', '')).strip()]
    if not usable:
        raise RuntimeError('解析已结束，但没有可用正文片段，未开放问答')
    content = '\n\n'.join(usable)
    with SessionLocal() as db:
        doc = db.get(Document, document_id)
        material = db.get(Material, doc.material_id)
        request = collection_conditions(db.get(Job, material.job_id))
        result = assess_material(content, material.title, material.url, request,
                                 published_at=material.published_at, declared_type=material.declared_type,
                                 stage="parsed", check_relevance=get_settings().app_mode == "live")
    ready = result['quality_status'] == 'eligible'
    update_doc(document_id, status='ready' if ready else 'review', parsed_content=content,
               validation_result=result, content_type=result['content_type'], chunk_count=len(usable),
               error=None if ready else '；'.join(result['quality_notes']) or '筛选条件仍需核验')


async def import_one(document_id: str, *, task: dict | None = None) -> bool:
    """Return True while parsing. Upload/parse ambiguity is never blindly replayed."""
    settings, doc = get_settings(), doc_snapshot(document_id)
    if task is not None and not targets_version(task, document_id, doc["version_id"]):
        return False
    if doc['status'] in TOMBSTONES | {'ready', 'failed', 'review'}:
        return False
    if settings.app_mode == 'demo':
        normalized, _ = prepare_for_index(doc['title'], doc['content'], doc['content_type'])
        chunks = [{'content': part, 'enabled': True} for part in normalized.split('\n\n') if part.strip()]
        try:
            update_doc(document_id, provider_document_id=f'demo:{document_id}', chunk_policy='demo-paragraphs', parsing_confirmed=True)
            validate_parsed(document_id, chunks)
        except Exception as error:
            if isinstance(error, LostLease):
                raise
            update_doc(document_id, status='failed', error=error_text(error))
        return False
    from .providers.errors import ImportUncertain, ProviderError
    action = None
    try:
        validate_parser(doc['parser_id'], doc['file_mime'], doc['content'], doc['qa_confirmed'])
        provider = ragflow()
        if not doc['provider_document_id']:
            if doc['upload_attempted']:
                recovered = await provider.reconcile_document(doc['version_id'] or document_id)
                if not recovered:
                    update_doc(document_id, status='uncertain', upload_uncertain=True,
                               error='尚未找到此前上传结果，不能排除远端仍在处理。请核对 RAGFlow 后重试；系统没有重复上传。')
                    return False
                update_doc(document_id, provider_document_id=recovered['document_id'], status='indexing', upload_uncertain=False, error=None)
            else:
                content = read_source_file(doc['file_path'], expected_sha256=doc['file_sha256'], data_dir=settings.data_dir) if doc['file_path'] else doc['content'].encode('utf-8')
                state = update_doc(document_id, status='importing', upload_attempted=True, indexing_started_at=now(), error=None)
                if state in TOMBSTONES:
                    return False
                action = 'upload'
                marker = doc['version_id'] or document_id
                result = await provider.upload_document(marker, doc['title'], doc['file_name'] or 'material.md', content, doc['file_mime'] or 'text/markdown')
                update_doc(document_id, provider_document_id=result['document_id'], upload_uncertain=False, status='indexing')
                action = None
            doc = doc_snapshot(document_id)
        if doc['status'] in TOMBSTONES:
            return False
        remote_id = doc['provider_document_id']
        if doc['reindex_requested']:
            state = await provider.get_document(remote_id)
            # A transient status/chunk read failure is not a failed parse. A
            # different version can reuse the remote bytes with another parser.
            current = doc['meta_fields'].get('parse_version') == (doc['version_id'] or document_id)
            if doc['parsing_requested'] and (state['status'] in {'running', 'queued'}
                    or (current and state['status'] == 'completed') or not doc['parsing_confirmed']):
                update_doc(document_id, reindex_requested=False)
            else:
                update_doc(document_id, reindex_requested=False, parsing_requested=False, parsing_confirmed=False,
                           parsing_uncertain=False, meta_fields={**doc['meta_fields'], 'parse_was_rebuild': True})
            doc = doc_snapshot(document_id)
            if doc['status'] in TOMBSTONES:
                return False
        if not doc['parsing_requested']:
            await provider.configure_document(remote_id, doc['parser_id'], {
                'source_id': document_id, 'version_id': doc['version_id'] or document_id,
                'source_url': doc['url'], 'content_hash': doc['content_hash'],
                'space_id': settings.knowledge_space_id, 'content_type': doc['content_type'],
            })
            if doc_snapshot(document_id)['status'] in TOMBSTONES:
                return False
            state = update_doc(document_id, parsing_requested=True, parsing_confirmed=False, status='indexing',
                               meta_fields={**doc['meta_fields'], 'parse_version': doc['version_id'] or document_id},
                               indexing_started_at=now(), chunk_policy=f"ragflow:{doc['parser_id']}:default")
            if state in TOMBSTONES:
                return False
            action = 'parse'
            await provider.start_parsing(remote_id)
            update_doc(document_id, parsing_confirmed=True, parsing_uncertain=False)
            action = None
        doc = doc_snapshot(document_id)
        state = await provider.get_document(remote_id)
        if not doc['parsing_confirmed']:
            can_reconcile = state['status'] == 'running' or (state['status'] == 'completed' and not doc['meta_fields'].get('parse_was_rebuild'))
            if not can_reconcile:
                update_doc(document_id, status='uncertain', parsing_uncertain=True, error='解析请求结果尚未确认；未重复提交，请在 RAGFlow 核对任务状态后重试。')
                return False
            update_doc(document_id, parsing_confirmed=True, parsing_uncertain=False)
        if state['status'] in {'failed', 'cancelled'}:
            raise RuntimeError(state.get('error') or 'RAGFlow 解析失败或停止')
        if state['status'] != 'completed':
            if (now() - (doc['indexing_started_at'] or doc['created_at'])).total_seconds() > settings.indexing_timeout_seconds:
                raise RuntimeError('解析等待超时，请检查 RAGFlow 任务与模型配置后重试')
            update_doc(document_id, status='indexing', error=None)
            return True
        validate_parsed(document_id, await provider.list_chunks(remote_id))
        return False
    except LostLease:
        raise
    except ImportUncertain as error:
        flags = {'upload_uncertain': True} if action == 'upload' else {'parsing_uncertain': True}
        update_doc(document_id, status='uncertain', error=error_text(error), **flags)
        return False
    except Exception as error:
        # Explicit upload rejection is safe to retry. Unknown local failures retain intent.
        flags = {'upload_attempted': False} if action == 'upload' and isinstance(error, ProviderError) else {}
        if action == 'parse' and isinstance(error, ProviderError):
            flags.update(parsing_requested=False, parsing_confirmed=False, parsing_uncertain=False)
        update_doc(document_id, status='failed', error=error_text(error), **flags)
        return False


async def delete_one(document_id: str, doc: dict):
    try:
        if get_settings().app_mode == "live":
            provider = ragflow()
            remote_id = doc["provider_document_id"]
            if not remote_id and doc["upload_attempted"]:
                recovered = await provider.reconcile_document(doc["version_id"] or document_id)
                remote_id = recovered["document_id"] if recovered else None
                if not remote_id:
                    raise RuntimeError("尚不能确认此前上传是否已到达 RAGFlow。资料已停止用于问答，请核对远端后重试删除。")
            if remote_id:
                await provider.delete_document(remote_id)
        update_doc(document_id, status="deleted", error=None, provider_document_id=None, batch=None)
    except LostLease:
        raise
    except Exception as error:
        update_doc(document_id, status="delete_failed", error=error_text(error))


async def _document_batch(job_id: str):
    task = job_payload(job_id)
    while True:
        for item in start_batch(job_id, document_steps, 1):
            document_id = item.payload["document_id"]
            doc = doc_snapshot(document_id)
            if doc["namespace"] != get_settings().namespace or not targets_version(task, document_id, doc["version_id"]):
                finish_document(item, "superseded")
                continue
            token = active_document.set(item)
            try:
                waiting = False
                if item.kind == "import":
                    waiting = await import_one(document_id, task=task)
                elif doc["status"] == "deleting":
                    await delete_one(document_id, doc)
                finish_document(item, doc["status"], waiting=waiting)
            finally:
                active_document.reset(token)
        if not finish_batch(job_id):
            return


async def import_documents(job_id: str):
    await _document_batch(job_id)


async def delete_documents(job_id: str):
    await _document_batch(job_id)


async def run_job(job_id: str):
    with SessionLocal() as db:
        job = guard_lease(db, job_id)
        if job.status not in {"queued", "running"}:
            return
        kind = job.kind
    try:
        if kind == 'collection':
            await collect(job_id)
        elif kind == 'import':
            await import_documents(job_id)
        elif kind == 'delete':
            await delete_documents(job_id)
        else:
            raise RuntimeError('未知任务类型')
    except LostLease:
        raise
    except Exception as error:
        log.warning('Job %s failed (%s)', job_id, type(error).__name__)
        finish(job_id, 'failed', '任务未完成，请检查错误信息', error_text(error))
