import re

from sqlalchemy import select

from .config import get_settings
from .content import excerpt, relevance
from .db import SessionLocal
from .models import Document, Material
from .services import ragflow
from .knowledge import scope_documents

NO_EVIDENCE = "当前知识库资料不足，未找到能够支持这个问题的内容。请先将相关资料入库，或补充收集后再提问。"


async def retrieve_sources(question: str, scope='all', topic_ids=None, document_ids=None) -> list[dict]:
    settings = get_settings()
    with SessionLocal() as db:
        docs = scope_documents(db, scope, topic_ids, document_ids)
        allowed = {doc.provider_document_id: doc for doc in docs if doc.provider_document_id}
        if settings.app_mode == 'demo':
            ranked = []
            for doc in docs:
                material = db.get(Material, doc.material_id)
                content = doc.parsed_content or material.content
                score = relevance(question, doc.title + ' ' + content)
                if score >= 0.16:
                    ranked.append((score, doc, content))
            ranked.sort(key=lambda item: item[0], reverse=True)
            result = []
            for score, doc, content in ranked[:4]:
                paragraphs = [text for text in content.split('\n\n') if len(text) > 25 and not text.startswith('> 本文')]
                paragraphs.sort(key=lambda text: relevance(question, text), reverse=True)
                snippet = paragraphs[0] if paragraphs else content
                result.append({'id': str(len(result) + 1), 'title': doc.title, 'url': doc.url,
                               'excerpt': excerpt(snippet, 400), 'content': snippet,
                               'document_id': doc.id, 'score': round(score, 3)})
            return result
    # An empty whitelist must never reach the provider: empty remote IDs mean all.
    if not allowed:
        return []
    provider = ragflow()
    hits = []
    ids = list(allowed)
    for offset in range(0, len(ids), 100):
        hits.extend(await provider.retrieve(question[:6000], document_ids=ids[offset:offset + 100], top_k=12))
    hits.sort(key=lambda hit: float(hit.get('score') or 0), reverse=True)
    with SessionLocal() as db:
        current_ids = {doc.id for doc in scope_documents(db, scope, topic_ids, document_ids)}
    sources, total = [], 0
    for hit in hits:
        doc = allowed.get(hit.get('document_id'))
        content = str(hit.get('content', '')).strip()
        if not doc or doc.id not in current_ids or not content:
            continue
        if any(source['content'] == content for source in sources):
            continue
        content = content[:4000]
        if total + len(content) > 18000:
            break
        sources.append({'id': str(len(sources) + 1), 'title': doc.title, 'url': doc.url,
                        'excerpt': content, 'content': content, 'document_id': doc.id,
                        'segment_id': hit.get('segment_id'), 'score': float(hit.get('score') or 0)})
        total += len(content)
        if len(sources) == 8:
            break
    return sources

def public_sources(sources: list[dict]) -> list[dict]:
    return [{key: value for key, value in source.items() if key != "content"} for source in sources]


def validate_answer(text: str, sources: list[dict]) -> str:
    # Reject unknown numeric citations rather than laundering them into source links.
    valid = {source["id"] for source in sources}
    cited = set(re.findall(r"\[(\d+)\]", text))
    if cited - valid:
        return "生成结果包含无法核对的引用，因此没有发布该回答。你可以查看下方检索证据，或换一种方式提问。"
    if sources and not cited:
        return "生成结果没有提供可核对的引用，因此没有发布该回答。请查看下方检索证据，或换一种方式提问。"
    return text
