"""Measure one target in every input of a measurement job (A25, A17, A18).

The target is a fixed sky position or a candidate track. The aperture is placed
there whether or not a source was detected (forced photometry), on the original
calibrated pixels, so a faint source keeps its signed flux.

Each input gives one outcome: ``measured``, ``masked`` (an unusable pixel in the
aperture, or no usable sky around it) or ``no_coverage`` (the aperture and its
sky annulus do not fit inside the image). The last two are gaps, never a flux.

A track is followed by refitting its stored detections, with the spacecraft
positions from their files, and predicting its place at each input's midpoint.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.wcs.utils import proj_plane_pixel_scales

from .association import TangentPlane, TrackFit, fit_track
from .comparison import MAX_SPAN_HOURS, JobInput, JobRejected, usable_product, verify_input
from .epoch_detections import EpochDetection
from .photometry import ApertureError, ApertureMeasurement, ApertureReason, measure_fits_aperture
from .wcs import celestial_wcs, observation_midpoint, observer_position_km, sky_to_pixel

#: Largest 1-sigma error of a predicted track position, in pixels. Beyond it the
#: aperture could miss part of the source and give a wrong flux.
MAX_POSITION_SIGMA_PIX = 0.5


def sky_annulus(radius: float) -> tuple[float, float]:
    """The sky annulus of an aperture: 5 to 9 pixels for the 2.5 pixels checked in A17
    and A18, and the same gap and width around a larger aperture."""
    inner = max(5.0, radius + 2.5)
    return inner, inner + 4.0


@dataclass(frozen=True)
class TrackMember:
    """A stored detection of the track, and the file it was found in."""

    file: JobInput
    detection: dict  # the EpochDetection fields stored in the database


@dataclass(frozen=True)
class EpochMeasurement:
    archive_id: str
    ra_deg: float  # where the aperture was placed
    dec_deg: float
    status: str  # "measured", "masked" or "no_coverage"
    pixel_flags: int  # every quality bit set inside the aperture, bit 31 excluded
    aperture: ApertureMeasurement | None


@dataclass(frozen=True)
class MeasurementResult:
    inputs: tuple[JobInput, ...]
    members: tuple[TrackMember, ...]  # empty for a fixed position
    annulus: tuple[float, float]
    epochs: tuple[EpochMeasurement, ...]  # in input order


def fit_members(members: Sequence[TrackMember]) -> tuple[TrackFit, list[EpochDetection]]:
    """Refit the track as Task 22 did, from its stored detections."""
    detections = []
    for member in members:
        verify_input(member.file)
        with usable_product(member.file.archive_id):
            header = fits.getheader(member.file.path, "IMAGE")
            detections.append(
                EpochDetection(
                    archive_id=member.file.archive_id,
                    observation_time=observation_midpoint(header).utc,
                    observer_km=observer_position_km(header),
                    **member.detection,
                )
            )
    origin = min(detections, key=lambda detection: detection.observation_time)
    return fit_track(TangentPlane(origin.ra_deg, origin.dec_deg), detections, origin), detections


def track_position(
    fit: TrackFit, detections: Sequence[EpochDetection], item: JobInput
) -> tuple[float, float]:
    """Where the track is at an input's midpoint, or a rejection when that is not known."""
    with usable_product(item.archive_id):
        header = fits.getheader(item.path, "IMAGE")
        midpoint = observation_midpoint(header).utc
        pixel_arcsec = float(proj_plane_pixel_scales(celestial_wcs(header)).mean()) * 3600
    times = [midpoint, *(detection.observation_time for detection in detections)]
    span = float((max(times) - min(times)).to_value("hour"))
    if span > MAX_SPAN_HOURS:
        raise JobRejected(
            "TIME_SPAN_TOO_LONG",
            f"{item.archive_id} and the track span {span:.0f} h; "
            f"motion is validated up to {MAX_SPAN_HOURS:.0f} h.",
        )
    offset, covariance = fit.predict(midpoint, observer_position_km(header))
    sigma = float(np.sqrt(np.linalg.eigvalsh(covariance)[-1])) / pixel_arcsec
    if sigma > MAX_POSITION_SIGMA_PIX:
        raise JobRejected(
            "TRACK_POSITION_UNCERTAIN",
            f"{item.archive_id}: the predicted position is uncertain by {sigma:.1f} pixels; "
            f"the limit is {MAX_POSITION_SIGMA_PIX}.",
        )
    return fit.plane.sky(offset)


def _pixel_flags(item: JobInput, position: SkyCoord, radius: float) -> int:
    with fits.open(item.path, lazy_load_hdus=True) as hdus:
        x, y = map(float, sky_to_pixel(celestial_wcs(hdus["IMAGE"].header), position))
        flags = hdus["FLAGS"].data
        rows, columns = np.ogrid[: flags.shape[0], : flags.shape[1]]
        inside = flags[np.hypot(columns - x, rows - y) <= radius]
    # Bit 31 is the sign of the database's integer column, and SPHEREx does not use it.
    return int(np.bitwise_or.reduce(inside.astype(np.int64), initial=0)) & 0x7FFFFFFF


def measure_epoch(item: JobInput, ra_deg: float, dec_deg: float, radius: float) -> EpochMeasurement:
    """Measure one input at a sky position, or say why there is no value."""
    position = SkyCoord(ra_deg, dec_deg, unit="deg")
    status, aperture = "measured", None
    with usable_product(item.archive_id):
        with fits.open(item.path, lazy_load_hdus=True) as hdus:
            has_epsf = "EPSF" in hdus
        try:
            aperture = measure_fits_aperture(
                item.path,
                position,
                radius=radius,
                annulus=sky_annulus(radius),
                correct_epsf=has_epsf,
            )
        except ApertureError as error:
            if error.reason is ApertureReason.INVALID_INPUT:
                raise JobRejected("NOT_MEASURABLE", f"{item.archive_id}: {error}") from error
            status = str(error.reason)
        flags = _pixel_flags(item, position, radius)
    return EpochMeasurement(item.archive_id, ra_deg, dec_deg, status, flags, aperture)


def measure(
    inputs: Sequence[JobInput], target: tuple[float, float] | Sequence[TrackMember], radius: float
) -> MeasurementResult:
    """Measure a fixed (RA, Dec) in degrees, or a track given as its members."""
    for item in inputs:
        verify_input(item)
    members: tuple[TrackMember, ...] = ()
    if isinstance(target[0], TrackMember):
        members = tuple(target)
        fit, detections = fit_members(members)
        positions = [track_position(fit, detections, item) for item in inputs]
    else:
        positions = [target] * len(inputs)
    epochs = tuple(
        measure_epoch(item, *position, radius)
        for item, position in zip(inputs, positions, strict=True)
    )
    return MeasurementResult(tuple(inputs), members, sky_annulus(radius), epochs)
