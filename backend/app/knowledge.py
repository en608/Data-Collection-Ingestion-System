"""Business-space identity and local, authoritative topic membership."""
import re
import unicodedata

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import Document, DocumentTopic, KnowledgeSpace, Topic


def normalized_name(value: str) -> str:
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', value)).strip().casefold()


def ensure_space(db: Session) -> KnowledgeSpace:
    settings = get_settings()
    space = db.get(KnowledgeSpace, settings.namespace)
    if not space:
        space = KnowledgeSpace(namespace=settings.namespace, name=settings.knowledge_space_name)
        db.add(space)
        db.flush()
    if settings.app_mode == 'live' and not settings.missing('knowledge'):
        base = settings.ragflow_api_base.rstrip('/')
        if base.endswith('/api/v1'):
            base = base[:-7]
        if space.provider_dataset_id and (space.provider_dataset_id != settings.ragflow_dataset_id or space.provider_base != base):
            raise ValueError('当前知识空间已绑定其他 RAGFlow 地址或 Dataset。请恢复原配置，或使用新的 KNOWLEDGE_SPACE_ID；不能复用旧文档 ID。')
        space.provider_base, space.provider_dataset_id = base, settings.ragflow_dataset_id
    return space


def checked_topics(db: Session, ids: list[str]) -> list[str]:
    ids = list(dict.fromkeys(ids))
    valid = set(db.scalars(select(Topic.id).where(Topic.namespace == get_settings().namespace, Topic.id.in_(ids))).all())
    if set(ids) != valid:
        raise ValueError('部分主题不存在或不属于当前知识空间')
    return ids


def document_topics(db: Session, document_id: str) -> list[str]:
    return list(db.scalars(select(DocumentTopic.topic_id).where(DocumentTopic.document_id == document_id)).all())


def set_document_topics(db: Session, document_id: str, ids: list[str], *, merge=False):
    doc = db.get(Document, document_id)
    if not doc or doc.namespace != get_settings().namespace:
        raise ValueError('文档不存在或不属于当前知识空间')
    ids = checked_topics(db, ids)
    existing = set(document_topics(db, document_id))
    if not merge:
        db.execute(delete(DocumentTopic).where(DocumentTopic.document_id == document_id, DocumentTopic.topic_id.not_in(ids)))
    for topic_id in ids:
        if topic_id not in existing:
            db.add(DocumentTopic(document_id=document_id, topic_id=topic_id))


def expanded_topics(db: Session, ids: list[str]) -> set[str]:
    result = set(ids)
    rows = db.scalars(select(Topic).where(Topic.namespace == get_settings().namespace)).all()
    # Expansion is local and supports descendants without expanding to unrelated topics.
    while True:
        expanded = result | {row.id for row in rows if row.parent_id in result}
        if expanded == result:
            return result
        result = expanded


def scope_documents(db: Session, scope='all', topic_ids=None, document_ids=None) -> list[Document]:
    query = select(Document).where(Document.namespace == get_settings().namespace, Document.status == 'ready')
    if scope == 'topics':
        if not topic_ids:
            return []
        query = query.where(Document.id.in_(select(DocumentTopic.document_id).where(DocumentTopic.topic_id.in_(expanded_topics(db, topic_ids)))))
    elif scope == 'documents':
        if not document_ids:
            return []
        query = query.where(Document.id.in_(document_ids))
    elif scope != 'all':
        return []
    return list(db.scalars(query).all())
