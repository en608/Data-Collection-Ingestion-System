import asyncio
import logging
from urllib.parse import urlsplit

from sqlalchemy import select

from . import demo
from .config import get_settings
from .content import canonical_url, clean_content, excerpt, fingerprint, prepare_for_index, relevance
from .db import SessionLocal, now
from .filtering import assess_material
from .jobs import LostLease, defer, finish, progress, guard_lease
from .knowledge import ensure_space, document_topics
from .models import Document, Job, Material
from .storage import read_source_file, save_source_file
from .routing import choose_parser, validate_parser

log = logging.getLogger(__name__)
TOMBSTONES = {'deleting', 'deleted', 'delete_failed'}


def ragflow():
    from .providers.ragflow import RAGFlowProvider
    settings = get_settings()
    with SessionLocal() as db:
        ensure_space(db)
        db.commit()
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


def assessment(material: Material, request: dict, *, content=None):
    return assess_material(material.content if content is None else content, material.title, material.url, request,
                           published_at=material.published_at,
                           extraction_status=material.extraction_status if content is None else 'available',
                           declared_type=material.declared_type)


def save_material(job_id: str, row: dict, topic: str, is_demo=False) -> bool:
    settings = get_settings()
    content = clean_content(row.get('content') or '')
    title = row.get('title') or urlsplit(row['url']).hostname or '未命名资料'
    request = job_payload(job_id)
    result = assess_material(content, title, row['url'], request, row.get('published_at'), row.get('extraction_status', 'available'))
    notes = result['quality_notes'] + row.get('notes', [])
    score = relevance(topic, title + ' ' + content)
    if not is_demo and content and score < 0.08:
        result['quality_status'] = 'rejected'
        notes.append('正文与主题的关键词关联较弱，已从合格资料中排除')
        result['filter_results']['relevance'] = {'status': 'rejected', 'reason': notes[-1], 'score': score}
    file_fields = {key: row.get(key) for key in ('file_path', 'file_name', 'file_mime', 'file_size', 'file_sha256')}
    if not file_fields['file_path'] and content:
        file_fields = save_source_file(content.encode('utf-8'), 'material.md', file_mime='text/markdown', data_dir=settings.data_dir)
    # PDFs use original bytes: two scanned documents with no preview must not collide.
    digest = file_fields['file_sha256'] if file_fields['file_mime'] == 'application/pdf' else fingerprint(content)
    if not digest or (not content and not file_fields['file_path']):
        return False
    with SessionLocal() as db:
        guard_lease(db)
        if db.scalar(select(Material.id).where(Material.job_id == job_id, Material.content_hash == digest)):
            return False
        from .content import terms
        new_terms = terms(content)
        for old in db.scalars(select(Material).where(Material.job_id == job_id)).all():
            old_terms = terms(old.content)
            if len(new_terms & old_terms) / max(1, len(new_terms | old_terms)) > 0.9:
                notes.append('与本次其他资料文字相似，请核对数字、日期与代码差异')
                break
        db.add(Material(namespace=settings.namespace, job_id=job_id, title=title,
                        url=canonical_url(row['url']), source_domain=urlsplit(row['url']).hostname or '',
                        published_at=row.get('published_at'), content=content, content_hash=digest,
                        summary=excerpt(content) if content else '原文件已保留，等待 RAGFlow 解析后核验正文',
                        relevance_reason=('本地编写的 RAG 演示资料；未进行网络搜索' if is_demo else '实际正文规则核验；未知信息保留待核验，摘要为正文摘录'),
                        content_type=result['content_type'], parser_id=choose_parser(result['content_type'], file_fields['file_mime']), detected_language=result['detected_language'],
                        word_count=len(content), quality_status=result['quality_status'], quality_notes=list(dict.fromkeys(notes)),
                        filter_results=result['filter_results'], topic_ids=request.get('topic_ids', []),
                        extraction_status=row.get('extraction_status', 'available'), **file_fields))
        db.commit()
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
    candidates, seen, search_errors = [], set(), []
    for index, query in enumerate(queries):
        progress(job_id, 5 + index * 5, '搜索候选链接', f'第 {index + 1} 组搜索')
        try:
            rows = await search.search(query, max_results=min(20, max(10, target * 2)), time_range=payload.get('time_range') or None)
            for row in rows:
                normalized = canonical_url(row['url'])
                if normalized not in seen:
                    seen.add(normalized)
                    candidates.append(row)
        except LostLease:
            raise
        except Exception as error:
            search_errors.append(error_text(error))
        if len(candidates) >= settings.max_candidates:
            break
    candidates = candidates[:settings.max_candidates]
    if not candidates:
        finish(job_id, 'failed', '没有获得候选链接', '; '.join(search_errors) or '搜索结果为空，请调整条件')
        return
    with SessionLocal() as db:
        found = len(db.scalars(select(Material.id).where(Material.job_id == job_id, Material.quality_status == 'eligible')).all())
    failures, processed = [], 0

    async def fetch(row):
        try:
            result = await asyncio.wait_for(crawler.fetch(row['url']), timeout=75)
            result['title'] = result.get('title') or row.get('title')
            result['published_at'] = result.get('published_at') or row.get('published_at')
            return result, None
        except Exception as error:
            return None, error_text(error)

    for offset in range(0, len(candidates), settings.crawl_concurrency):
        if found >= target:
            break
        results = await asyncio.gather(*(fetch(row) for row in candidates[offset:offset + settings.crawl_concurrency]))
        for result, error in results:
            processed += 1
            if error:
                failures.append(error)
            elif found < target and save_material(job_id, result, topic):
                found += 1
            progress(job_id, 20 + int(75 * processed / len(candidates)), '抓取并核验正文', f'候选 {len(candidates)} 条 · 已读取 {processed} 条 · 合格 {found} 份 · 读取失败 {len(failures)} 条')
    message = f'完成 {found}/{target} 份合格资料；发现 {len(candidates)} 条候选，读取失败 {len(failures)} 条。待核验资料不计数，可确认后解析。'
    if found < target:
        message += ' 没有用不符合条件的资料凑数。'
    finish(job_id, 'succeeded' if found >= target else 'partial', message, '；'.join((search_errors + failures)[:3]) or None)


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
        guard_lease(db)
        doc = db.scalar(select(Document).where(Document.id == document_id).with_for_update())
        if doc.status in TOMBSTONES and values.get('status') not in TOMBSTONES:
            values.pop('status', None)
            values.pop('error', None)
        for key, value in values.items():
            setattr(doc, key, value)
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
        request = db.get(Job, material.job_id).payload
        result = assessment(material, request, content=content)
        if get_settings().app_mode == 'live' and relevance(request.get('topic', ''), doc.title + ' ' + content) < 0.08:
            result['quality_status'] = 'pending'
            result['quality_notes'].append('解析正文与收集主题关联不足，未开放问答')
            result['filter_results']['relevance'] = {'status': 'pending', 'reason': result['quality_notes'][-1]}
    ready = result['quality_status'] == 'eligible'
    update_doc(document_id, status='ready' if ready else 'review', parsed_content=content,
               validation_result=result, content_type=result['content_type'], chunk_count=len(usable),
               error=None if ready else '；'.join(result['quality_notes']) or '筛选条件仍需核验')


async def import_one(document_id: str) -> bool:
    """Return True while parsing. Upload/parse ambiguity is never blindly replayed."""
    settings, doc = get_settings(), doc_snapshot(document_id)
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
                recovered = await provider.reconcile_document(document_id)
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
                result = await provider.upload_document(document_id, doc['title'], doc['file_name'] or 'material.md', content, doc['file_mime'] or 'text/markdown')
                update_doc(document_id, provider_document_id=result['document_id'], upload_uncertain=False, status='indexing')
                action = None
            doc = doc_snapshot(document_id)
        if doc['status'] in TOMBSTONES:
            return False
        remote_id = doc['provider_document_id']
        if doc['reindex_requested']:
            state = await provider.get_document(remote_id)
            if state['status'] in {'running', 'queued'} and doc['parsing_requested']:
                # A timed-out job may still be active: observe it instead of resubmitting.
                update_doc(document_id, reindex_requested=False, parsing_confirmed=True, parsing_uncertain=False)
            else:
                update_doc(document_id, reindex_requested=False, parsing_requested=False, parsing_confirmed=False,
                           parsing_uncertain=False, meta_fields={**doc['meta_fields'], 'parse_was_rebuild': True})
            doc = doc_snapshot(document_id)
        if not doc['parsing_requested']:
            await provider.configure_document(remote_id, doc['parser_id'], {
                'source_id': document_id, 'source_url': doc['url'], 'content_hash': doc['content_hash'],
                'space_id': settings.knowledge_space_id, 'content_type': doc['content_type'],
            })
            if doc_snapshot(document_id)['status'] in TOMBSTONES:
                return False
            state = update_doc(document_id, parsing_requested=True, parsing_confirmed=False, status='indexing',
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


async def import_documents(job_id: str):
    ids = job_payload(job_id)['document_ids']
    pending = False
    for index, document_id in enumerate(ids):
        progress(job_id, int(90 * index / max(1, len(ids))), '上传、解析与核验', f'正在处理第 {index + 1}/{len(ids)} 份资料')
        pending = await import_one(document_id) or pending
    with SessionLocal() as db:
        docs = db.scalars(select(Document).where(Document.id.in_(ids))).all()
        ready = sum(doc.status == 'ready' for doc in docs)
        needs_action = sum(doc.status in {'review', 'failed', 'uncertain'} for doc in docs)
    message = f'{ready}/{len(ids)} 份资料可用于问答，{needs_action} 份需要处理。'
    if pending:
        defer(job_id, get_settings().indexing_poll_seconds, message + ' 其余等待解析。')
    else:
        finish(job_id, 'succeeded' if ready == len(ids) else 'partial' if ready or any(doc.status == 'review' for doc in docs) else 'failed', message)


async def delete_documents(job_id: str):
    ids = job_payload(job_id)['document_ids']
    failures = []
    for document_id in ids:
        doc = doc_snapshot(document_id)
        try:
            if get_settings().app_mode == 'live':
                provider = ragflow()
                remote_id = doc['provider_document_id']
                if not remote_id and doc['upload_attempted']:
                    recovered = await provider.reconcile_document(document_id)
                    remote_id = recovered['document_id'] if recovered else None
                    if not remote_id:
                        raise RuntimeError('尚不能确认此前上传是否已到达 RAGFlow；资料已停止用于问答，请核对远端后重试删除。')
                if remote_id:
                    await provider.delete_document(remote_id)
            update_doc(document_id, status='deleted', error=None, provider_document_id=None, batch=None)
        except LostLease:
            raise
        except Exception as error:
            failures.append(error_text(error))
            update_doc(document_id, status='delete_failed', error=error_text(error))
    finish(job_id, 'failed' if failures else 'succeeded', '删除同步失败，可重试' if failures else '资料已从知识库移除', '; '.join(failures) or None)


async def run_job(job_id: str):
    with SessionLocal() as db:
        kind = db.get(Job, job_id).kind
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
