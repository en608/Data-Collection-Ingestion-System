from .answers import evaluate_answer
from .config import get_settings
from .content import excerpt, relevance
from .db import SessionLocal, now
from .models import Conversation, Material, Message
from .operations import finish_answer
from .services import ragflow
from .knowledge import scope_documents
from .versions import excerpt_hash, lock_evidence, source_state, with_availability

NO_EVIDENCE = "当前知识库资料不足，未找到能够支持这个问题的内容。请先将相关资料入库，或补充收集后再提问。"


async def retrieve_sources(question: str, scope='all', topic_ids=None, document_ids=None) -> list[dict]:
    settings = get_settings()
    with SessionLocal() as db:
        docs = scope_documents(db, scope, topic_ids, document_ids, indexed=True)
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
                snapshot = excerpt(snippet, 400)
                result.append({'id': str(len(result) + 1), 'title': doc.title, 'url': doc.url,
                               'excerpt': snapshot, 'content': snippet, 'version_id': doc.version_id,
                               'excerpt_sha256': excerpt_hash(snapshot), 'segment_id': excerpt_hash(snippet),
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
        current = {(doc.id, doc.version_id, doc.provider_document_id)
                   for doc in scope_documents(db, scope, topic_ids, document_ids, indexed=True)}
    sources, total = [], 0
    for hit in hits:
        doc = allowed.get(hit.get('document_id'))
        content = str(hit.get('content', '')).strip()
        if (not doc or (doc.id, doc.version_id, doc.provider_document_id) not in current
                or not content or not hit.get("segment_id")):
            continue
        if any(source['content'] == content for source in sources):
            continue
        content = content[:4000]
        if total + len(content) > 18000:
            break
        sources.append({'id': str(len(sources) + 1), 'title': doc.title, 'url': doc.url,
                        'excerpt': content, 'content': content, 'document_id': doc.id,
                        'version_id': doc.version_id, 'excerpt_sha256': excerpt_hash(content),
                        'segment_id': hit.get('segment_id'), 'score': float(hit.get('score') or 0)})
        total += len(content)
        if len(sources) == 8:
            break
    return sources

def public_sources(sources: list[dict]) -> list[dict]:
    return [{key: value for key, value in source.items() if key != "content"} for source in sources]


def publish_answer(conversation_id: str, scope: dict, text: str, status: str,
                   evidence: list[dict], cited: list[dict], *, receipt_id: str | None = None) -> Message:
    """Check every input even if the model chose to cite only a subset."""
    with SessionLocal.begin() as db:
        if evidence:
            lock_evidence(db, evidence)
            eligible = {doc.id for doc in scope_documents(db, **scope, indexed=True)}
            if any(s["document_id"] not in eligible or source_state(db, s) != "current" for s in evidence):
                text = "回答期间部分来源已移除、变更版本或暂不可用，本次回答未发布。请重新提问以使用最新知识库。"
                status, cited = "withdrawn", []
        message = Message(conversation_id=conversation_id, role="assistant", content=text,
                          answer_status=status, scope=scope,
                          sources=[with_availability(db, s) for s in public_sources(cited)])
        db.add(message)
        db.get(Conversation, conversation_id).updated_at = now()
        if receipt_id:
            finish_answer(db, receipt_id, message)
    return message


def validate_answer(text: str, sources: list[dict]) -> str:
    """Compatibility entry point for callers that only need the public text."""
    return evaluate_answer(text, sources)[0]
