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
        'parser_id': "VARCHAR(32) NOT NULL DEFAULT 'general'", 'parsing_requested': 'BOOLEAN NOT NULL DEFAULT FALSE',
        'parsing_confirmed': 'BOOLEAN NOT NULL DEFAULT FALSE', 'parsing_uncertain': 'BOOLEAN NOT NULL DEFAULT FALSE',
        'upload_attempted': 'BOOLEAN NOT NULL DEFAULT FALSE', 'upload_uncertain': 'BOOLEAN NOT NULL DEFAULT FALSE',
        'validation_result': "JSON NOT NULL DEFAULT '{}'", 'parsed_content': "TEXT NOT NULL DEFAULT ''",
    },
    'messages': {'scope': "JSON NOT NULL DEFAULT '{}'"},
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
