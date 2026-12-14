from datetime import datetime
from uuid import uuid4

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, now
from .steps import JobStep  # noqa: F401 - register step storage with Base


def uid():
    return str(uuid4())


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    namespace: Mapped[str] = mapped_column(String(512), index=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    stage: Mapped[str] = mapped_column(String(80), default="等待处理")
    message: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    lease_owner: Mapped[str | None] = mapped_column(String(80), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    run_after: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Material(Base):
    __tablename__ = "materials"
    __table_args__ = (UniqueConstraint("job_id", "content_hash", name="uq_job_content"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    namespace: Mapped[str] = mapped_column(String(512), index=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), index=True)
    title: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    source_domain: Mapped[str] = mapped_column(String(512))
    published_at: Mapped[str | None] = mapped_column(String(80), nullable=True)
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    summary: Mapped[str] = mapped_column(Text)
    relevance_reason: Mapped[str] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(String(32))
    word_count: Mapped[int] = mapped_column(Integer)
    quality_status: Mapped[str] = mapped_column(String(32), default="eligible")
    quality_notes: Mapped[list] = mapped_column(JSON, default=list)
    topic_ids: Mapped[list] = mapped_column(JSON, default=list)
    parser_id: Mapped[str] = mapped_column(String(32), default="general")
    detected_language: Mapped[str] = mapped_column(String(16), default="unknown")
    extraction_status: Mapped[str] = mapped_column(String(32), default="available")
    filter_results: Mapped[dict] = mapped_column(JSON, default=dict)
    qa_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    declared_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    file_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_mime: Mapped[str | None] = mapped_column(String(128), nullable=True)
    file_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("namespace", "content_hash", name="uq_library_content"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    namespace: Mapped[str] = mapped_column(String(512), index=True)
    material_id: Mapped[str] = mapped_column(ForeignKey("materials.id"), index=True)
    title: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    content_type: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    provider_document_id: Mapped[str | None] = mapped_column(String(256), nullable=True)
    # This pointer can change on re-import. Old message references never follow it.
    version_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    batch: Mapped[str | None] = mapped_column(String(256), nullable=True)
    chunk_policy: Mapped[str] = mapped_column(String(80), default="general-structure-v1")
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    indexing_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reindex_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    parser_id: Mapped[str] = mapped_column(String(32), default="general")
    parsing_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    parsing_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    parsing_uncertain: Mapped[bool] = mapped_column(Boolean, default=False)
    upload_attempted: Mapped[bool] = mapped_column(Boolean, default=False)
    upload_uncertain: Mapped[bool] = mapped_column(Boolean, default=False)
    validation_result: Mapped[dict] = mapped_column(JSON, default=dict)
    parsed_content: Mapped[str] = mapped_column(Text, default="")
    meta_fields: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class DocumentVersion(Base):
    __tablename__ = "document_versions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    material_id: Mapped[str] = mapped_column(ForeignKey("materials.id"), index=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    file_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    parser_id: Mapped[str] = mapped_column(String(32))
    chunk_policy: Mapped[str] = mapped_column(String(80))
    provider_document_id: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class SchemaMigration(Base):
    __tablename__ = "schema_migrations"
    revision: Mapped[str] = mapped_column(String(64), primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Operation(Base):
    """One trace per client intent. Never copy questions or answers into receipts."""
    __tablename__ = "operations"
    __table_args__ = (
        UniqueConstraint("namespace", "action", "request_id", name="uq_operation_key"),
        Index("ix_operations_state", "namespace", "status", "updated_at"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    namespace: Mapped[str] = mapped_column(String(512))
    action: Mapped[str] = mapped_column(String(32))
    request_id: Mapped[str] = mapped_column(String(96))
    input_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24))
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id"))
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id"))
    user_message_id: Mapped[str | None] = mapped_column(ForeignKey("messages.id"))
    answer_id: Mapped[str | None] = mapped_column(ForeignKey("messages.id"))
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    namespace: Mapped[str] = mapped_column(String(512), index=True)
    title: Mapped[str] = mapped_column(String(200), default="新对话")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    sources: Mapped[list] = mapped_column(JSON, default=list)
    answer_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    scope: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    namespace: Mapped[str] = mapped_column(String(512), index=True)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=now)


class KnowledgeSpace(Base):
    __tablename__ = "knowledge_spaces"
    namespace: Mapped[str] = mapped_column(String(512), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), default="我的资料库")
    provider_base: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider_dataset_id: Mapped[str | None] = mapped_column(String(256), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Topic(Base):
    __tablename__ = "topics"
    __table_args__ = (UniqueConstraint("namespace", "normalized_name", name="uq_topic_name"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    namespace: Mapped[str] = mapped_column(String(512), index=True)
    name: Mapped[str] = mapped_column(String(80))
    normalized_name: Mapped[str] = mapped_column(String(80))
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("topics.id"), nullable=True)
    aliases: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class DocumentTopic(Base):
    __tablename__ = "document_topics"
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    topic_id: Mapped[str] = mapped_column(ForeignKey("topics.id"), primary_key=True)


# These also need explicit creation when upgrading tables that already exist.
PAGING_INDEXES = (
    Index("ix_materials_catalog", Material.namespace, Material.created_at, Material.id),
    Index("ix_materials_job_catalog", Material.namespace, Material.job_id, Material.created_at, Material.id),
    Index("ix_documents_catalog", Document.namespace, Document.created_at, Document.id),
    Index("ix_jobs_active", Job.namespace, Job.status, Job.run_after, Job.created_at),
)
