"""Business-space identity and local, authoritative topic membership."""
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.orm import Session

from .config import Settings, get_settings
from .db import now
from .models import Document, DocumentTopic, DocumentVersion, KnowledgeSpace, Topic


def normalized_name(value: str) -> str:
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', value)).strip().casefold()


_CONFLICT = "当前知识空间已绑定其他 RAGFlow 地址或 Dataset。请恢复原配置，或使用新的 KNOWLEDGE_SPACE_ID。"
_UNBOUND = "当前知识空间尚未绑定。请核对目标，在后端运行 python -m app.bind_space 完成验证和首次绑定。"


class BindingError(ValueError):
    """Space binding problem with an operator-safe message."""


@dataclass(frozen=True)
class BindingState:
    status: Literal["unconfigured", "unbound", "bound", "conflict"]
    verified_at: datetime | None = None
    error: str | None = None


def _provider_base(settings: Settings) -> str:
    # Keep the existing binding identity, including any reverse proxy prefix.
    return settings.ragflow_api_base.rstrip("/").removesuffix("/api/v1")


def binding_state(db: Session) -> BindingState:
    """Read only. Never create even an empty space during config polling."""
    settings = get_settings()
    if settings.app_mode == "demo" or settings.missing("knowledge"):
        return BindingState("unconfigured")
    space = db.get(KnowledgeSpace, settings.namespace)
    if not space or (space.provider_base is None and space.provider_dataset_id is None):
        return BindingState("unbound", error=_UNBOUND)
    if space.provider_base != _provider_base(settings) or space.provider_dataset_id != settings.ragflow_dataset_id:
        return BindingState("conflict", error=_CONFLICT)
    # Pre-upgrade bindings remain usable without an invented verification date.
    return BindingState("bound", verified_at=space.verified_at)


def require_bound_space(db: Session) -> None:
    if get_settings().app_mode == "demo":
        return
    state = binding_state(db)
    if state.status != "bound":
        raise BindingError(state.error or "请先在服务端补齐 RAGFlow 配置。")


def bind_verified_space(db: Session, settings: Settings) -> KnowledgeSpace:
    """Persist the exact target checked by the initialization CLI, in its transaction."""
    if settings.app_mode != "live" or settings.missing("knowledge"):
        raise BindingError("请先在服务端补齐 RAGFlow 配置。")
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert

    # Serialize first binding and refresh in one statement. A legacy placeholder
    # may be filled, but a concurrent winner or a partial binding cannot change.
    table = KnowledgeSpace.__table__
    columns = table.c
    base, dataset_id = _provider_base(settings), settings.ragflow_dataset_id
    target = dict(provider_base=base, provider_dataset_id=dataset_id, verified_at=now())
    stmt = insert(table).values(namespace=settings.namespace, name=settings.knowledge_space_name, **target)
    stmt = stmt.on_conflict_do_update(
        index_elements=[columns.namespace],
        set_=target,
        where=or_(
            and_(columns.provider_base.is_(None), columns.provider_dataset_id.is_(None)),
            and_(columns.provider_base == base, columns.provider_dataset_id == dataset_id),
        ),
    )
    # psycopg does not guarantee a useful rowcount for an upsert. A blocked
    # conflict returns no row, while both insert and refresh return this key.
    if db.get_bind().dialect.name == "postgresql":
        accepted = db.scalar(stmt.returning(columns.namespace)) == settings.namespace
    else:
        accepted = db.execute(stmt).rowcount == 1
    if not accepted:
        raise BindingError(_CONFLICT)
    return db.get(KnowledgeSpace, settings.namespace, populate_existing=True)


def checked_topics(db: Session, ids: list[str]) -> list[str]:
    ids = list(dict.fromkeys(ids))
    valid = set(db.scalars(select(Topic.id).where(Topic.namespace == get_settings().namespace, Topic.id.in_(ids))).all())
    if set(ids) != valid:
        raise ValueError('部分主题不存在或不属于当前知识空间')
    return ids


def document_topics(db: Session, document_id: str) -> list[str]:
    return list(db.scalars(select(DocumentTopic.topic_id).where(DocumentTopic.document_id == document_id)).all())


def set_document_topics(db: Session, document_id: str, ids: list[str], *, merge=False):
    doc = db.scalar(select(Document).where(Document.id == document_id).with_for_update())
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


def scope_documents(db: Session, scope='all', topic_ids=None, document_ids=None, *, indexed=False) -> list[Document]:
    query = select(Document).where(Document.namespace == get_settings().namespace, Document.status == 'ready')
    if indexed:
        query = query.join(DocumentVersion, DocumentVersion.id == Document.version_id).where(
            DocumentVersion.document_id == Document.id, DocumentVersion.withdrawn_at.is_(None),
            DocumentVersion.provider_document_id == Document.provider_document_id,
            DocumentVersion.content_hash == Document.content_hash, DocumentVersion.parser_id == Document.parser_id,
        )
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
