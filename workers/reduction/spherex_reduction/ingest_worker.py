"""Claim PostgreSQL ingest jobs and publish results under the active lease."""

import argparse
import asyncio
import json
import logging
import os
import shutil
from functools import partial
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError

from astropy.io import fits

from .archive import IncompleteDownload, archive_product_identity, download_product
from .ingest import persist_archive_product
from .job_queue import (
    DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
    DEFAULT_LEASE_SECONDS,
    MAX_ATTEMPTS,
    claim,
    finish,
    lock_active,
    run_with_heartbeat,
)

# A 2-second poll balances queue responsiveness against idle PostgreSQL load.
DEFAULT_POLL_INTERVAL_SECONDS = 2.0
# Workers name their PostgreSQL connection so the API can see a live worker
# even when the queue is empty (worker_connected).
WORKER_APPLICATION_NAME = "spherex-ingest-worker"

log = logging.getLogger(__name__)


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
    job = await claim(db, "ingest", lease_seconds=lease_seconds)
    if job is None:
        return False
    job_id, token, attempt = job["job_id"], job["lease_token"], job["attempt_count"]
    url = json.loads(job["parameters"]).get("archive_url")
    if attempt > MAX_ATTEMPTS:
        await finish(db, job_id, token, "failed", "ATTEMPT_LIMIT")
        return True

    transient = "retrying" if attempt < MAX_ATTEMPTS else "failed"
    published = False
    try:
        try:
            if not isinstance(url, str):
                raise ValueError("Missing archive URL.")
            _, archive_id = archive_product_identity(url)
            destination = directory / str(token) / f"{archive_id}.fits"
            destination.parent.mkdir(parents=True, exist_ok=True)
            manifest = await run_with_heartbeat(
                db,
                job_id,
                token,
                partial(download_product, url, destination, max_bytes=max_bytes),
                lease_seconds=lease_seconds,
                heartbeat_interval=heartbeat_interval,
            )
        except HTTPError as error:
            if error.code == 404:
                state, reason = "rejected", "ARCHIVE_PRODUCT_NOT_FOUND"
            elif error.code in (429, 500, 502, 503, 504):
                state, reason = transient, "ARCHIVE_UNAVAILABLE"
            else:
                state, reason = "rejected", "ARCHIVE_REQUEST_REJECTED"
        except (URLError, TimeoutError, ConnectionError, IncompleteRead, IncompleteDownload):
            state, reason = transient, "ARCHIVE_UNAVAILABLE"
        except ValueError:
            state, reason = "rejected", "INVALID_ARCHIVE_PRODUCT"
        except OSError:
            state, reason = "failed", "LOCAL_STORAGE_ERROR"
        else:
            try:
                detector = int(fits.getval(manifest.local_path, "DETECTOR", extname="IMAGE"))
            except (KeyError, ValueError, TypeError, OSError):
                await finish(db, job_id, token, "rejected", "NOT_A_FITS_PRODUCT")
                return True
            band_id = await db.fetchval(
                "SELECT band_id FROM spectral_band WHERE band_name = $1", f"D{detector}"
            )
            if band_id is None:
                await finish(db, job_id, token, "failed", "DETECTOR_BAND_NOT_CONFIGURED")
                return True
            try:
                async with db.transaction():
                    if not await lock_active(db, job_id, token):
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
                        await finish(db, job_id, token, "rejected", "ARCHIVE_CHECKSUM_MISMATCH")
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
                    await finish(db, job_id, token, "succeeded")
            except (KeyError, ValueError, TypeError, OSError):
                published = False  # the transaction rolled back
                await finish(db, job_id, token, "rejected", "NOT_A_FITS_PRODUCT")
            return True

        await finish(db, job_id, token, state, reason)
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
