"""Transactional, namespace-scoped receipts for client-initiated writes."""
from hashlib import sha256
import json
from typing import Annotated

from fastapi import Header, HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .config import get_settings
from .db import SessionLocal, now, reserve_sqlite_writer
from .models import Job, Message, Operation, uid

RequestKey = Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96,
                                           pattern=r"^[a-zA-Z0-9_.:-]+$")]
API_STARTED = now()


def find(db: Session, action: str, request_id: str) -> Operation | None:
    return db.scalar(select(Operation).where(
        Operation.namespace == get_settings().namespace, Operation.action == action,
        Operation.request_id == request_id,
    ))


def reserve(db: Session, action: str, key: str | None, inputs: dict) -> tuple[Operation | None, bool]:
    """Claim and execute inside ONE transaction. A failed request rolls back both."""
    if key is None:
        return None, False
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
        reserve_sqlite_writer(db)
    digest = sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    proposed = uid()
    stmt = insert(Operation).values(
        id=proposed, namespace=get_settings().namespace, action=action,
        request_id=key, input_hash=digest, status="running",
    ).on_conflict_do_nothing(index_elements=["namespace", "action", "request_id"])
    db.execute(stmt)
    receipt = find(db, action, key)
    if receipt.input_hash != digest:
        raise HTTPException(409, "该请求号已用于其他内容，请核对原操作。")
    return receipt, receipt.id != proposed


def accept_job(db: Session, receipt: Operation | None, job: Job, **result):
    if receipt is not None:
        receipt.job_id, receipt.status = job.id, "accepted"
        receipt.result = result
        if job.kind == "collection":
            receipt.conversation_id = job.payload.get("conversation_id")
    db.commit()


def finish_answer(db: Session, receipt_id: str, message: Message) -> None:
    """Link the answer before publishing it, even if the connection later drops."""
    db.flush()
    changed = db.execute(update(Operation).where(
        Operation.id == receipt_id, Operation.status == "running",
        Operation.action == "chat", Operation.conversation_id == message.conversation_id,
        Operation.namespace == get_settings().namespace,
    ).values(answer_id=message.id, status="error" if message.answer_status == "error" else "completed"))
    if changed.rowcount != 1:
        raise RuntimeError("回答请求已结束")


def interrupt_chat(receipt_id: str | None = None, *, startup=False):
    """A single API serves one space. Never retry a possibly billed generation on restart."""
    if not receipt_id and not startup:
        return
    with SessionLocal.begin() as db:
        predicate = Operation.created_at < API_STARTED if startup else Operation.id == receipt_id
        db.execute(update(Operation).where(
            Operation.namespace == get_settings().namespace, Operation.action == "chat",
            Operation.status == "running", predicate,
        ).values(status="interrupted"))
