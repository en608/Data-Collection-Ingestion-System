import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, select, text

from app.config import get_settings
from app.db import Base, SessionLocal
from app.knowledge import (bind_verified_space, checked_topics, document_topics, normalized_name,
                           require_bound_space, scope_documents, set_document_topics)
from app.migrations import ADDITIONS, missing_columns, upgrade
from app.models import Document, DocumentTopic, Job, KnowledgeSpace, Material, Topic


def _topic(db, name, *, parent=None, namespace=None):
    topic = Topic(namespace=namespace or get_settings().namespace, name=name, normalized_name=normalized_name(name),
                  parent_id=parent.id if parent else None, aliases=[])
    db.add(topic)
    db.flush()
    return topic


def _document(db, name, *, status="ready", namespace=None):
    namespace = namespace or get_settings().namespace
    job = Job(namespace=namespace, kind="collection", payload={"topic": name}, status="succeeded")
    db.add(job)
    db.flush()
    material = Material(namespace=namespace, job_id=job.id, title=name, url=f"https://example.com/{uuid4().hex}",
                        source_domain="example.com", content="原始证据。" * 40, content_hash=uuid4().hex,
                        summary="原始证据", relevance_reason="测试数据", content_type="article", word_count=200,
                        quality_status="eligible", quality_notes=[])
    db.add(material)
    db.flush()
    document = Document(namespace=namespace, material_id=material.id, title=name, url=material.url,
                        content_hash=material.content_hash, content_type="article", status=status,
                        provider_document_id=f"remote-{uuid4().hex}")
    db.add(document)
    db.flush()
    return document


def test_additive_schema_upgrade_preserves_original_records_and_is_repeatable(tmp_path):
    legacy = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    try:
        with legacy.begin() as connection:
            # A pre-upgrade database deliberately has no new parsing/topic/file
            # columns. Unrecognized legacy tables must also remain untouched.
            connection.execute(text("CREATE TABLE materials (id TEXT PRIMARY KEY, namespace TEXT, content TEXT)"))
            connection.execute(text("CREATE TABLE documents (id TEXT PRIMARY KEY, namespace TEXT, provider_document_id TEXT)"))
            connection.execute(text("CREATE TABLE messages (id TEXT PRIMARY KEY, content TEXT, sources JSON)"))
            connection.execute(text("CREATE TABLE legacy_settings (name TEXT PRIMARY KEY, value TEXT)"))
            connection.execute(text("INSERT INTO materials VALUES ('material-1', 'live:old-dify', '原始正文不能丢失')"))
            connection.execute(text("INSERT INTO documents VALUES ('document-1', 'live:old-dify', 'old-remote-id')"))
            connection.execute(text("INSERT INTO messages VALUES ('message-1', '历史答案', '[\"source-1\"]')"))
            connection.execute(text("INSERT INTO legacy_settings VALUES ('custom', 'keep-me')"))
            assert missing_columns(connection)
            upgrade(connection)
            Base.metadata.create_all(connection)
            assert missing_columns(connection) == []
            upgrade(connection)
            assert connection.execute(text("SELECT namespace, content FROM materials")).one() == ("live:old-dify", "原始正文不能丢失")
            assert connection.execute(text("SELECT namespace, provider_document_id FROM documents")).one() == ("live:old-dify", "old-remote-id")
            assert connection.execute(text("SELECT content, sources FROM messages")).one() == ("历史答案", '["source-1"]')
            assert connection.execute(text("SELECT value FROM legacy_settings")).scalar_one() == "keep-me"
            material = connection.execute(text("SELECT topic_ids, parser_id, extraction_status, filter_results, file_path FROM materials")).one()
            assert json.loads(material.topic_ids) == []
            assert material.parser_id == "general"
            assert material.extraction_status == "available"
            assert json.loads(material.filter_results) == {}
            assert material.file_path is None
            document = connection.execute(text("SELECT parsing_requested, upload_uncertain, parsed_content, validation_result FROM documents")).one()
            assert document.parsing_requested == 0 and document.upload_uncertain == 0
            assert document.parsed_content == ""
            assert json.loads(document.validation_result) == {}
            assert json.loads(connection.execute(text("SELECT scope FROM messages")).scalar_one()) == {}
            inspector = inspect(connection)
            assert {"topics", "knowledge_spaces", "document_topics"}.issubset(inspector.get_table_names())
            for table, additions in ADDITIONS.items():
                assert set(additions).issubset({column["name"] for column in inspector.get_columns(table)})
    finally:
        legacy.dispose()


def test_topic_scope_includes_descendants_but_not_ancestors_unrelated_or_unready_docs():
    with SessionLocal() as db:
        parent = _topic(db, "人工智能")
        child = _topic(db, "检索增强生成", parent=parent)
        grandchild = _topic(db, "检索评估", parent=child)
        unrelated = _topic(db, "其他研究")
        root_doc, child_doc, grandchild_doc, other_doc, pending = [
            _document(db, name, status=status) for name, status in [
                ("AI", "ready"), ("RAG", "ready"), ("Eval", "ready"), ("Other", "ready"), ("Pending", "indexing")]]
        for document, topic in [(root_doc, parent), (child_doc, child), (grandchild_doc, grandchild),
                                (other_doc, unrelated), (pending, child)]:
            set_document_topics(db, document.id, [topic.id])
        db.commit()
        assert {doc.id for doc in scope_documents(db, "topics", [parent.id])} == {root_doc.id, child_doc.id, grandchild_doc.id}
        assert {doc.id for doc in scope_documents(db, "topics", [child.id])} == {child_doc.id, grandchild_doc.id}
        assert {doc.id for doc in scope_documents(db, "topics", [grandchild.id])} == {grandchild_doc.id}


def test_empty_unknown_and_foreign_scopes_never_expand_to_all_documents():
    with SessionLocal() as db:
        ready = _document(db, "本空间可用资料")
        not_ready = _document(db, "尚未完成索引", status="indexing")
        deleted = _document(db, "已删除资料", status="deleted")
        foreign = _document(db, "其他空间资料", namespace="ragflow:other")
        foreign_topic = _topic(db, "其他空间主题", namespace="ragflow:other")
        db.add(DocumentTopic(document_id=foreign.id, topic_id=foreign_topic.id))
        db.commit()
        for scope in ("topics", "documents", "unknown"):
            assert scope_documents(db, scope) == []
            assert scope_documents(db, scope, [], []) == []
        assert scope_documents(db, "topics", ["missing-topic"]) == []
        assert scope_documents(db, "topics", [foreign_topic.id]) == []
        assert scope_documents(db, "documents", document_ids=[foreign.id, not_ready.id, deleted.id, "missing-doc"]) == []
        assert [doc.id for doc in scope_documents(db, "documents", document_ids=[ready.id, foreign.id])] == [ready.id]
        assert [doc.id for doc in scope_documents(db, "all")] == [ready.id]


def test_topic_assignment_merge_replace_and_retries_do_not_create_duplicate_relations():
    with SessionLocal() as db:
        document = _document(db, "资料")
        one, two = _topic(db, "主题一"), _topic(db, "主题二")
        set_document_topics(db, document.id, [one.id, one.id])
        set_document_topics(db, document.id, [one.id, two.id, two.id], merge=True)
        set_document_topics(db, document.id, [one.id, two.id], merge=True)
        db.commit()
        assert set(document_topics(db, document.id)) == {one.id, two.id}
        assert len(db.scalars(select(DocumentTopic).where(DocumentTopic.document_id == document.id)).all()) == 2
        set_document_topics(db, document.id, [two.id, two.id])
        db.commit()
        assert document_topics(db, document.id) == [two.id]
        set_document_topics(db, document.id, [])
        db.commit()
        assert document_topics(db, document.id) == []


def test_topic_ids_are_checked_against_the_current_space_before_changes():
    with SessionLocal() as db:
        document = _document(db, "当前空间资料")
        local = _topic(db, "当前主题")
        foreign = _topic(db, "外部主题", namespace="ragflow:other")
        set_document_topics(db, document.id, [local.id])
        db.commit()
        assert checked_topics(db, [local.id, local.id]) == [local.id]
        for bad_id in (foreign.id, "unknown"):
            with pytest.raises(ValueError, match="知识空间"):
                set_document_topics(db, document.id, [bad_id])
        assert document_topics(db, document.id) == [local.id]


def _configure_live(monkeypatch):
    settings = get_settings()
    for key, value in {"app_mode": "live", "knowledge_space_id": "integration-test", "ragflow_api_base": "https://ragflow.example/api/v1/",
                       "ragflow_dataset_id": "dataset-original", "ragflow_api_key": "test-key"}.items():
        monkeypatch.setattr(settings, key, value)
    return settings


@pytest.mark.parametrize("field,new_value", [("ragflow_dataset_id", "dataset-replacement"),
                                           ("ragflow_api_base", "https://different.example/api/v1")])
def test_existing_space_rejects_remote_binding_changes(monkeypatch, field, new_value):
    settings = _configure_live(monkeypatch)
    with SessionLocal() as db:
        space = bind_verified_space(db, settings)
        db.commit()
        original = (space.provider_base, space.provider_dataset_id)
        assert original == ("https://ragflow.example", "dataset-original")
        monkeypatch.setattr(settings, field, new_value)
        with pytest.raises(ValueError, match="已绑定其他"):
            require_bound_space(db)
        db.rollback()
        preserved = db.get(KnowledgeSpace, settings.namespace)
        assert (preserved.provider_base, preserved.provider_dataset_id) == original


def test_equivalent_base_and_new_space_do_not_reuse_wrong_remote_binding(monkeypatch):
    settings = _configure_live(monkeypatch)
    with SessionLocal() as db:
        original = bind_verified_space(db, settings)
        db.commit()
        monkeypatch.setattr(settings, "ragflow_api_base", "https://ragflow.example")
        require_bound_space(db)
        assert settings.namespace == original.namespace
        monkeypatch.setattr(settings, "knowledge_space_id", "second-space")
        monkeypatch.setattr(settings, "ragflow_dataset_id", "dataset-second")
        second = bind_verified_space(db, settings)
        db.commit()
        assert second.namespace != original.namespace
        assert second.provider_dataset_id == "dataset-second"
        assert db.get(KnowledgeSpace, original.namespace).provider_dataset_id == "dataset-original"


def test_topic_names_normalize_case_width_and_spacing():
    assert normalized_name("  ＲＡＧ\t Research  ") == normalized_name("rag research")
