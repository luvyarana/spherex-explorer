"""Claim comparison jobs, run them and publish the results (A25).

Every job runs direct tracking. Difference imaging runs as well for each
target that passes every gate (``difference_mode``, decision D2); a closed gate
does not fail the job, and the manifest records which one it was.

Detections, tracks, difference images with their residuals, the run manifest
and the job's final status commit in one transaction, and only while the lease
is still ours. So a job has all of its results or none, and a worker that lost
its lease publishes nothing.

Refusals and faults end differently:

- ``rejected``: the inputs cannot be compared (an A1 reason, too many sources,
  too long a span, an unreadable file). Running again would not help.
- ``retrying``, then ``failed``: a file could not be read or written.
- ``failed``: a stored file no longer matches its checksum, or three attempts
  were used up.
"""

import argparse
import asyncio
import json
import logging
import os
from functools import partial
from hashlib import sha256
from math import hypot
from pathlib import Path
from shutil import rmtree
from uuid import UUID

from .comparison import (
    ComparisonRejected,
    ComparisonResult,
    Cutout,
    InputChanged,
    JobInput,
    compare,
)
from .difference_mode import PairDifference, difference_targets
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
from .run_manifest import comparison_manifest, manifest_bytes
from .track_quality import quality_mask

WORKER_APPLICATION_NAME = "spherex-comparison-worker"

_INPUTS = """
SELECT o.observation_id, o.archive_id, o.fits_uri, o.sha256
FROM comparison_input i JOIN observation o USING (observation_id)
WHERE i.job_id = $1 ORDER BY i.input_order
"""

_DETECTION_COLUMNS = (
    "plane_selector",
    "x_pixel",
    "y_pixel",
    "flux",
    "flux_uncertainty",
    "positional_uncertainty",
    "ra_deg",
    "dec_deg",
    "sigma_ra_arcsec",
    "sigma_dec_arcsec",
    "ra_dec_corr",
)
_INSERT_DETECTION = (
    f"INSERT INTO detection (job_id, observation_id, {', '.join(_DETECTION_COLUMNS)}) "
    f"VALUES ({', '.join(f'${i}' for i in range(1, len(_DETECTION_COLUMNS) + 3))}) "
    "RETURNING detection_id"
)

_INSERT_TRACK = """
INSERT INTO candidate_track (
    estimated_motion_ra, estimated_motion_dec, motion_sigma_ra, motion_sigma_dec,
    fit_reduced_chi2, quality_flags
)
VALUES ($1, $2, $3, $4, $5, $6)
RETURNING track_id
"""

_INSERT_MEMBER = """
INSERT INTO track_detection (
    track_id, detection_id, observation_id, match_distance, match_score
)
VALUES ($1, $2, $3, $4, $5)
"""

_INSERT_RESIDUAL = """
INSERT INTO difference_residual (
    artifact_id, job_id, artifact_type, x_pixel, y_pixel, ra_deg, dec_deg,
    peak_z, npix, quality_flags
)
VALUES ($1, $2, 'difference_fits', $3, $4, $5, $6, $7, $8, $9)
RETURNING residual_id
"""

_LINK_RESIDUAL = """
INSERT INTO residual_detection (residual_id, detection_id, job_id) VALUES ($1, $2, $3)
"""


def _run(
    inputs: list[JobInput],
    cutout: Cutout | None,
    path: Path,
    *,
    job_id: UUID,
    execution_signature: str | None,
    request: dict,
) -> tuple[ComparisonResult, tuple[PairDifference, ...], str]:
    """Compare the inputs and write the job's files; return the results and manifest hash."""
    result = compare(inputs, cutout)
    differences = difference_targets(result, cutout, path.parent)
    content = manifest_bytes(
        comparison_manifest(
            result,
            differences,
            job_id=job_id,
            execution_signature=execution_signature,
            request=request,
        )
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return result, differences, sha256(content).hexdigest()


async def _publish(
    db,
    job_id: int,
    observations: dict[str, int],
    result: ComparisonResult,
    differences: tuple[PairDifference, ...],
) -> None:
    detection_ids = {}
    for epoch in result.epochs:
        for detection in epoch.detections:
            row = detection.detection_row()
            detection_ids[detection.key] = await db.fetchval(
                _INSERT_DETECTION,
                job_id,
                observations[epoch.archive_id],
                *(row[column] for column in _DETECTION_COLUMNS),
            )
    for track in result.tracks:
        motion = track.motion
        track_id = await db.fetchval(
            _INSERT_TRACK,
            motion.east_arcsec_per_hour,
            motion.north_arcsec_per_hour,
            float(motion.rate_covariance[0, 0] ** 0.5),
            float(motion.rate_covariance[1, 1] ** 0.5),
            motion.chi2 / motion.dof if motion.dof else None,
            quality_mask(track.quality.flags),
        )
        await db.executemany(
            _INSERT_MEMBER,
            [
                (
                    track_id,
                    detection_ids[member.detection.key],
                    observations[member.detection.archive_id],
                    hypot(*residual),
                    member.match_score,
                )
                for member, residual in zip(
                    track.candidate.members, motion.residuals_arcsec, strict=True
                )
            ],
        )
    for pair in differences:
        if pair.path is None:
            continue
        artifact_id = await insert_artifact(
            db, job_id, "difference_fits", str(pair.path), sha256=pair.sha256
        )
        for item in pair.residuals:
            residual = item.residual
            residual_id = await db.fetchval(
                _INSERT_RESIDUAL,
                artifact_id,
                job_id,
                residual.x,
                residual.y,
                item.ra_deg,
                item.dec_deg,
                residual.peak_z,
                residual.npix,
                int(residual.flags),
            )
            await db.executemany(
                _LINK_RESIDUAL,
                [(residual_id, detection_ids[key], job_id) for key in item.detection_keys],
            )


async def run_once(
    db,
    directory: Path,
    *,
    lease_seconds: float = DEFAULT_LEASE_SECONDS,
    heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
) -> bool:
    """Process one comparison job on a dedicated connection. False when none waits."""
    if lease_seconds <= 0 or heartbeat_interval <= 0:
        raise ValueError("lease_seconds and heartbeat_interval must be positive.")
    job = await claim(db, "comparison", lease_seconds=lease_seconds)
    if job is None:
        return False
    job_id, token, attempt = job["job_id"], job["lease_token"], job["attempt_count"]
    if attempt > MAX_ATTEMPTS:
        await finish(db, job_id, token, "failed", "ATTEMPT_LIMIT")
        return True
    rows = await db.fetch(_INPUTS, job_id)
    unverifiable = [row["archive_id"] for row in rows if row["sha256"] is None]
    if len(rows) < 2 or unverifiable:
        message = f"No stored SHA-256: {', '.join(unverifiable)}" if unverifiable else None
        await finish(db, job_id, token, "rejected", "INPUT_NOT_AVAILABLE", message)
        return True

    request = json.loads(job["parameters"])
    cutout = Cutout(**request["cutout"]) if request.get("cutout") else None
    manifest_path = directory / str(token) / "run_manifest.json"
    work = partial(
        _run,
        [JobInput(row["archive_id"], Path(row["fits_uri"]), row["sha256"]) for row in rows],
        cutout,
        manifest_path,
        job_id=job["public_id"],
        execution_signature=job["execution_signature"],
        request=request,
    )
    published = False
    try:
        try:
            result, differences, manifest_sha256 = await run_with_heartbeat(
                db,
                job_id,
                token,
                work,
                lease_seconds=lease_seconds,
                heartbeat_interval=heartbeat_interval,
            )
        except ComparisonRejected as refusal:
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
            observations = {row["archive_id"]: row["observation_id"] for row in rows}
            await _publish(db, job_id, observations, result, differences)
            await insert_artifact(
                db, job_id, "run_manifest", str(manifest_path), sha256=manifest_sha256
            )
            await finish(db, job_id, token, "succeeded")
            published = True  # the stored artifacts point at these files
        return True
    finally:
        if not published:
            rmtree(directory / str(token), ignore_errors=True)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "directory", type=Path, help="where manifests and difference images are stored"
    )
    parser.add_argument("--once", action="store_true", help="process at most one job")
    args = parser.parse_args()
    dsn = os.environ.get("SPHEREX_DATABASE_URL")
    if not dsn:
        parser.error("Set SPHEREX_DATABASE_URL.")
    # Artifacts store this path, so it must not depend on the working directory.
    work = partial(run_once, directory=args.directory.resolve())
    asyncio.run(poll_jobs(dsn, work, application_name=WORKER_APPLICATION_NAME, once=args.once))
