"""Short, lease-fenced checkpoints for collected URLs and remote documents."""
from collections import Counter
from contextvars import ContextVar
from datetime import timedelta
from hashlib import sha256

from sqlalchemy import select

from .config import get_settings
from .content import canonical_url
from .db import SessionLocal, now
from .jobs import PENDING, active_lease, eligible_count, guard_lease, running_step, steps_for
from .models import Material
from .providers.errors import ProviderError, UnsafeURLError
from .steps import JobStep


# Document state and its terminal step must commit together, even if the process
# exits before summarizing the rest of the batch.
active_document: ContextVar[JobStep | None] = ContextVar("active_document", default=None)


def mark_document(step, status, error=None):
    success = "deleted" if step.kind == "delete" else "ready"
    if status == success:
        step.status = "succeeded"
    elif status in {"failed", "uncertain", "delete_failed"}:
        step.status = "uncertain" if status == "uncertain" else "failed"
        step.failures += 1
    elif status == "review":
        step.status = "review"
    else:
        step.status = "skipped"
    step.result, step.error = {"outcome": status}, error


def finish_document(item, outcome, *, waiting=False):
    """Handle non-writing paths, including already processed legacy documents."""
    with SessionLocal.begin() as db:
        job = guard_lease(db, item.job_id)
        step = db.get(JobStep, (item.job_id, item.key))
        if step.status != "running":  # committed with the terminal document
            return
        step = running_step(db, item, job=job)
        if waiting:
            step.status, step.polls = "waiting", step.polls + 1
            step.run_after = now() + timedelta(seconds=max(1, get_settings().indexing_poll_seconds))
        else:
            mark_document(step, outcome)


def _url_key(url):
    return "fetch:" + sha256(canonical_url(url).encode()).hexdigest()


def save_search(item, rows):
    """Commit the search outcome together with all newly discovered work."""
    with SessionLocal.begin() as db:
        query = running_step(db, item)
        steps = steps_for(db, item.job_id)
        known = {step.key for step in steps if step.kind == "fetch"}
        # Old in-flight tasks may already have materials but no work-item rows.
        known.update(_url_key(url) for url in db.scalars(
            select(Material.url).where(Material.job_id == item.job_id)))
        duplicates = invalid = accepted = 0
        limit = get_settings().max_candidates
        for row in rows:
            if len(known) >= limit:
                break
            try:
                key = _url_key(row["url"])
            except (ValueError, KeyError, UnicodeError):
                invalid += 1
                continue
            if key in known:
                duplicates += 1
                continue
            known.add(key)
            accepted += 1
            # Search snippets cannot stand in for the actual fetched body.
            payload = {k: row.get(k) for k in ("url", "title", "published_at")}
            db.add(JobStep(job_id=item.job_id, key=key, kind="fetch", position=len(steps) + accepted,
                           payload={**payload, "query": query.key}))
        if len(known) >= limit:
            for step in steps:
                if step.kind == "search" and step.key != item.key and step.status in PENDING:
                    step.status = "skipped"
        query.status, query.error = "succeeded", None
        query.result = {"links": accepted, "duplicates": duplicates, "invalid": invalid}


def failed_read(item, exc, message):
    """Only repeat a transient read once. Remote mutations never enter this path."""
    transient = isinstance(exc, (TimeoutError, OSError)) or (
        isinstance(exc, ProviderError) and not isinstance(exc, UnsafeURLError)
        and (exc.status_code in {None, 408, 429} or exc.status_code >= 500))
    with SessionLocal.begin() as db:
        step = running_step(db, item)
        step.failures += 1
        step.error = message
        step.status = "failed"
        if transient and step.failures == 1:
            step.status = "retry"
            step.run_after = now() + timedelta(seconds=2)


def _collection_result(db, job, steps):
    target = job.payload["count"]
    found = eligible_count(db, job.id)
    if found >= target:
        for step in steps:
            if step.status in PENDING:
                step.status = "skipped"
    fetches = [s for s in steps if s.kind == "fetch"]
    outcomes = Counter(s.result.get("outcome", s.status) for s in fetches)
    summary = (f"完成 {found}/{target} 份合格资料，发现 {len(fetches)} 条候选，"
               f"读取失败 {outcomes['failed']} 条，待核验 {outcomes['pending']} 份，"
               f"明确不符 {outcomes['rejected']} 份。")
    if found >= target:
        return "succeeded", summary
    if any(s.status in PENDING for s in steps):
        return "queued", summary
    if not found and len(fetches) == outcomes["failed"]:
        return "failed", summary + "没有获得可用正文，请检查服务或调整条件。"
    return "partial", summary + "未用待核验或不符合条件的资料凑数。"


def _documents_result(job, steps):
    counts = Counter(s.status for s in steps)
    done = counts["succeeded"]
    if job.kind == "delete":
        return ("failed", "删除同步失败，可重试") if counts["failed"] else ("succeeded", "资料已从知识库移除")
    attention = counts["review"] + counts["failed"] + counts["uncertain"]
    status = "succeeded" if done == len(steps) else ("partial" if done or counts["review"] else "failed")
    return status, f"{done}/{len(steps)} 份资料可用于问答，{attention} 份需要处理。"


def finish_batch(job_id: str) -> bool:
    """Return True only for unleased, in-process dispatch of immediately due work."""
    with SessionLocal.begin() as db:
        job = guard_lease(db, job_id)
        if job.status not in {"queued", "running"}:
            return False
        steps = steps_for(db, job_id)
        status, summary = (_collection_result(db, job, steps) if job.kind == "collection"
                           else _documents_result(job, steps))
        pending = [s for s in steps if s.status in PENDING]
        job.message = summary
        if pending:
            instant = now()
            # Give other due jobs of the same priority a turn.
            job.run_after = max(instant, min(s.run_after for s in pending))
            completed = len(steps) - len(pending)
            job.progress = max(job.progress, min(99, int(100 * completed / len(steps))))
            if job.run_after <= instant:
                job.stage = "等待下一批"
                if active_lease.get() is None:
                    return True
            else:
                job.stage = "等待解析" if job.kind == "import" else "等待重试"
                job.message += job.stage + "。"
            job.status = "queued"
        else:
            errors = [s.error for s in steps if s.error and s.status in {"failed", "uncertain"}]
            job.error = "；".join(errors[:3]) or None
            job.status, job.progress = status, 100
            job.stage = "完成" if status == "succeeded" else "处理结束"
        job.lease_owner = job.lease_until = None
        return False
