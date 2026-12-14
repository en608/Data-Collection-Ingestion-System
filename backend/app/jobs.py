"""Database queue. Parent leases fence all writes to their work items."""
from collections import Counter
from contextvars import ContextVar
from datetime import timedelta
from typing import NamedTuple

from sqlalchemy import and_, case, func, or_, select, update

from .config import get_settings
from .db import SessionLocal, now, reserve_sqlite_writer
from .models import Document, Job, Material, WorkerHeartbeat
from .steps import JobStep


class Lease(NamedTuple):
    job_id: str
    owner: str
    generation: int


active_lease: ContextVar[Lease | None] = ContextVar("active_lease", default=None)
PENDING = frozenset({"queued", "running", "waiting", "retry"})


class LostLease(RuntimeError):
    pass


def guard_lease(db, job_id=None) -> Job | None:
    """Keep the lease row locked until the caller commits the associated change."""
    lease = active_lease.get()
    if lease is None and job_id is None:
        return None
    if lease is not None:
        if len(lease) != 3 or (job_id is not None and lease[0] != job_id):
            raise LostLease("缺少有效的任务租约代次")
        job_id = lease[0]
    reserve_sqlite_writer(db)
    job = db.get(Job, job_id, populate_existing=True, with_for_update=True)
    if not job or job.namespace != get_settings().namespace:
        raise LostLease("当前空间无此任务")
    if lease is None:
        # In-process callers without a lease cannot take over a worker's job.
        if job.lease_owner:
            raise LostLease("任务已有执行者")
    elif (job.lease_owner != lease[1] or job.attempts != lease[2] or job.status != "running"
          or not job.lease_until or job.lease_until <= now()):
        raise LostLease("任务租约已转移或过期，旧 worker 停止写入")
    return job


def enqueue(session, kind: str, payload: dict) -> Job:
    job = Job(namespace=get_settings().namespace, kind=kind, payload=payload)
    session.add(job)
    session.flush()
    return job


def document_steps(job):
    return [JobStep(job_id=job.id, key=f"{job.kind}:{doc_id}", kind=job.kind, position=index,
                    payload={"document_id": doc_id, "version_id": job.payload.get("version_ids", {}).get(doc_id)})
            for index, doc_id in enumerate(dict.fromkeys(job.payload["document_ids"]))]


def enqueue_documents(session, kind: str, documents: list[Document], *, retry=False) -> Job:
    job = enqueue(session, kind, {
        "document_ids": [doc.id for doc in documents],
        "version_ids": {doc.id: doc.version_id for doc in documents},
    })
    if not (kind == "delete" and all(doc.status == "deleted" for doc in documents)):
        steps = document_steps(job)
        if retry:
            for step in steps:
                step.status = "retry"
        session.add_all(steps)
    return job


def targets_version(payload: dict, document_id: str, version_id: str | None) -> bool:
    if "version_ids" not in payload:
        # Pre-migration tasks used the document ID as the remote upload marker.
        return version_id is None or version_id == document_id
    return document_id in payload["version_ids"] and payload["version_ids"][document_id] == version_id


def claim_lease(owner: str) -> Lease | None:
    settings = get_settings()
    with SessionLocal.begin() as db:
        reserve_sqlite_writer(db)
        instant = now()
        due = (Job.namespace == settings.namespace, Job.run_after <= instant,
               or_(Job.status == "queued", and_(Job.status == "running",
                                                or_(Job.lease_until.is_(None), Job.lease_until <= instant))))
        priority = case((Job.kind == "delete", 0), (Job.kind == "import", 1), else_=2)
        job_id = db.scalar(select(Job.id).where(*due).order_by(
            priority, Job.run_after, Job.created_at, Job.id).limit(1).with_for_update(skip_locked=True))
        if job_id is None:
            return None
        generation = db.scalar(update(Job).where(Job.id == job_id, *due).values(
            status="running", lease_owner=owner, attempts=Job.attempts + 1,
            lease_until=instant + timedelta(seconds=settings.worker_lease_seconds),
            updated_at=instant,
        ).returning(Job.attempts))
        return Lease(job_id, owner, generation) if generation is not None else None


def claim_job(owner: str) -> str | None:
    """ID-only compatibility for queue inspection. Workers retain the full lease."""
    lease = claim_lease(owner)
    return lease.job_id if lease else None


def heartbeat(owner: str, lease: Lease | None = None):
    settings = get_settings()
    with SessionLocal.begin() as db:
        instant = now()
        entry = db.get(WorkerHeartbeat, owner)
        if entry:
            entry.last_seen = instant
        else:
            db.add(WorkerHeartbeat(id=owner, namespace=settings.namespace, last_seen=instant))
        if lease and lease.owner == owner:
            db.execute(update(Job).where(
                Job.namespace == settings.namespace, Job.id == lease.job_id, Job.lease_owner == owner,
                Job.attempts == lease.generation, Job.status == "running", Job.lease_until > instant,
            ).values(lease_until=instant + timedelta(seconds=settings.worker_lease_seconds)))


def progress(job_id: str, value: int, stage: str, message: str = ""):
    with SessionLocal.begin() as db:
        job = guard_lease(db, job_id)
        job.progress, job.stage, job.message = max(job.progress, min(99, value)), stage, message


def finish(job_id: str, status="succeeded", message="", error=None):
    with SessionLocal.begin() as db:
        job = guard_lease(db, job_id)
        job.status, job.progress = status, 100
        job.stage = "完成" if status == "succeeded" else "处理结束"
        job.message, job.error = message, error
        job.lease_owner = job.lease_until = None


def steps_for(db, job_id):
    return list(db.scalars(select(JobStep).where(JobStep.job_id == job_id).order_by(JobStep.position)))


def start_batch(job_id: str, plan, limit: int) -> list[JobStep]:
    """Take one due batch. A running step left by another lease is resumable."""
    with SessionLocal.begin() as db:
        job = guard_lease(db, job_id)
        if job.status not in {"queued", "running"}:
            return []
        steps = steps_for(db, job.id)
        if not steps:
            steps = plan(job)
            db.add_all(steps)
            db.flush()
        instant = now()
        due = [s for s in steps if s.status in PENDING and s.run_after <= instant]
        if job.kind == "collection":
            remaining = job.payload["count"] - eligible_count(db, job_id)
            if remaining <= 0:
                return []
            searches = [s for s in due if s.kind == "search"]
            due = searches[:1] or due[:remaining]
        batch = due[:limit]
        if batch:
            job.stage = {"search": "搜索候选链接", "fetch": "抓取并核验正文",
                         "import": "上传、解析与核验", "delete": "同步删除"}[batch[0].kind]
        for step in batch:
            if step.status == "retry":
                step.retries += 1
            step.status, step.generation = "running", job.attempts
        return batch


def running_step(db, item: JobStep, *, job=None) -> JobStep:
    job = job or guard_lease(db, item.job_id)
    step = db.get(JobStep, (item.job_id, item.key), with_for_update=True)
    if (not step or step.status != "running" or step.generation != item.generation
            or job.id != item.job_id or job.attempts != item.generation):
        raise LostLease("任务步骤已由其他执行者更新")
    return step


def eligible_count(db, job_id):
    return db.scalar(select(func.count()).select_from(Material).where(
        Material.job_id == job_id, Material.quality_status == "eligible"))


def _retryable(db, job, steps):
    return (job.kind == "collection" and job.status in {"failed", "partial"}
            and any(s.status == "failed" for s in steps)
            and eligible_count(db, job.id) < job.payload["count"])


def retry_collection(db, job_id):
    """Reopen failed reads only. The caller owns the transaction."""
    reserve_sqlite_writer(db)
    namespace = get_settings().namespace
    job = db.scalar(select(Job).where(Job.id == job_id, Job.namespace == namespace,
                                      Job.kind == "collection").with_for_update().execution_options(populate_existing=True))
    if not job:
        raise ValueError("当前空间无此采集任务")
    steps = steps_for(db, job_id)
    if not _retryable(db, job, steps):
        raise ValueError("当前采集任务没有可重试的失败项")
    active = db.scalar(select(func.count()).select_from(Job).where(
        Job.namespace == namespace, Job.kind == "collection", Job.status.in_(("running", "queued"))))
    if active >= 3:
        raise ValueError("已有 3 个收集任务等待处理，请稍后再试")
    instant = now()
    for step in steps:
        if step.status == "failed":
            step.status, step.run_after = "retry", instant
    job.status, job.run_after, job.progress = "queued", instant, 0
    job.stage, job.message, job.error = "等待重试", "仅重试失败的搜索或抓取。", None
    return job


def step_summary(db, job_id):
    job = db.get(Job, job_id)
    if not job or job.namespace != get_settings().namespace:
        raise ValueError("当前空间无此任务")
    steps = steps_for(db, job_id)
    queries = []
    for query in (s for s in steps if s.kind == "search"):
        outcomes = Counter(s.result.get("outcome", s.status) for s in steps
                           if s.kind == "fetch" and s.payload.get("query") == query.key)
        queries.append({"index": query.position + 1, "status": query.status, **query.result,
                        "eligible": outcomes["eligible"], "pending": outcomes["pending"],
                        "rejected": outcomes["rejected"], "fetch_failed": outcomes["failed"],
                        "duplicate_content": outcomes["duplicate"]})
    return dict(total=len(steps), completed=sum(s.status not in PENDING for s in steps),
                failed=sum(s.status in {"failed", "uncertain"} for s in steps),
                waiting=sum(s.status in {"waiting", "retry"} for s in steps),
                retries=sum(s.retries for s in steps), polls=sum(s.polls for s in steps),
                retryable=_retryable(db, job, steps), queries=queries)


def step_summaries(db, jobs: list[Job]) -> dict[str, dict]:
    """Aggregate a page without loading URL payloads, step errors or material bodies."""
    namespace = get_settings().namespace
    page = {job.id: job for job in jobs if job.namespace == namespace}
    if not page:
        return {}
    result = {key: dict(total=0, completed=0, failed=0, retryable=False, waiting=0, retries=0, polls=0)
              for key in page}
    rows = db.execute(select(
        JobStep.job_id, func.count(),
        func.sum(case((JobStep.status.in_(PENDING), 0), else_=1)),
        func.sum(case((JobStep.status.in_(("failed", "uncertain")), 1), else_=0)),
        func.sum(case((JobStep.status.in_(("waiting", "retry")), 1), else_=0)),
        func.sum(JobStep.retries), func.sum(JobStep.polls),
    ).where(JobStep.job_id.in_(list(page))).group_by(JobStep.job_id))
    maybe = []
    for key, total, completed, failed, waiting, retries, polls in rows:
        result[key].update(total=total, completed=completed, failed=failed, waiting=waiting,
                           retries=int(retries), polls=int(polls))
        job = page[key]
        if failed and job.kind == "collection" and job.status in {"failed", "partial"}:
            maybe.append(key)
    if maybe:
        counts = dict(db.execute(select(Material.job_id, func.count()).where(
            Material.job_id.in_(maybe), Material.quality_status == "eligible"
        ).group_by(Material.job_id)).all())
        for key in maybe:
            result[key]["retryable"] = counts.get(key, 0) < page[key].payload["count"]
    return result
