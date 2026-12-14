"""Read-only catalog queries. Fetching a page never loads an original or parsed body."""
from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, func, or_, select, true, tuple_
from sqlalchemy.orm import Session

from .catalog_contract import DocumentCounts, DocumentItem, DocumentPage, MaterialItem, MaterialPage
from .config import get_settings
from .db import session_dependency
from .models import Document, DocumentTopic, Job, Material, Topic

router = APIRouter(prefix="/api", tags=["catalog"])
Database = Annotated[Session, Depends(session_dependency)]
Identifier = Annotated[str, Field(min_length=1, max_length=36, pattern=r"^[^\x00]+$")]
PROCESSING = ("queued", "importing", "indexing", "deleting")
FAILED = ("failed", "uncertain", "delete_failed")


class PageQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    limit: int = Field(default=20, ge=1, le=100)
    cursor: str | None = Field(default=None, min_length=1, max_length=512)
    q: str = Field(default="", max_length=200, pattern=r"^[^\x00]*$")
    ids: list[Identifier] = Field(default_factory=list, max_length=20)


class MaterialQuery(PageQuery):
    job_id: Identifier | None = None
    status: Literal["all", "pending", "submitted", "rejected"] = "all"


class DocumentQuery(PageQuery):
    status: Literal["all", "processing", "ready", "review", "failed"] = "all"


def _stamp(value: datetime) -> str:
    return value.isoformat(timespec="milliseconds") + "Z"


def _cursor(query: PageQuery, created: datetime, key: str) -> str:
    # The checksum catches stale or mixed filters. Namespace predicates in SQL
    # remain mandatory regardless of the cursor. Keep full microseconds here.
    bounds = [created.isoformat(timespec="microseconds"), key]
    scope = [get_settings().namespace, type(query).__name__, query.model_dump(exclude={"limit", "cursor"}), bounds]
    checksum = sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()[:24]
    return urlsafe_b64encode(json.dumps([*bounds, checksum]).encode()).decode()


def _after(query: PageQuery) -> tuple[datetime, str]:
    try:
        timestamp, key, _ = json.loads(urlsafe_b64decode(query.cursor))
        created = datetime.fromisoformat(timestamp)
        if (created.tzinfo is None and isinstance(key, str) and 0 < len(key) <= 36
                and "\x00" not in key and query.cursor == _cursor(query, created, key)):
            return created, key
    except (ValueError, TypeError):
        pass
    raise HTTPException(422, "分页位置无效或筛选条件已变化，请从第一页重新加载。")


def _page(db: Session, statement, model, query: PageQuery):
    if query.cursor:
        statement = statement.where(tuple_(model.created_at, model.id) < _after(query))
    statement = statement.order_by(model.created_at.desc(), model.id.desc()).limit(query.limit + 1)
    rows = db.execute(statement).mappings().all()
    next_cursor = None
    if len(rows) > query.limit:
        last = rows[query.limit - 1]
        next_cursor = _cursor(query, last["created_at"], last["id"])
    return rows[:query.limit], next_cursor


def _search(keyword: str, *columns):
    # Literal search: a pasted URL may contain '%' or '_'.
    return or_(*(column.icontains(keyword, autoescape=True) for column in columns))


_FILE_FIELDS = (
    Material.published_at, Material.file_name, Material.file_size, Material.file_mime,
    and_(Material.file_path.is_not(None), Material.file_path != "").label("has_file"),
)


def _material_rows(query: MaterialQuery):
    namespace = get_settings().namespace
    reselect = and_(Document.id.is_not(None), Document.status == "review", Document.material_id != Material.id)
    statement = (
        select(Material.id, Material.job_id, Material.created_at, Material.title, Material.url,
               Material.source_domain, Material.content_type, Material.summary, Material.relevance_reason,
               Material.word_count, Material.quality_status, Material.quality_notes, Material.content_hash,
               Material.topic_ids, Material.detected_language, Material.parser_id, Material.extraction_status,
               Material.filter_results, Material.qa_confirmed, *_FILE_FIELDS,
               Document.id.label("document_id"), Document.status.label("document_status"),
               reselect.label("can_reselect"))
        .select_from(Material)
        .join(Job, and_(Job.id == Material.job_id, Job.namespace == namespace, Job.kind == "collection"))
        .outerjoin(Document, and_(Document.namespace == namespace, Document.content_hash == Material.content_hash,
                                  Document.status != "deleted"))
        .where(Material.namespace == namespace)
    )
    if query.job_id:
        statement = statement.where(Material.job_id == query.job_id)
    if query.ids:
        statement = statement.where(Material.id.in_(query.ids))
    if query.q:
        statement = statement.where(_search(query.q, Material.title, Material.source_domain, Material.url))
    if query.status == "pending":
        statement = statement.where(Material.quality_status.in_(("eligible", "pending")),
                                    or_(Document.id.is_(None), reselect))
    elif query.status == "submitted":
        statement = statement.where(Document.id.is_not(None), ~reselect)
    elif query.status == "rejected":
        statement = statement.where(Material.quality_status == "rejected")

    return statement


def collection_candidates(db: Session, job_id: str) -> list[dict]:
    """Legacy task detail in one query, retaining chronological order."""
    statement = _material_rows(MaterialQuery(job_id=job_id)).order_by(Material.created_at, Material.id)
    return [{**row, "created_at": _stamp(row["created_at"])} for row in db.execute(statement).mappings()]


@router.get("/materials")
def list_materials(query: Annotated[MaterialQuery, Query()], db: Database) -> MaterialPage:
    statement = _material_rows(query)
    rows, cursor = _page(db, statement, Material, query)
    total = db.scalar(statement.with_only_columns(func.count()))
    items = [MaterialItem(**{**row, "created_at": _stamp(row["created_at"])}) for row in rows]
    return MaterialPage(items=items, total=total, next_cursor=cursor)


def _documents(legacy=False):
    # Only the compatibility endpoint includes the full nested review metadata.
    fields = (Document.validation_result, Material.quality_notes, Material.filter_results,
              Material.detected_language) if legacy else (
        func.coalesce(Document.validation_result["detected_language"].as_string(),
                      Material.detected_language).label("detected_language"),
    )
    return (
        select(Document.id, Document.material_id, Document.version_id, Document.title, Document.url,
               Document.content_type, Document.parser_id, Document.status, Document.error, Document.chunk_policy,
               Document.chunk_count, Document.created_at, Document.updated_at, *_FILE_FIELDS, *fields)
        .select_from(Document)
        .join(Material, and_(Material.id == Document.material_id, Material.namespace == Document.namespace))
        .where(Document.namespace == get_settings().namespace, Document.status != "deleted")
    )


def _with_topics(db: Session, rows, *, legacy=False):
    if not rows:
        return []
    namespace = get_settings().namespace
    links = (select(DocumentTopic.document_id, DocumentTopic.topic_id)
             .join(Topic, Topic.id == DocumentTopic.topic_id).where(Topic.namespace == namespace))
    if legacy:
        # The unpaged route can exceed the database's bind-parameter limit.
        links = links.join(Document, Document.id == DocumentTopic.document_id).where(
            Document.namespace == namespace, Document.status != "deleted")
    else:
        links = links.where(DocumentTopic.document_id.in_([row["id"] for row in rows]))
    topics = defaultdict(list)
    for doc_id, topic_id in db.execute(links.order_by(DocumentTopic.document_id, DocumentTopic.topic_id)):
        topics[doc_id].append(topic_id)

    items = []
    for row in rows:
        item = dict(row, topic_ids=topics[row["id"]], created_at=_stamp(row["created_at"]),
                    updated_at=_stamp(row["updated_at"]))
        if legacy:
            for key in ("quality_notes", "filter_results", "detected_language"):
                item[key] = row["validation_result"].get(key, row[key])
        items.append(item)
    return items


@router.get("/documents")
def list_documents(db: Database) -> list[dict]:
    statement = _documents(legacy=True).order_by(Document.created_at.desc(), Document.id.desc())
    return _with_topics(db, db.execute(statement).mappings().all(), legacy=True)


@router.get("/v2/documents")
def page_documents(query: Annotated[DocumentQuery, Query()], db: Database) -> DocumentPage:
    statement = _documents()
    filters = []
    if query.ids:
        filters.append(Document.id.in_(query.ids))
    if query.q:
        filters.append(_search(query.q, Document.title, Document.url, Material.file_name))
    if query.status == "processing":
        filters.append(Document.status.in_(PROCESSING))
    elif query.status == "failed":
        filters.append(Document.status.in_(FAILED))
    elif query.status != "all":
        filters.append(Document.status == query.status)

    rows, cursor = _page(db, statement.where(*filters), Document, query)
    # Keep the knowledge-base card independent of the current page and search.
    totals = db.execute(statement.with_only_columns(
        func.count().filter(and_(true(), *filters)).label("total"),
        func.count().label("documents"),
        func.count().filter(Document.status == "ready").label("ready"),
        func.count().filter(Document.status.in_(PROCESSING)).label("processing"),
        func.max(Document.created_at).label("latest"),
    )).one()
    counts = DocumentCounts(documents=totals.documents, ready=totals.ready, processing=totals.processing)
    items = [DocumentItem(**item) for item in _with_topics(db, rows)]
    return DocumentPage(items=items, total=totals.total, next_cursor=cursor, counts=counts,
                        latest_import_at=_stamp(totals.latest) if totals.latest else None)
