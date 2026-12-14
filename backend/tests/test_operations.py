"""Lost responses must not recreate a task, selection, deletion or model request."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
from threading import Barrier

import pytest
from sqlalchemy import func, select

from app import main, services
from app.config import get_settings
from app.db import SessionLocal, now
from app.models import Conversation, Document, Job, Message, Operation
from app.operations import interrupt_chat, reserve
from app.schemas import ChatRequest

TOPIC = {"topic": "检索增强生成", "count": 2}


def key(value):
    return {"Idempotency-Key": value}


def count(model):
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(model))


def create(client):
    response = client.post("/api/collections", json=TOPIC, headers=key("collect"))
    assert response.status_code == 202, response.text
    task = response.json()
    asyncio.run(services.run_job(task["id"]))
    return client.get("/api/collections/" + task["id"]).json()["materials"][0]["id"]


def events(response):
    assert response.status_code == 200, response.text
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def test_retransmission_and_manual_resubmit_are_distinct(client):
    conversation = client.post("/api/conversations", json={"title": "测试"}, headers=key("one")).json()
    again = client.post("/api/conversations", json={"title": "测试"}, headers=key("one")).json()
    assert again == conversation and count(Conversation) == 1
    body = {**TOPIC, "conversation_id": conversation["id"], "client_turn_id": "turn"}
    task = client.post("/api/collections", json=body, headers=key("one")).json()
    for _ in range(3):
        assert client.post("/api/collections", json=body, headers=key("one")).json() == task
    assert task["payload"]["client_turn_id"] == "turn"
    receipt = client.get("/api/operations/collection/one").json()
    assert receipt["job_id"] == task["id"] and receipt["conversation_id"] == conversation["id"]
    assert receipt["job"] == task and "input_hash" not in receipt
    conflict = client.post("/api/collections", json={**body, "count": 3}, headers=key("one"))
    assert conflict.status_code == 409 and count(Job) == 1
    explicit = client.post("/api/collections", json=body, headers=key("two")).json()
    assert explicit["id"] != task["id"] and count(Job) == 2
    assert client.get("/api/operations/import/one").status_code == 404
    assert len(client.get("/api/jobs?active=true").json()) == 2
    assert client.get("/api/jobs/" + task["id"]).json()["step_summary"]["completed"] == 0
    assert all("step_summary" in j for j in client.get("/api/collections").json())


def test_request_receipts_are_scoped_to_the_current_space(client, monkeypatch):
    created = client.post("/api/conversations", json={}, headers=key("same")).json()
    monkeypatch.setattr(get_settings(), "app_mode", "live")
    assert client.get("/api/operations/conversation/same").status_code == 404
    other = client.post("/api/conversations", json={}, headers=key("same")).json()
    assert created["id"] != other["id"]
    assert client.get("/api/operations/conversation/same").json()["conversation_id"] == other["id"]


@pytest.mark.parametrize("bad", ["", "x" * 97, "a/b", "a b"])
def test_bad_keys_fail_before_writes(client, bad):
    assert client.post("/api/conversations", json={}, headers=key(bad)).status_code == 422
    assert count(Operation) == 0 and count(Conversation) == 0


def test_refused_submission_does_not_consume_key(client):
    missing = client.post("/api/collections", json={**TOPIC, "conversation_id": "absent"}, headers=key("first"))
    assert missing.status_code == 404
    assert not count(Job) and not count(Operation)
    assert client.post("/api/collections", json=TOPIC, headers=key("first")).status_code == 202
    assert count(Job) == count(Operation) == 1


def test_concurrent_request_creates_one_job(client):
    barrier = Barrier(2)

    def send(_):
        barrier.wait(timeout=6)
        result = client.post("/api/collections", json=TOPIC, headers=key("concurrent"))
        assert result.status_code == 202, result.text
        return result.json()["id"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(send, (0, 1)))
    assert ids[0] == ids[1]
    assert count(Job) == count(Operation) == 1


def test_replayed_delete_after_reentry_does_not_remove_new_version(client):
    material = create(client)
    body = {"material_ids": [material]}
    first = client.post("/api/imports", json=body, headers=key("import-1")).json()
    assert client.post("/api/imports", json=body, headers=key("import-1")).json() == first
    assert count(Job) == 2
    asyncio.run(services.run_job(first["job"]["id"]))
    path = "/api/documents/" + first["document_ids"][0]
    original = client.get(path).json()
    deleted = client.delete(path, headers=key("delete-1")).json()["job"]
    asyncio.run(services.run_job(deleted["id"]))
    again = client.post("/api/imports", json=body, headers=key("import-2")).json()
    asyncio.run(services.run_job(again["job"]["id"]))
    assert client.delete(path, headers=key("delete-1")).json()["job"]["id"] == deleted["id"]
    current = client.get(path).json()
    assert current["version_id"] != original["version_id"] and current["status"] == "ready"
    assert count(Job) == 4 and count(Document) == 1
    assert client.get("/api/jobs?active=true").json() == []


def test_answer_replay_preserves_stream_and_rechecks_withdrawn_sources(client):
    body = {"material_ids": [create(client)]}
    task = client.post("/api/imports", json=body).json()
    asyncio.run(services.run_job(task["job"]["id"]))
    question = {"question": "RAG 检索增强生成是什么？"}
    first = events(client.post("/api/chat/messages", json=question, headers=key("ask-1")))
    assert first[0]["request_id"] == "ask-1"
    answer = first[-1]["message"]
    assert answer["sources"][0]["available"] is True
    assert client.delete("/api/documents/" + task["document_ids"][0]).status_code == 202
    replay = events(client.post("/api/chat/messages", json=question, headers=key("ask-1")))
    receipt = client.get("/api/operations/chat/ask-1").json()
    assert replay[-1]["message"]["id"] == answer["id"]
    assert replay[-1]["message"] == receipt["message"]
    assert receipt["status"] == "completed" and receipt["user_message_id"]
    assert receipt["message"]["sources"][0]["availability"] == "withdrawn"
    assert client.post("/api/chat/messages", json={"question": "其他问题"}, headers=key("ask-1")).status_code == 409
    assert count(Message) == 2 and count(Conversation) == 1


@pytest.mark.asyncio
async def test_running_and_disconnected_chat_never_repeat_generation(client):
    body = ChatRequest(question="测试一个中断的请求")
    stream = await main.chat(body, None, "lost")
    assert "event: meta" in await anext(stream.body_iterator)
    assert client.post("/api/chat/messages", json=body.model_dump(), headers=key("lost")).status_code == 409
    await stream.body_iterator.aclose()
    receipt = client.get("/api/operations/chat/lost").json()
    assert receipt["status"] == "interrupted" and receipt["message"] is None
    replay = client.post("/api/chat/messages", json=body.model_dump(), headers=key("lost"))
    assert "event: error" in replay.text and "已中断" in replay.text
    assert count(Message) == 1 and count(Conversation) == 1


def test_startup_only_marks_abandoned_chat_in_this_space(client):
    with SessionLocal.begin() as db:
        old, _ = reserve(db, "chat", "old", {})
        old.created_at = now() - timedelta(days=1)
        reserve(db, "chat", "current", {})
    interrupt_chat(startup=True)
    assert client.get("/api/operations/chat/old").json()["status"] == "interrupted"
    assert client.get("/api/operations/chat/current").json()["status"] == "running"
