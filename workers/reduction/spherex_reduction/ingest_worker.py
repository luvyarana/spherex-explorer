"""Claim PostgreSQL ingest jobs and publish results under the active lease."""

import argparse
import asyncio
import logging
import os
import shutil
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError
from uuid import UUID

from astropy.io import fits

from .archive import IncompleteDownload, archive_product_identity, download_product
from .ingest import persist_archive_product

# Defaults: 10-minute lease gives slow downloads headroom before reclaim;
# 60-second heartbeat provides ~10 renewals per lease; 2-second poll balances
# queue responsiveness against idle PostgreSQL load.
DEFAULT_LEASE_SECONDS = 600.0
DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 60.0
DEFAULT_POLL_INTERVAL_SECONDS = 2.0
# Workers name their PostgreSQL connection so the API can see a live worker
# even when the queue is empty (worker_connected).
WORKER_APPLICATION_NAME = "spherex-ingest-worker"

log = logging.getLogger(__name__)

_CLAIM = """
UPDATE comparison_job j
SET status = 'running', reason_code = NULL, error_message = NULL,
    lease_token = gen_random_uuid(),
    lease_expires_at = clock_timestamp() + make_interval(secs => $1),
    attempt_count = attempt_count + 1
WHERE j.job_id = (
    SELECT job_id FROM comparison_job
    WHERE job_type = 'ingest' AND (
        status IN ('queued', 'retrying')
        OR (status = 'running' AND lease_expires_at <= clock_timestamp())
    )
    ORDER BY job_id LIMIT 1 FOR UPDATE SKIP LOCKED
)
RETURNING job_id, lease_token, attempt_count, parameters->>'archive_url' AS url
"""

_ACTIVE = "job_id = $1 AND lease_token = $2 AND status = 'running'"

_RENEW = f"""
UPDATE comparison_job
SET lease_expires_at = clock_timestamp() + make_interval(secs => $3)
WHERE {_ACTIVE} AND lease_expires_at > clock_timestamp()
RETURNING lease_expires_at
"""

_FINISH = f"""
UPDATE comparison_job
SET status = $3, reason_code = $4, lease_token = NULL, lease_expires_at = NULL
WHERE {_ACTIVE}
"""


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


async def worker_connected(db) -> bool:
    """True when at least one ingest worker holds a PostgreSQL connection."""
    count = await db.fetchval(
        "SELECT count(*) FROM pg_stat_activity WHERE application_name = $1",
        WORKER_APPLICATION_NAME,
    )
    return bool(count)


async def run_once(
    db,
    directory: Path,
    *,
    max_bytes: int,
    lease_seconds: float = DEFAULT_LEASE_SECONDS,
    heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
) -> bool:
    """Process one job using a dedicated connection and resolve its detector band."""
    if lease_seconds <= 0 or heartbeat_interval <= 0:
        raise ValueError("lease_seconds and heartbeat_interval must be positive.")
    job = await db.fetchrow(_CLAIM, float(lease_seconds))
    if job is None:
        return False
    job_id, token, attempt, url = job
    if attempt > 3:
        await db.execute(_FINISH, job_id, token, "failed", "ATTEMPT_LIMIT")
        return True

    published = False
    try:
        try:
            if not isinstance(url, str):
                raise ValueError("Missing archive URL.")
            _, archive_id = archive_product_identity(url)
            destination = directory / str(token) / f"{archive_id}.fits"
            destination.parent.mkdir(parents=True, exist_ok=True)
            download_task = asyncio.create_task(
                asyncio.to_thread(download_product, url, destination, max_bytes=max_bytes)
            )
            try:
                lease_active = True
                while not download_task.done():
                    done, _ = await asyncio.wait({download_task}, timeout=heartbeat_interval)
                    if not done and lease_active:
                        lease_active = await renew_lease(
                            db, job_id, token, lease_seconds=lease_seconds
                        )
                manifest = await download_task
            except BaseException:
                if not download_task.done():
                    download_task.cancel()
                    await asyncio.gather(download_task, return_exceptions=True)
                raise
        except HTTPError as error:
            if error.code == 404:
                state, reason = "rejected", "ARCHIVE_PRODUCT_NOT_FOUND"
            elif error.code in (429, 500, 502, 503, 504):
                state, reason = ("retrying" if attempt < 3 else "failed"), "ARCHIVE_UNAVAILABLE"
            else:
                state, reason = "rejected", "ARCHIVE_REQUEST_REJECTED"
        except (URLError, TimeoutError, ConnectionError, IncompleteRead, IncompleteDownload):
            state, reason = ("retrying" if attempt < 3 else "failed"), "ARCHIVE_UNAVAILABLE"
        except ValueError:
            state, reason = "rejected", "INVALID_ARCHIVE_PRODUCT"
        except OSError:
            state, reason = "failed", "LOCAL_STORAGE_ERROR"
        else:
            try:
                detector = int(fits.getval(manifest.local_path, "DETECTOR", extname="IMAGE"))
            except (KeyError, ValueError, TypeError, OSError):
                await db.execute(_FINISH, job_id, token, "rejected", "NOT_A_FITS_PRODUCT")
                return True
            band_id = await db.fetchval(
                "SELECT band_id FROM spectral_band WHERE band_name = $1", f"D{detector}"
            )
            if band_id is None:
                await db.execute(_FINISH, job_id, token, "failed", "DETECTOR_BAND_NOT_CONFIGURED")
                return True
            try:
                async with db.transaction():
                    active = await db.fetchval(
                        f"SELECT 1 FROM comparison_job WHERE {_ACTIVE} "
                        "AND lease_expires_at > clock_timestamp() FOR UPDATE",
                        job_id,
                        token,
                    )
                    if not active:
                        return True
                    # Serialize publication of the same archive product across jobs.
                    await db.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", archive_id
                    )
                    observation = await db.fetchrow(
                        "SELECT observation_id, sha256 FROM observation WHERE archive_id = $1",
                        archive_id,
                    )
                    if observation is None:
                        observation_id = await persist_archive_product(
                            db, manifest, band_id=band_id
                        )
                        published = True  # the stored observation points at this file
                    elif observation["sha256"] != manifest.sha256:
                        await db.execute(
                            _FINISH, job_id, token, "rejected", "ARCHIVE_CHECKSUM_MISMATCH"
                        )
                        return True
                    else:
                        observation_id = observation["observation_id"]
                    await db.execute(
                        """
                        INSERT INTO comparison_input(
                            job_id, observation_id, plane_selector, input_order
                        )
                        VALUES ($1, $2, 'primary', 1)
                        """,
                        job_id,
                        observation_id,
                    )
                    await db.execute(_FINISH, job_id, token, "succeeded", None)
            except (KeyError, ValueError, TypeError, OSError):
                published = False  # the transaction rolled back
                await db.execute(_FINISH, job_id, token, "rejected", "NOT_A_FITS_PRODUCT")
            return True

        await db.execute(_FINISH, job_id, token, state, reason)
        return True
    finally:
        # A download that did not become the stored observation (failed, fenced,
        # duplicate, refused) is removed, so retries and duplicates do not fill the disk.
        if not published:
            shutil.rmtree(directory / str(token), ignore_errors=True)


async def poll(
    dsn: str,
    directory: Path,
    *,
    max_bytes: int,
    once: bool,
    lease_seconds: float = DEFAULT_LEASE_SECONDS,
    heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
    poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS,
) -> None:
    """Poll PostgreSQL for queued or expired ingest jobs.

    An unexpected error in one job is logged and the loop goes on: that job
    keeps its lease until it expires, is then claimed again, and fails with
    ATTEMPT_LIMIT after three attempts. A lost connection is reopened.
    """
    import asyncpg

    if poll_interval <= 0:
        raise ValueError("poll_interval must be positive.")

    async def connect():
        return await asyncpg.connect(
            dsn, server_settings={"application_name": WORKER_APPLICATION_NAME}
        )

    db = await connect()
    try:
        while True:
            try:
                processed = await run_once(
                    db,
                    directory,
                    max_bytes=max_bytes,
                    lease_seconds=lease_seconds,
                    heartbeat_interval=heartbeat_interval,
                )
            except Exception:
                log.exception("ingest job failed unexpectedly; continuing")
                processed = False
                if db.is_closed():
                    db = await connect()
            if once:
                return
            if not processed:
                await asyncio.sleep(poll_interval)
    finally:
        await db.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--max-bytes", type=int, default=100_000_000)
    parser.add_argument("--lease-seconds", type=float, default=DEFAULT_LEASE_SECONDS)
    parser.add_argument(
        "--heartbeat-interval", type=float, default=DEFAULT_HEARTBEAT_INTERVAL_SECONDS
    )
    parser.add_argument("--poll-interval", type=float, default=DEFAULT_POLL_INTERVAL_SECONDS)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    dsn = os.environ.get("SPHEREX_DATABASE_URL")
    if (
        not dsn
        or args.max_bytes <= 0
        or args.lease_seconds <= 0
        or args.heartbeat_interval <= 0
        or args.poll_interval <= 0
    ):
        parser.error("Set SPHEREX_DATABASE_URL and supply positive limits and intervals.")
    asyncio.run(
        poll(
            dsn,
            args.directory,
            max_bytes=args.max_bytes,
            once=args.once,
            lease_seconds=args.lease_seconds,
            heartbeat_interval=args.heartbeat_interval,
            poll_interval=args.poll_interval,
        )
    )
