"""Run one claimed science job and publish its results (A25).

The comparison and measurement workers share this. The results, the run
manifest and the job's final status commit in one transaction, and only while
the lease is still ours. So a job has all of its results or none, and a worker
that lost its lease publishes nothing.

Refusals and faults end differently:

- ``rejected``: the inputs cannot give the result asked for (``JobRejected``).
  Running again would not help.
- ``retrying``, then ``failed``: a file could not be read or written.
- ``failed``: a stored file no longer matches its checksum, or three attempts
  were used up.
"""

import argparse
import asyncio
import logging
import os
from collections.abc import Awaitable, Callable
from functools import partial
from hashlib import sha256
from pathlib import Path
from shutil import rmtree
from typing import Any

from .comparison import InputChanged, JobInput, JobRejected
from .job_queue import (
    DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
    DEFAULT_LEASE_SECONDS,
    MAX_ATTEMPTS,
    claim,
    finish,
    lock_active,
    poll_jobs,
    run_with_heartbeat,
)
from .persistence import insert_artifact
from .run_manifest import manifest_bytes

#: Blocking work: given the job's own directory, returns its results and manifest.
Work = Callable[[Path], tuple[Any, dict[str, Any]]]
#: Writes the results on the open transaction.
Publish = Callable[[Any], Awaitable[None]]
#: Reads what a claimed job needs, or raises ``JobRejected``.
Prepare = Callable[[Any, Any], Awaitable[tuple[Work, Publish]]]

_INPUTS = """
SELECT o.observation_id, o.archive_id, o.fits_uri, o.sha256
FROM comparison_input i JOIN observation o USING (observation_id)
WHERE i.job_id = $1 ORDER BY i.input_order
"""


def verified_inputs(rows) -> list[JobInput]:
    """The files of stored observations, or a rejection when one cannot be verified."""
    unverifiable = [row["archive_id"] for row in rows if row["sha256"] is None]
    if unverifiable:
        raise JobRejected("INPUT_NOT_AVAILABLE", f"No stored SHA-256: {', '.join(unverifiable)}")
    return [JobInput(row["archive_id"], Path(row["fits_uri"]), row["sha256"]) for row in rows]


async def job_inputs(db, job_id: int, *, at_least: int) -> tuple[list[JobInput], dict[str, int]]:
    """A job's files in input order, and the observation ID of each archive ID."""
    rows = await db.fetch(_INPUTS, job_id)
    if len(rows) < at_least:
        raise JobRejected("INPUT_NOT_AVAILABLE", f"The job has {len(rows)} stored input(s).")
    return verified_inputs(rows), {row["archive_id"]: row["observation_id"] for row in rows}


def job_identity(job, request: dict) -> dict[str, Any]:
    """What every run manifest says about the job it belongs to."""
    return {
        "job_id": job["public_id"],
        "execution_signature": job["execution_signature"],
        "request": request,
    }


def _execute(work: Work, directory: Path) -> tuple[Any, Path, str]:
    """Do the work and write its manifest; return the results and the manifest's hash."""
    results, manifest = work(directory)
    content = manifest_bytes(manifest)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "run_manifest.json"
    path.write_bytes(content)
    return results, path, sha256(content).hexdigest()


async def run_job(
    db,
    job_type: str,
    directory: Path,
    prepare: Prepare,
    *,
    lease_seconds: float = DEFAULT_LEASE_SECONDS,
    heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
) -> bool:
    """Process one job of a type on a dedicated connection. False when none waits."""
    if lease_seconds <= 0 or heartbeat_interval <= 0:
        raise ValueError("lease_seconds and heartbeat_interval must be positive.")
    job = await claim(db, job_type, lease_seconds=lease_seconds)
    if job is None:
        return False
    job_id, token, attempt = job["job_id"], job["lease_token"], job["attempt_count"]
    if attempt > MAX_ATTEMPTS:
        await finish(db, job_id, token, "failed", "ATTEMPT_LIMIT")
        return True
    own = directory / str(token)
    published = False
    try:
        try:
            work, publish = await prepare(db, job)
            results, manifest, manifest_sha256 = await run_with_heartbeat(
                db,
                job_id,
                token,
                partial(_execute, work, own),
                lease_seconds=lease_seconds,
                heartbeat_interval=heartbeat_interval,
            )
        except JobRejected as refusal:
            await finish(db, job_id, token, "rejected", refusal.code, str(refusal))
            return True
        except InputChanged as error:
            await finish(db, job_id, token, "failed", "INPUT_CHANGED", str(error))
            return True
        except OSError:
            state = "retrying" if attempt < MAX_ATTEMPTS else "failed"
            await finish(db, job_id, token, state, "LOCAL_STORAGE_ERROR")
            return True
        async with db.transaction():
            if not await lock_active(db, job_id, token):
                return True
            await publish(results)
            await insert_artifact(db, job_id, "run_manifest", str(manifest), sha256=manifest_sha256)
            await finish(db, job_id, token, "succeeded")
            published = True  # the stored artifacts point at these files
        return True
    finally:
        if not published:
            rmtree(own, ignore_errors=True)


def worker_command(run_once, description: str, application_name: str) -> None:
    """The command line of a science worker: a run directory, and ``--once``."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("directory", type=Path, help="where manifests and result files are stored")
    parser.add_argument("--once", action="store_true", help="process at most one job")
    args = parser.parse_args()
    dsn = os.environ.get("SPHEREX_DATABASE_URL")
    if not dsn:
        parser.error("Set SPHEREX_DATABASE_URL.")
    # Artifacts store this path, so it must not depend on the working directory.
    work = partial(run_once, directory=args.directory.resolve())
    asyncio.run(poll_jobs(dsn, work, application_name=application_name, once=args.once))
