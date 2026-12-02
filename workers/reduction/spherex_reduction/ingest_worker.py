"""Claim PostgreSQL ingest jobs and publish results under the active lease."""

import argparse
import asyncio
import os
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError

from astropy.io import fits

from .archive import IncompleteDownload, archive_product_identity, download_product
from .ingest import persist_archive_product

_CLAIM = """
UPDATE comparison_job j
SET status = 'running', reason_code = NULL, error_message = NULL,
    lease_token = gen_random_uuid(), lease_expires_at = now() + interval '10 minutes',
    attempt_count = attempt_count + 1
WHERE j.job_id = (
    SELECT job_id FROM comparison_job
    WHERE job_type = 'ingest' AND (
        status IN ('queued', 'retrying')
        OR (status = 'running' AND lease_expires_at <= now())
    )
    ORDER BY job_id LIMIT 1 FOR UPDATE SKIP LOCKED
)
RETURNING job_id, lease_token, attempt_count, parameters->>'archive_url' AS url
"""

_ACTIVE = "job_id = $1 AND lease_token = $2 AND status = 'running'"

_FINISH = f"""
UPDATE comparison_job
SET status = $3, reason_code = $4, lease_token = NULL, lease_expires_at = NULL
WHERE {_ACTIVE}
"""


async def run_once(db, directory: Path, *, max_bytes: int) -> bool:
    """Process one job using a dedicated connection and resolve its detector band."""
    job = await db.fetchrow(_CLAIM)
    if job is None:
        return False
    job_id, token, attempt, url = job
    if attempt > 3:
        await db.execute(_FINISH, job_id, token, "failed", "ATTEMPT_LIMIT")
        return True

    try:
        if not isinstance(url, str):
            raise ValueError("Missing archive URL.")
        _, archive_id = archive_product_identity(url)
        destination = directory / str(token) / f"{archive_id}.fits"
        destination.parent.mkdir(parents=True)
        manifest = await asyncio.to_thread(
            download_product, url, destination, max_bytes=max_bytes, attempts=1
        )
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
            await db.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", archive_id)
            observation = await db.fetchrow(
                "SELECT observation_id, sha256 FROM observation WHERE archive_id = $1",
                archive_id,
            )
            if observation is None:
                observation_id = await persist_archive_product(db, manifest, band_id=band_id)
            elif observation["sha256"] != manifest.sha256:
                await db.execute(_FINISH, job_id, token, "rejected", "ARCHIVE_CHECKSUM_MISMATCH")
                return True
            else:
                observation_id = observation["observation_id"]
            await db.execute(
                """
                INSERT INTO comparison_input(job_id, observation_id, plane_selector, input_order)
                VALUES ($1, $2, 'primary', 1)
                """,
                job_id,
                observation_id,
            )
            await db.execute(_FINISH, job_id, token, "succeeded", None)
        return True

    await db.execute(_FINISH, job_id, token, state, reason)
    return True


async def poll(dsn: str, directory: Path, *, max_bytes: int, once: bool) -> None:
    import asyncpg

    db = await asyncpg.connect(dsn)
    try:
        while True:
            processed = await run_once(db, directory, max_bytes=max_bytes)
            if once:
                return
            if not processed:
                await asyncio.sleep(2)
    finally:
        await db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--max-bytes", type=int, default=100_000_000)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    dsn = os.environ.get("SPHEREX_DATABASE_URL")
    if not dsn or args.max_bytes <= 0:
        parser.error("Set SPHEREX_DATABASE_URL and supply a positive size limit.")
    asyncio.run(poll(dsn, args.directory, max_bytes=args.max_bytes, once=args.once))
