import asyncio
import logging
import time
from uuid import uuid4

from .config import get_settings
from .db import init_db
from .jobs import LostLease, active_lease, claim_lease, heartbeat
from .maintenance import cleanup_expired_materials, cleanup_orphan_source_files
from .services import run_job


async def main():
    init_db()
    owner = f"worker-{uuid4()}"
    active = None

    async def pulse():
        while True:
            heartbeat(owner, active)
            await asyncio.sleep(5)

    async def work():
        nonlocal active
        next_cleanup = 0
        while True:
            if time.monotonic() >= next_cleanup:
                try:
                    removed = cleanup_expired_materials()
                    removed_files = cleanup_orphan_source_files()
                    if removed:
                        logging.info("Removed %s expired, unreferenced candidate materials", removed)
                    if removed_files:
                        logging.info("Removed %s expired, unreferenced source files", removed_files)
                    next_cleanup = time.monotonic() + 3600
                except Exception:
                    logging.warning("Candidate cleanup failed; will retry in one minute")
                    next_cleanup = time.monotonic() + 60
            active = claim_lease(owner)
            if active:
                token = active_lease.set(active)
                try:
                    await run_job(active.job_id)
                except LostLease:
                    logging.warning("Lost lease for job %s; stopped stale worker execution", active.job_id)
                finally:
                    active_lease.reset(token)
                    active = None
                # A quick series of synchronous steps must not starve the heartbeat.
                await asyncio.sleep(0)
            else:
                await asyncio.sleep(get_settings().worker_poll_seconds)

    # A heartbeat failure cancels processing instead of leaving a zombie worker.
    async with asyncio.TaskGroup() as group:
        group.create_task(pulse())
        group.create_task(work())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
