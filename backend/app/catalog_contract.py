"""Public list fields only. The type generator imports no runtime database settings."""
from typing import Literal

from pydantic import BaseModel


class CatalogItem(BaseModel):
    id: str
    title: str
    url: str
    created_at: str
    published_at: str | None
    content_type: str
    detected_language: str
    parser_id: str
    topic_ids: list[str]
    has_file: bool
    file_name: str | None
    file_mime: str | None
    file_size: int | None


class MaterialItem(CatalogItem):
    job_id: str
    source_domain: str
    summary: str
    relevance_reason: str
    word_count: int
    quality_status: str
    quality_notes: list[str]
    content_hash: str
    extraction_status: str
    filter_results: dict[str, object]
    qa_confirmed: bool
    document_id: str | None
    document_status: str | None
    can_reselect: bool


class DocumentItem(CatalogItem):
    material_id: str
    version_id: str | None
    status: Literal["queued", "importing", "indexing", "review", "ready", "failed", "uncertain",
                    "deleting", "delete_failed"]
    error: str | None
    chunk_policy: str
    chunk_count: int
    updated_at: str


class DocumentCounts(BaseModel):
    documents: int
    ready: int
    processing: int


class MaterialPage(BaseModel):
    items: list[MaterialItem]
    total: int
    next_cursor: str | None


class DocumentPage(BaseModel):
    items: list[DocumentItem]
    total: int
    next_cursor: str | None
    counts: DocumentCounts
    latest_import_at: str | None
