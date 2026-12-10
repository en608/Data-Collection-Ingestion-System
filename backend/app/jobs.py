from datetime import timedelta
from contextvars import ContextVar

from sqlalchemy import and_, or_, select, update

from .config import get_settings
from .db import SessionLocal, now
from .models import Job, WorkerHeartbeat

active_lease: ContextVar[tuple[str, str] | None] = ContextVar("active_lease", default=None)


class LostLease(RuntimeError):
    pass


def guard_lease(db):
    lease = active_lease.get()
    if lease:
        job = db.get(Job, lease[0], populate_existing=True)
        if not job or job.lease_owner != lease[1] or job.status != "running":
            raise LostLease("任务租约已转移，旧 worker 停止写入")


def job_filter(job_id):
    lease = active_lease.get()
    filters = [Job.id == job_id]
    if lease:
        filters += [Job.lease_owner == lease[1], Job.status == "running"]
    return filters


def enqueue(session, kind: str, payload: dict) -> Job:
    job = Job(namespace=get_settings().namespace, kind=kind, payload=payload)
    session.add(job)
    session.flush()
    return job


def claim_job(owner: str) -> str | None:
    settings = get_settings()
    instant = now()
    available = or_(Job.status == "queued", and_(Job.status == "running", Job.lease_until < instant))
    with SessionLocal() as db:
        candidate = db.scalar(select(Job.id).where(
            Job.namespace == settings.namespace, Job.run_after <= instant, available,
        ).order_by(Job.run_after, Job.created_at).limit(1).with_for_update(skip_locked=True))
        if not candidate:
            return None
        changed = db.execute(update(Job).where(Job.id == candidate, available).values(
            status="running", lease_owner=owner,
            lease_until=instant + timedelta(seconds=settings.worker_lease_seconds),
            updated_at=instant, attempts=Job.attempts + 1,
        ))
        db.commit()
        return candidate if changed.rowcount else None


def heartbeat(owner: str, job_id: str | None = None):
    settings = get_settings()
    with SessionLocal() as db:
        entry = db.get(WorkerHeartbeat, owner)
        if entry:
            entry.last_seen = now()
        else:
            db.add(WorkerHeartbeat(id=owner, namespace=settings.namespace, last_seen=now()))
        if job_id:
            db.execute(update(Job).where(Job.id == job_id, Job.lease_owner == owner, Job.status == "running").values(
                lease_until=now() + timedelta(seconds=settings.worker_lease_seconds), updated_at=now(),
            ))
        db.commit()


def progress(job_id: str, value: int, stage: str, message: str = ""):
    with SessionLocal() as db:
        guard_lease(db)
        db.execute(update(Job).where(*job_filter(job_id)).values(
            progress=min(99, value), stage=stage, message=message, updated_at=now(),
        ))
        db.commit()


def finish(job_id: str, status="succeeded", message="", error=None):
    with SessionLocal() as db:
        guard_lease(db)
        db.execute(update(Job).where(*job_filter(job_id)).values(
            status=status, progress=100, stage="完成" if status == "succeeded" else "处理结束",
            message=message, error=error, lease_owner=None, lease_until=None, updated_at=now(),
        ))
        db.commit()


def defer(job_id: str, delay: int, message: str):
    with SessionLocal() as db:
        guard_lease(db)
        db.execute(update(Job).where(*job_filter(job_id)).values(
            status="queued", message=message, run_after=now() + timedelta(seconds=delay),
            lease_owner=None, lease_until=None, updated_at=now(),
        ))
        db.commit()
