"""Claim, lease and finish jobs in the PostgreSQL queue (Tasks 31 and A25).

``comparison_job`` is the queue for every job type. A worker claims one job
with a fresh lease token and renews the lease while it works. Every later
write names that token, so a worker whose lease expired and was reclaimed can
no longer change the job.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

# A 10-minute lease gives slow work headroom before reclaim; a 60-second
# heartbeat renews it about ten times over.
DEFAULT_LEASE_SECONDS = 600.0
DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 60.0
# A 2-second poll balances queue responsiveness against idle PostgreSQL load.
DEFAULT_POLL_INTERVAL_SECONDS = 2.0
MAX_ATTEMPTS = 3
# Each worker names its PostgreSQL connection, so the API can see that it is
# alive even when the queue is empty (workers_connected).
WORKER_NAMES = {
    "ingest": "spherex-ingest-worker",
    "comparison": "spherex-comparison-worker",
    "measurement": "spherex-measurement-worker",
}

log = logging.getLogger(__name__)

_CLAIM = """
UPDATE comparison_job j
SET status = 'running', reason_code = NULL, error_message = NULL,
    lease_token = gen_random_uuid(),
    lease_expires_at = clock_timestamp() + make_interval(secs => $2),
    attempt_count = attempt_count + 1
WHERE j.job_id = (
    SELECT job_id FROM comparison_job
    WHERE job_type = $1 AND (
        status IN ('queued', 'retrying')
        OR (status = 'running' AND lease_expires_at <= clock_timestamp())
    )
    ORDER BY job_id LIMIT 1 FOR UPDATE SKIP LOCKED
)
RETURNING job_id, public_id, lease_token, attempt_count, parameters, execution_signature
"""

_ACTIVE = "job_id = $1 AND lease_token = $2 AND status = 'running'"

_RENEW = f"""
UPDATE comparison_job
SET lease_expires_at = clock_timestamp() + make_interval(secs => $3)
WHERE {_ACTIVE} AND lease_expires_at > clock_timestamp()
RETURNING lease_expires_at
"""

_LOCK = f"""
SELECT 1 FROM comparison_job
WHERE {_ACTIVE} AND lease_expires_at > clock_timestamp() FOR UPDATE
"""

_FINISH = f"""
UPDATE comparison_job
SET status = $3, reason_code = $4, error_message = $5,
    lease_token = NULL, lease_expires_at = NULL
WHERE {_ACTIVE}
"""


async def workers_connected(db) -> bool:
    """True when every job type has a worker holding a PostgreSQL connection."""
    connected = await db.fetchval(
        "SELECT count(DISTINCT application_name) FROM pg_stat_activity "
        "WHERE datname = current_database() AND application_name = ANY($1::text[])",
        list(WORKER_NAMES.values()),
    )
    return connected == len(WORKER_NAMES)


async def claim(db, job_type: str, *, lease_seconds: float = DEFAULT_LEASE_SECONDS):
    """Claim the oldest waiting or expired job of one type, or return None."""
    return await db.fetchrow(_CLAIM, job_type, float(lease_seconds))


async def renew_lease(
    db,
    job_id: int,
    lease_token: UUID,
    *,
    lease_seconds: float = DEFAULT_LEASE_SECONDS,
) -> bool:
    """Extend the active lease for the current claim owner; return False if lost."""
    if lease_seconds <= 0:
        raise ValueError("lease_seconds must be positive.")
    renewed = await db.fetchval(_RENEW, job_id, lease_token, float(lease_seconds))
    return renewed is not None


async def lock_active(db, job_id: int, lease_token: UUID) -> bool:
    """Lock the job row for publication. False when the lease is no longer ours."""
    return bool(await db.fetchval(_LOCK, job_id, lease_token))


async def finish(
    db,
    job_id: int,
    lease_token: UUID,
    status: str,
    reason: str | None = None,
    message: str | None = None,
) -> None:
    """End the claim with a status. Does nothing when the lease is no longer ours."""
    await db.execute(_FINISH, job_id, lease_token, status, reason, message)


async def run_with_heartbeat(
    db,
    job_id: int,
    lease_token: UUID,
    work: Callable[[], Any],
    *,
    lease_seconds: float,
    heartbeat_interval: float,
) -> Any:
    """Run blocking ``work`` in a thread, renewing the lease until it returns."""
    task = asyncio.create_task(asyncio.to_thread(work))
    try:
        lease_active = True
        while not task.done():
            done, _ = await asyncio.wait({task}, timeout=heartbeat_interval)
            if not done and lease_active:
                lease_active = await renew_lease(
                    db, job_id, lease_token, lease_seconds=lease_seconds
                )
        return await task
    except BaseException:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        raise


async def poll_jobs(
    dsn: str,
    run_once: Callable[[Any], Awaitable[bool]],
    *,
    application_name: str,
    once: bool,
    poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS,
) -> None:
    """Call ``run_once(db)`` until stopped, waiting whenever no job was found.

    An unexpected error in one job is logged and the loop goes on: that job
    keeps its lease until it expires, is then claimed again, and fails with
    ATTEMPT_LIMIT after three attempts. A lost connection is reopened, trying
    again on every poll while the database is away.
    """
    import asyncpg

    if poll_interval <= 0:
        raise ValueError("poll_interval must be positive.")

    async def connect():
        return await asyncpg.connect(dsn, server_settings={"application_name": application_name})

    db = await connect()
    try:
        while True:
            try:
                if db.is_closed():
                    db = await connect()
                processed = await run_once(db)
            except Exception as error:
                # One line per poll while the database is away, a traceback for other faults.
                lost = db.is_closed()
                log.error(
                    "%s failed; continuing: %r",
                    "database connection" if lost else "job",
                    error,
                    exc_info=not lost,
                )
                processed = False
            if once:
                return
            if not processed:
                await asyncio.sleep(poll_interval)
    finally:
        await db.close()
