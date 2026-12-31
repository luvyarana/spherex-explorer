"""Claim comparison jobs, run them and publish the results (A25).

Every job runs direct tracking. Difference imaging runs as well for each
target that passes every gate (``difference_mode``, decision D2); a closed gate
does not fail the job, and the manifest records which one it was.

A job is ``rejected`` when its inputs cannot be compared: an A1 reason, too many
sources, too long a span, an unreadable file. ``job_run`` holds the rest of a
job's life: the lease, retries, and publishing everything at once.
"""

import json
from functools import partial
from math import hypot
from pathlib import Path

from .comparison import ComparisonResult, Cutout, JobInput, compare
from .difference_mode import PairDifference, difference_targets
from .job_run import Publish, Work, job_identity, job_inputs, run_job, worker_command
from .persistence import insert_artifact
from .run_manifest import comparison_manifest
from .track_quality import quality_mask

WORKER_APPLICATION_NAME = "spherex-comparison-worker"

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


def _compare(
    inputs: list[JobInput], cutout: Cutout | None, identity: dict, directory: Path
) -> tuple[tuple[ComparisonResult, tuple[PairDifference, ...]], dict]:
    result = compare(inputs, cutout)
    differences = difference_targets(result, cutout, directory)
    return (result, differences), comparison_manifest(result, differences, **identity)


async def _publish(
    db,
    job_id: int,
    observations: dict[str, int],
    results: tuple[ComparisonResult, tuple[PairDifference, ...]],
) -> None:
    result, differences = results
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


async def _prepare(db, job) -> tuple[Work, Publish]:
    inputs, observations = await job_inputs(db, job["job_id"], at_least=2)
    request = json.loads(job["parameters"])
    cutout = Cutout(**request["cutout"]) if request.get("cutout") else None
    return (
        partial(_compare, inputs, cutout, job_identity(job, request)),
        partial(_publish, db, job["job_id"], observations),
    )


async def run_once(db, directory: Path, **timing: float) -> bool:
    """Process one comparison job on a dedicated connection. False when none waits."""
    return await run_job(db, "comparison", directory, _prepare, **timing)


if __name__ == "__main__":
    worker_command(run_once, __doc__.splitlines()[0], WORKER_APPLICATION_NAME)
