"""Additive upgrade from the original Dify schema. Never discard source records."""
from sqlalchemy import inspect, text

ADDITIONS = {
    'materials': {
        'topic_ids': "JSON NOT NULL DEFAULT '[]'", 'parser_id': "VARCHAR(32) NOT NULL DEFAULT 'general'",
        'detected_language': "VARCHAR(16) NOT NULL DEFAULT 'unknown'", 'extraction_status': "VARCHAR(32) NOT NULL DEFAULT 'available'",
        'filter_results': "JSON NOT NULL DEFAULT '{}'", 'qa_confirmed': 'BOOLEAN NOT NULL DEFAULT FALSE', 'declared_type': 'VARCHAR(32)',
        'file_path': 'TEXT', 'file_name': 'TEXT', 'file_mime': 'VARCHAR(128)', 'file_size': 'INTEGER', 'file_sha256': 'VARCHAR(64)',
    },
    'documents': {
        'version_id': 'VARCHAR(36)',
        'parser_id': "VARCHAR(32) NOT NULL DEFAULT 'general'", 'parsing_requested': 'BOOLEAN NOT NULL DEFAULT FALSE',
        'parsing_confirmed': 'BOOLEAN NOT NULL DEFAULT FALSE', 'parsing_uncertain': 'BOOLEAN NOT NULL DEFAULT FALSE',
        'upload_attempted': 'BOOLEAN NOT NULL DEFAULT FALSE', 'upload_uncertain': 'BOOLEAN NOT NULL DEFAULT FALSE',
        'validation_result': "JSON NOT NULL DEFAULT '{}'", 'parsed_content': "TEXT NOT NULL DEFAULT ''",
    },
    'messages': {'scope': "JSON NOT NULL DEFAULT '{}'", 'answer_status': 'VARCHAR(32)'},
    'knowledge_spaces': {'verified_at': 'TIMESTAMP'},
}


def missing_columns(connection):
    inspector = inspect(connection)
    tables = set(inspector.get_table_names())
    return [(table, name, ddl) for table, columns in ADDITIONS.items() if table in tables
            for name, ddl in columns.items() if name not in {col['name'] for col in inspector.get_columns(table)}]


def upgrade(connection):
    for table, name, ddl in missing_columns(connection):
        # Identifiers and DDL come only from the fixed source-code map above.
        connection.execute(text(f'ALTER TABLE {table} ADD COLUMN {name} {ddl}'))


BASELINE = "20261214_document_versions"
TASKS = "20261214_task_steps"


def needs_backup(connection):
    """Include upgrades that only add tables or indexes to existing SQLite data."""
    tables = set(inspect(connection).get_table_names())
    if not tables:
        return False
    if missing_columns(connection) or "schema_migrations" not in tables:
        return True
    return not {"job_steps", "operations"} <= tables or not connection.scalar(
        text("SELECT 1 FROM schema_migrations WHERE revision=:revision"), {"revision": TASKS})


def migrate(connection):
    """Run under the startup schema lock. Never infer versions of past answers."""
    from .db import Base
    from .models import PAGING_INDEXES, SchemaMigration
    from sqlalchemy import insert, select

    upgrade(connection)
    Base.metadata.create_all(connection)
    applied = set(connection.scalars(select(SchemaMigration.revision)))
    if applied - {BASELINE, TASKS} or (TASKS in applied and BASELINE not in applied):
        raise RuntimeError("数据库包含未知迁移版本，请检查应用与数据库版本。")
    if BASELINE not in applied:
        _backfill_versions(connection)
        connection.execute(insert(SchemaMigration).values(revision=BASELINE))
    if TASKS not in applied:
        for index in PAGING_INDEXES:
            index.create(connection, checkfirst=True)
        connection.execute(insert(SchemaMigration).values(revision=TASKS))


def _backfill_versions(connection):
    from sqlalchemy import insert, select, update
    from .models import Document, DocumentVersion, Material

    # Legacy remote upload names were derived from the logical document ID.
    # Retain it as the baseline version key, including for uncertain uploads.
    docs, materials = Document.__table__.c, Material.__table__.c
    eligible = (docs.namespace.startswith("ragflow:") & docs.version_id.is_(None)
                & (docs.status != "deleted"))
    originals = select(
        docs.id, docs.id, docs.material_id, docs.content_hash, materials.file_sha256,
        docs.parser_id, docs.chunk_policy, docs.provider_document_id, docs.created_at,
    ).join(Material, docs.material_id == materials.id).where(
        eligible, docs.namespace == materials.namespace, docs.content_hash == materials.content_hash)
    connection.execute(insert(DocumentVersion).from_select(
        ["id", "document_id", "material_id", "content_hash", "file_sha256",
         "parser_id", "chunk_policy", "provider_document_id", "created_at"], originals))
    matched = select(DocumentVersion.id).where(DocumentVersion.id == docs.id,
                                                DocumentVersion.document_id == docs.id).exists()
    connection.execute(update(Document).where(eligible, matched).values(version_id=docs.id, updated_at=docs.updated_at))
    if connection.scalar(select(docs.id).where(eligible).limit(1)):
        raise RuntimeError("文档与原件归属或内容哈希不一致，升级已中止。请核对备份。")
