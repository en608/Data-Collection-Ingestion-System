"""Bounded worker turns, expired leases and resumable DB checkpoints."""
import asyncio
import socket
from collections import Counter
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import jobs, services
from app.config import get_settings
from app.db import SessionLocal, now
from app.knowledge import bind_verified_space
from app.models import Job, JobStep, Material
from app.providers.crawler import CrawlerProvider
from app.providers.errors import ProviderError
from app.providers.search import TavilyProvider


BODY = "图神经网络结合邻居消息更新节点特征。实验固定数据来源与训练设置，再比较预测结果和实际标注。" * 6
URL = "https://example.org/notes/"


@pytest.fixture(autouse=True)
def live(monkeypatch):
    def reject_network(*args, **kwargs):
        pytest.fail("This suite requires mocked providers")

    monkeypatch.setattr(socket, "getaddrinfo", reject_network)
    monkeypatch.setattr(socket.socket, "connect", reject_network)
    cfg = get_settings()
    for key, value in dict(app_mode="live", knowledge_space_id="steps", ragflow_api_base="https://kb.invalid",
                           ragflow_dataset_id="test", ragflow_api_key="fixture", tavily_api_key="fixture",
                           indexing_poll_seconds=3600, crawl_concurrency=2, max_candidates=50).items():
        monkeypatch.setattr(cfg, key, value)
    with SessionLocal.begin() as db:
        bind_verified_space(db, cfg)
    return cfg


def collection(count=2):
    with SessionLocal.begin() as db:
        return jobs.enqueue(db, "collection", {"topic": "图神经网络", "count": count}).id


def page(index):
    return {"title": f"资料 {index}", "url": URL + str(index), "content": BODY + str(index)}


async def dispatch(lease):
    token = jobs.active_lease.set(lease)
    try:
        await services.run_job(lease.job_id)
    finally:
        jobs.active_lease.reset(token)


async def turn(expected):
    lease = jobs.claim_lease("worker")
    assert lease is not None and lease.job_id == expected
    await dispatch(lease)
    return lease


def expire(job_id):
    with SessionLocal.begin() as db:
        db.get(Job, job_id).lease_until = now() - timedelta(seconds=1)


def due_now(job_id):
    with SessionLocal.begin() as db:
        db.get(Job, job_id).run_after = now()
        for step in jobs.steps_for(db, job_id):
            if step.status in jobs.PENDING:
                step.run_after = now()


async def test_interrupted_batch_preserves_its_completed_url_and_fences_reused_owner(monkeypatch):
    searches, fetched = [], Counter()
    blocked = asyncio.Event()

    async def search(self, query, **kwargs):
        searches.append(query)
        return [{"url": URL + str(i)} for i in range(3)]

    async def fetch(self, url):
        fetched[url] += 1
        if url == URL + "1" and fetched[url] == 1:
            blocked.set()
            await asyncio.Future()
        return page(url[-1])

    monkeypatch.setattr(TavilyProvider, "search", search)
    monkeypatch.setattr(CrawlerProvider, "fetch", fetch)
    key = collection(3)
    for i in range(3):
        await turn(key)
        assert len(searches) == i + 1 and not fetched
    first = jobs.claim_lease("worker")
    task = asyncio.create_task(dispatch(first))
    await asyncio.wait_for(blocked.wait(), 8)
    # The other URL must be committed even while its peer has not returned.
    with SessionLocal() as db:
        assert jobs.eligible_count(db, key) == 1
        assert jobs.step_summary(db, key)["completed"] == 4
        orphan = db.scalar(select(JobStep).where(JobStep.status == "running"))
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    expire(key)
    replacement = jobs.claim_lease("worker")
    assert replacement.generation == first.generation + 1
    with SessionLocal() as db:
        deadline = db.get(Job, key).lease_until
    jobs.heartbeat(first.owner, first)
    token = jobs.active_lease.set(first)
    try:
        with pytest.raises(jobs.LostLease):
            services.save_material(key, page(1), "图神经网络", item=orphan)
        with pytest.raises(jobs.LostLease):
            jobs.finish(key, "failed")
    finally:
        jobs.active_lease.reset(token)
    with SessionLocal() as db:
        assert db.get(Job, key).lease_until == deadline
    await dispatch(replacement)
    with SessionLocal() as db:
        assert db.get(Job, key).status == "succeeded"
        summary = jobs.step_summary(db, key)
        assert summary["completed"] == summary["total"] == 6
        assert [q["duplicates"] for q in summary["queries"]] == [0, 3, 3]
    assert len(searches) == 3 and fetched == {URL + "0": 1, URL + "1": 2, URL + "2": 1}


async def test_failed_reads_retry_independently_and_keep_old_candidates(live, monkeypatch, client):
    attempts = Counter()

    async def search(self, query, **kwargs):
        attempts[query] += 1
        if len(attempts) == 1 and attempts[query] == 1:
            raise ProviderError("暂时不可用", status_code=503)
        return [{"url": URL + str(i) + "?utm_source=test"} for i in range(3)]

    async def fetch(self, url):
        index = url.split("?")[0][-1]
        attempts[index] += 1
        if index == "2" and attempts[index] == 1:
            raise ProviderError("读取失败", status_code=403)
        return page(index)

    monkeypatch.setattr(TavilyProvider, "search", search)
    monkeypatch.setattr(CrawlerProvider, "fetch", fetch)
    key = collection(3)
    assert services.save_material(key, page(0), "图神经网络")  # pre-upgrade progress
    await turn(key)
    due_now(key)
    for _ in range(4):
        await turn(key)
    with SessionLocal() as db:
        job = db.get(Job, key)
        assert job.status == "partial"
        summary = jobs.step_summary(db, key)
        assert summary["failed"] == summary["retries"] == 1 and summary["retryable"]
        assert jobs.step_summaries(db, [job])[key] == {k: v for k, v in summary.items() if k != "queries"}
    with monkeypatch.context() as patch, SessionLocal.begin() as db:
        patch.setattr(live, "knowledge_space_id", "other")
        with pytest.raises(ValueError):
            jobs.retry_collection(db, key)
    for _ in range(2):
        retry = client.post(f"/api/collections/{key}/retry", headers={"Idempotency-Key": "retry-first"})
        assert retry.status_code == 202 and retry.json()["id"] == key
    await turn(key)
    with SessionLocal() as db:
        assert db.get(Job, key).status == "succeeded"
        assert jobs.eligible_count(db, key) == 3
        assert jobs.step_summary(db, key)["retries"] == 2
        with pytest.raises(ValueError):
            jobs.retry_collection(db, key)
    assert attempts["0"] == 0 and attempts["1"] == 1 and attempts["2"] == 2
    assert sum(attempts.values()) == 7  # three queries + one retry, three URL reads


class Remote:
    def __init__(self):
        self.uploads = []
        self.starts = []
        self.waiting = False
        self.fail_next = False
        self.interrupt = False

    async def upload_document(self, marker, *args):
        self.uploads.append(marker)
        if self.interrupt:
            raise asyncio.CancelledError
        if self.fail_next:
            self.fail_next = False
            raise ProviderError("明确拒绝", status_code=400)
        return {"document_id": marker}

    async def reconcile_document(self, marker):
        assert marker in self.uploads
        return {"document_id": marker}

    async def configure_document(self, *args):
        pass

    async def start_parsing(self, remote_id):
        self.starts.append(remote_id)

    async def get_document(self, remote_id):
        return {"status": "running" if self.waiting else "completed"}

    async def list_chunks(self, remote_id):
        return [{"content": BODY}]

    async def delete_document(self, remote_id):
        assert remote_id in self.uploads


def batch(client, size):
    key = collection(size)
    for index in range(size):
        assert services.save_material(key, page(index), "图神经网络")
    jobs.finish(key)
    with SessionLocal() as db:
        ids = list(db.scalars(select(Material.id).where(Material.job_id == key).order_by(Material.url)))
    result = client.post("/api/imports", json={"material_ids": ids}).json()
    return result["job"]["id"], result["document_ids"]


async def test_waiting_document_yields_and_failed_sibling_can_retry_alone(client, monkeypatch):
    remote = Remote()
    monkeypatch.setattr(services, "ragflow", lambda: remote)
    key, (first, second, third) = batch(client, 3)
    remote.waiting = True
    await turn(key)
    assert len(remote.uploads) == 1
    remote.waiting, remote.fail_next = False, True
    await turn(key)
    await turn(key)
    assert [services.doc_snapshot(doc)["status"] for doc in (first, second, third)] == ["indexing", "failed", "ready"]
    assert jobs.claim_lease("worker") is None  # no spin while waiting on the parser
    retry = client.post(f"/api/documents/{second}/retry").json()["job"]
    deletion = client.delete(f"/api/documents/{third}").json()["job"]
    await turn(deletion["id"])  # delete wins over the earlier retry
    await turn(retry["id"])
    assert client.get("/api/jobs/" + retry["id"]).json()["step_summary"]["retries"] == 1
    due_now(key)
    await turn(key)
    assert [services.doc_snapshot(doc)["status"] for doc in (first, second, third)] == ["ready", "ready", "deleted"]
    assert len(remote.uploads) == 4 and len(set(remote.starts)) == len(remote.starts) == 3
    with SessionLocal() as db:
        stats = jobs.step_summary(db, key)
        assert stats["polls"] == stats["failed"] == 1 and stats["retries"] == 0
        assert db.get(Job, key).status == "partial"


@pytest.mark.parametrize("stage", ["upload", "parse"])
async def test_worker_crash_after_remote_write_reconciles_the_same_version(client, monkeypatch, stage):
    remote = Remote()
    remote.interrupt = stage == "upload"
    if stage == "parse":
        async def interrupted_start(remote_id):
            remote.starts.append(remote_id)
            raise asyncio.CancelledError
        monkeypatch.setattr(remote, "start_parsing", interrupted_start)
    monkeypatch.setattr(services, "ragflow", lambda: remote)
    key, (doc_id,) = batch(client, 1)
    with pytest.raises(asyncio.CancelledError):
        await turn(key)
    expire(key)
    remote.interrupt = False
    await turn(key)
    doc = services.doc_snapshot(doc_id)
    assert doc["status"] == "ready"
    assert remote.uploads == remote.starts == [doc["version_id"]]


async def test_delete_before_upload_intent_never_requests_remote_reconciliation(client, monkeypatch):
    remote = Remote()
    monkeypatch.setattr(services, "ragflow", lambda: remote)
    key, (doc_id,) = batch(client, 1)
    deleted = []
    read = services.read_source_file

    def delete_while_reading(*args, **kwargs):
        content = read(*args, **kwargs)
        deleted.append(client.delete(f"/api/documents/{doc_id}").json()["job"]["id"])
        return content

    monkeypatch.setattr(services, "read_source_file", delete_while_reading)
    await turn(key)
    doc = services.doc_snapshot(doc_id)
    assert doc["status"] == "deleting" and not doc["upload_attempted"]
    await turn(deleted[0])
    assert services.doc_snapshot(doc_id)["status"] == "deleted"
    assert remote.uploads == []


async def test_deletion_retains_id_returned_by_inflight_upload(client, monkeypatch):
    remote = Remote()
    key, (doc_id,) = batch(client, 1)
    deleted, calls = [], []
    upload = remote.upload_document

    async def withdraw_during_upload(*args):
        result = await upload(*args)
        deleted.append(client.delete(f"/api/documents/{doc_id}").json()["job"]["id"])
        return result

    async def delete(remote_id):
        calls.append(remote_id)

    monkeypatch.setattr(remote, "upload_document", withdraw_during_upload)
    monkeypatch.setattr(remote, "delete_document", delete)
    monkeypatch.setattr(services, "ragflow", lambda: remote)
    await turn(key)
    await turn(deleted[0])
    assert services.doc_snapshot(doc_id)["status"] == "deleted"
    assert len(calls) == 1 and calls == remote.uploads and not remote.starts


async def test_retry_chunk_read_keeps_the_completed_parse(client, monkeypatch):
    remote = Remote()
    monkeypatch.setattr(services, "ragflow", lambda: remote)
    key, (doc_id,) = batch(client, 1)

    async def unavailable(remote_id):
        raise ProviderError("读取分块暂时失败", status_code=503)

    with monkeypatch.context() as patch:
        patch.setattr(remote, "list_chunks", unavailable)
        await turn(key)
    assert services.doc_snapshot(doc_id)["status"] == "failed"
    retry = client.post(f"/api/documents/{doc_id}/retry").json()["job"]
    await turn(retry["id"])
    doc = services.doc_snapshot(doc_id)
    assert doc["status"] == "ready"
    assert remote.uploads == remote.starts == [doc["version_id"]]
