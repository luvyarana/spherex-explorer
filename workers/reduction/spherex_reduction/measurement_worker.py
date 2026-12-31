"""Claim measurement jobs, run them and publish the results (A25).

A job measures one source, sky position or track in every input and stores one
``source_measurement`` row per input, gaps included. The stored flux is the
background-subtracted sum inside the aperture, in microjansky. The manifest adds
the ePSF-corrected total for files that carry an ePSF.

``job_run`` holds the rest of a job's life: the lease, retries, and publishing
everything at once.
"""

import json
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from .comparison import JobInput, JobRejected
from .job_run import (
    Publish,
    Work,
    job_identity,
    job_inputs,
    run_job,
    verified_inputs,
    worker_command,
)
from .measurement import MeasurementResult, TrackMember, measure
from .run_manifest import measurement_manifest

WORKER_APPLICATION_NAME = "spherex-measurement-worker"

#: A requested position this close to a stored source is that source: a sixth of a
#: pixel, far below what SPHEREx can separate.
SAME_SOURCE_ARCSEC = 1.0

# shortcut: scans every source; index the sky position when the table grows large.
_NEAREST_SOURCE = """
SELECT source_id, ra_deg, dec_deg FROM (
    SELECT source_id, ra_deg, dec_deg,
           power(sin(radians(dec_deg - $2) / 2), 2) + cos(radians(dec_deg))
               * cos(radians($2)) * power(sin(radians(ra_deg - $1) / 2), 2) AS haversine
    FROM source
) near
WHERE haversine <= power(sin(radians($3::double precision / 3600) / 2), 2)
ORDER BY haversine, source_id LIMIT 1
"""

_MEMBERS = """
SELECT o.archive_id, o.fits_uri, o.sha256, d.plane_selector, d.x_pixel, d.y_pixel,
       d.positional_uncertainty, d.ra_deg, d.dec_deg, d.sigma_ra_arcsec, d.sigma_dec_arcsec,
       d.ra_dec_corr, d.flux AS flux_ujy, d.flux_uncertainty AS flux_uncertainty_ujy
FROM track_detection JOIN detection d USING (detection_id)
JOIN observation o ON o.observation_id = d.observation_id
WHERE track_id = $1 ORDER BY o.observation_time, d.detection_id
"""

_INSERT_MEASUREMENT = """
INSERT INTO source_measurement (
    job_id, observation_id, source_id, track_id, method, ra_deg, dec_deg,
    aperture_radius_pix, value_status, flux, flux_unit, uncertainty_status, flux_uncertainty,
    wavelength_source, effective_wavelength_um, quality_flags
)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, 'uJy', $11, $12, $13, $14, $15)
"""


@dataclass(frozen=True)
class Target:
    """What to measure, and the stored source or track it belongs to."""

    place: tuple[float, float] | list[TrackMember]
    source_id: int | None = None  # both None: a position without a stored source yet
    track_id: int | None = None


async def _track_members(db, track_id: int) -> list[TrackMember]:
    rows = [dict(row) for row in await db.fetch(_MEMBERS, track_id)]
    # The schema stores RA with Dec, and a correlation only with its sigmas.
    located = all(row["ra_deg"] is not None and row["ra_dec_corr"] is not None for row in rows)
    if len(rows) < 2 or not located:
        raise JobRejected("TRACK_NOT_ELIGIBLE", "The track has no stored positions to follow.")
    members = []
    for file, row in zip(verified_inputs(rows), rows, strict=True):
        for name in ("archive_id", "fits_uri", "sha256"):
            del row[name]
        # Only the sky covariance enters the fit; the stored pixel error is its worst axis.
        variance = row.pop("positional_uncertainty") ** 2
        members.append(TrackMember(file, row | {"pixel_covariance": (variance, 0.0, variance)}))
    return members


async def _target(db, request: dict) -> Target:
    if position := request.get("position"):
        place = (position["ra_deg"], position["dec_deg"])
        near = await db.fetchrow(_NEAREST_SOURCE, *place, SAME_SOURCE_ARCSEC)
        if near is None:
            return Target(place)
        return Target((near["ra_deg"], near["dec_deg"]), source_id=near["source_id"])
    if request.get("source_id"):
        source = await db.fetchrow(
            "SELECT source_id, ra_deg, dec_deg FROM source WHERE public_id = $1::uuid",
            request["source_id"],
        )
        if source is not None:
            return Target((source["ra_deg"], source["dec_deg"]), source_id=source["source_id"])
    if request.get("track_id"):
        track_id = await db.fetchval(
            "SELECT track_id FROM candidate_track WHERE public_id = $1::uuid", request["track_id"]
        )
        if track_id is not None:
            return Target(await _track_members(db, track_id), track_id=track_id)
    raise JobRejected("TARGET_NOT_AVAILABLE", "The source or track is no longer stored.")


async def _resolve_source(db, place: tuple[float, float]) -> int:
    """The stored source at a position, created when there is none."""
    # One at a time, so two jobs at the same new position share one source.
    await db.execute("SELECT pg_advisory_xact_lock(hashtextextended('new source', 0))")
    near = await db.fetchrow(_NEAREST_SOURCE, *place, SAME_SOURCE_ARCSEC)
    if near is not None:
        return near["source_id"]
    return await db.fetchval(
        "INSERT INTO source (ra_deg, dec_deg) VALUES ($1, $2) RETURNING source_id", *place
    )


def _measure(
    inputs: list[JobInput], target: Target, radius: float, identity: dict, _directory: Path
) -> tuple[MeasurementResult, dict]:
    result = measure(inputs, target.place, radius)
    return result, measurement_manifest(result, **identity)


async def _publish(
    db,
    job_id: int,
    observations: dict[str, int],
    target: Target,
    radius: float,
    result: MeasurementResult,
) -> None:
    source_id = target.source_id
    if source_id is None and target.track_id is None:
        source_id = await _resolve_source(db, target.place)
    rows = []
    for epoch in result.epochs:
        value = epoch.aperture
        uncertainty = None if value is None else value.independent_pixel_uncertainty_ujy
        wavelength = None if value is None else value.wavelength_um
        rows.append(
            (
                job_id,
                observations[epoch.archive_id],
                source_id,
                target.track_id,
                "forced_fixed" if target.track_id is None else "forced_track",
                epoch.ra_deg,
                epoch.dec_deg,
                radius,
                epoch.status,
                None if value is None else value.flux_ujy,
                "unavailable" if uncertainty is None else "measured",
                uncertainty,
                "unavailable" if wavelength is None else "local_response",
                wavelength,
                epoch.pixel_flags,
            )
        )
    await db.executemany(_INSERT_MEASUREMENT, rows)


async def _prepare(db, job) -> tuple[Work, Publish]:
    inputs, observations = await job_inputs(db, job["job_id"], at_least=1)
    request = json.loads(job["parameters"])
    target, radius = await _target(db, request), request["aperture_radius_pix"]
    return (
        partial(_measure, inputs, target, radius, job_identity(job, request)),
        partial(_publish, db, job["job_id"], observations, target, radius),
    )


async def run_once(db, directory: Path, **timing: float) -> bool:
    """Process one measurement job on a dedicated connection. False when none waits."""
    return await run_job(db, "measurement", directory, _prepare, **timing)


if __name__ == "__main__":
    worker_command(run_once, __doc__.splitlines()[0], WORKER_APPLICATION_NAME)
