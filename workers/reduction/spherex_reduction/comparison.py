"""Direct tracking over the inputs of one comparison job (A25, decision D2).

The stages run in order, and each can refuse the job with a stable code:

1. **Suitability (A1).** Every target must allow direct tracking against the
   reference (input 1).
2. **Detection.** Peaks at ``DETECTION_SNR`` in each image (Task 18), limited
   to the cutout, then centroid and flux from a PSF fit (Task 19).
3. **Linking.** Detections are joined across dates (Task 21), fitted with a
   constant motion (Task 22) and flagged for review (A13).

A track is a candidate for review, never a confirmed object: in a crowded
field most two-image tracks are chance pairs of unrelated sources.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from math import sqrt
from pathlib import Path

import astropy.units as u
import numpy as np
from astropy.coordinates import SkyCoord
from astropy.io import fits

from .association import AssociationResult, TrackCandidate, associate
from .direct_detection import detect_sources
from .epoch_detections import EpochDetection, epoch_detection
from .fits_reader import FitsObservation, read_observation
from .motion import MotionEstimate, estimate_motion
from .preprocessing import preprocess_image
from .source_photometry import measure_sources
from .suitability import (
    Capability,
    ExposureSummary,
    SuitabilityDecision,
    assess_pair,
    summarize_exposure,
)
from .track_quality import TrackQuality, assess_track
from .wcs import celestial_wcs, observation_midpoint, observer_position_km

#: Peak and fitted SNR a source needs. Task 18 recovered 98.5% of injected
#: sources with a central SNR of 10 at this threshold.
DETECTION_SNR = 8.0
#: Longest time span the straight-line motion model has been checked on (Ophelia).
MAX_SPAN_HOURS = 120.0
#: Linking compares every source with those of the other images. This many pairs
#: take about 45 s; a full frame has over 100 million and needs a cutout.
MAX_SOURCE_PAIRS = 500_000
#: A1 samples the shared sky every 32 pixels (3.3 arcmin), so a smaller region
#: could miss every sample point and look like no overlap.
MIN_REGION_RADIUS_DEG = 3 / 60


class JobRejected(ValueError):
    """The inputs cannot give the result asked for; running again would not help."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class InputChanged(OSError):
    """A stored file no longer matches the checksum recorded at ingest."""


@dataclass(frozen=True)
class JobInput:
    archive_id: str
    path: Path
    sha256: str


@dataclass(frozen=True)
class Cutout:
    """A square on the sky, as the API's ``cutout``."""

    ra_deg: float
    dec_deg: float
    width_arcmin: float

    @property
    def centre(self) -> SkyCoord:
        return SkyCoord(self.ra_deg, self.dec_deg, unit="deg")

    @property
    def region(self) -> tuple[SkyCoord, float]:
        """The circle around the square, as A1 takes it."""
        return self.centre, max(self.width_arcmin / 60 / sqrt(2), MIN_REGION_RADIUS_DEG)

    def contains(self, sky: SkyCoord) -> np.ndarray:
        half = self.width_arcmin / 2
        # Offsets are only meaningful on the near side of the sky.
        near = self.centre.separation(sky).deg < 90
        east, north = self.centre.spherical_offsets_to(sky)
        inside = (abs(east.to_value(u.arcmin)) <= half) & (abs(north.to_value(u.arcmin)) <= half)
        return near & inside


def verify_input(item: JobInput) -> None:
    """Check the stored file against the checksum recorded at ingest."""
    with item.path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != item.sha256:
            raise InputChanged(f"{item.archive_id} does not match its stored SHA-256.")


def check_suitability(
    summaries: Sequence[ExposureSummary], cutout: Cutout | None
) -> tuple[SuitabilityDecision, ...]:
    """The A1 decision of each target against the reference, or a rejection."""
    region = None if cutout is None else cutout.region
    reference, *targets = summaries
    decisions = tuple(assess_pair(reference, target, region=region) for target in targets)
    for decision in decisions:
        for item in decision.decisions:
            if item.capability is Capability.DIRECT_TRACKING and not item.allowed:
                reasons = ", ".join(item.reasons)
                raise JobRejected(
                    item.reasons[0].upper(), f"{' and '.join(decision.archive_ids)}: {reasons}"
                )
    times = [summary.observation_time for summary in summaries]
    span = float((max(times) - min(times)).to_value("hour"))
    if span > MAX_SPAN_HOURS:
        raise JobRejected(
            "TIME_SPAN_TOO_LONG",
            f"The inputs span {span:.0f} h; motion is validated up to {MAX_SPAN_HOURS:.0f} h.",
        )
    return decisions


def find_peaks(observation: FitsObservation, cutout: Cutout | None) -> list[tuple[int, int]]:
    """Pixel (x, y) of each detection peak inside the cutout."""
    peaks = detect_sources(preprocess_image(observation), threshold=DETECTION_SNR)
    pixels = [(peak.peak_x, peak.peak_y) for peak in peaks]
    if cutout is None or not pixels:
        return pixels
    ra, dec = celestial_wcs(observation.science_header).all_pix2world(pixels, 0).T
    inside = cutout.contains(SkyCoord(ra, dec, unit="deg"))
    return [pixel for pixel, keep in zip(pixels, inside, strict=True) if keep]


def measure_peaks(
    item: JobInput, observation: FitsObservation, peaks: list[tuple[int, int]]
) -> tuple[EpochDetection, ...]:
    """Fit every peak and keep the clean fits, one per centroid."""
    with fits.open(item.path, lazy_load_hdus=True) as hdus:
        epsf = hdus["EPSF"] if "EPSF" in hdus else None
        fitted = measure_sources(observation, peaks, epsf=epsf)
    header = observation.science_header
    wcs, midpoint, observer = (
        celestial_wcs(header),
        observation_midpoint(header),
        observer_position_km(header),
    )
    found = {}
    for source in fitted:
        if source.fit_flags or source.pixel_covariance is None or source.snr is None:
            continue
        if source.snr < DETECTION_SNR:
            continue
        detection = epoch_detection(
            wcs,
            archive_id=item.archive_id,
            plane_selector="primary",
            x_pixel=source.x_pixel,
            y_pixel=source.y_pixel,
            pixel_covariance=source.pixel_covariance,
            observation_time=midpoint,
            flux_ujy=source.flux_ujy,
            flux_uncertainty_ujy=source.flux_uncertainty_ujy,
            observer_km=observer,
        )
        found[detection.key] = detection
    return tuple(found.values())


@dataclass(frozen=True)
class EpochSources:
    archive_id: str
    peaks: int  # above the threshold, before fitting
    detections: tuple[EpochDetection, ...]  # clean fits


def detect_epochs(inputs: Sequence[JobInput], cutout: Cutout | None) -> tuple[EpochSources, ...]:
    """Detect and measure sources in every image, in input order."""
    peaks, pairs = [], 0
    for item in inputs:
        try:
            found = find_peaks(read_observation(item.path), cutout)
        except ValueError as error:
            raise JobRejected("NO_USABLE_SKY", f"{item.archive_id}: {error}") from error
        pairs += len(found) * sum(map(len, peaks))
        peaks.append(found)
        if pairs > MAX_SOURCE_PAIRS:  # refuse before any of the slow fits
            raise JobRejected(
                "TOO_MANY_SOURCES", "Too many sources to link. Request a smaller cutout."
            )
    # Read again rather than hold up to 100 full images in memory.
    return tuple(
        EpochSources(
            item.archive_id, len(found), measure_peaks(item, read_observation(item.path), found)
        )
        for item, found in zip(inputs, peaks, strict=True)
    )


@contextmanager
def usable_product(archive_id: str) -> Iterator[None]:
    """Reject the job when a file is not a usable Level 2 product."""
    try:
        yield
    except JobRejected:
        raise  # already says what is wrong
    except (KeyError, ValueError, OSError) as error:
        if getattr(error, "errno", None) is not None:
            raise  # a disk fault; Astropy's format errors carry no errno
        raise JobRejected("UNREADABLE_INPUT", f"{archive_id}: {error}") from error


def summarize_inputs(inputs: Sequence[JobInput]) -> list[ExposureSummary]:
    """Read what A1 needs from each file, or reject an unusable product."""
    summaries = []
    for item in inputs:
        with usable_product(item.archive_id):
            summaries.append(summarize_exposure(item.path, archive_id=item.archive_id))
    return summaries


@dataclass(frozen=True)
class LinkedTrack:
    candidate: TrackCandidate
    motion: MotionEstimate
    quality: TrackQuality


@dataclass(frozen=True)
class ComparisonResult:
    inputs: tuple[JobInput, ...]
    suitability: tuple[SuitabilityDecision, ...]  # one per target, against the reference
    epochs: tuple[EpochSources, ...]
    tracks: tuple[LinkedTrack, ...]
    stationary_pairs: int


def link_epochs(epochs: Sequence[EpochSources]) -> tuple[tuple[LinkedTrack, ...], int]:
    """Candidate tracks across the images, and the number of stationary pairs."""
    result: AssociationResult = associate([d for epoch in epochs for d in epoch.detections])
    # Association only knows images with a detection; an empty one is missing too.
    empty = tuple(epoch.archive_id for epoch in epochs if not epoch.detections)
    tracks = []
    for found in result.tracks:
        candidate = replace(found, missing_epochs=found.missing_epochs + empty)
        motion = estimate_motion(candidate, max_span_hours=MAX_SPAN_HOURS)
        tracks.append(LinkedTrack(candidate, motion, assess_track(candidate)))
    return tuple(tracks), len(result.stationary_pairs)


def compare(inputs: Sequence[JobInput], cutout: Cutout | None = None) -> ComparisonResult:
    """Run every stage on the inputs, reference first."""
    for item in inputs:
        verify_input(item)
    suitability = check_suitability(summarize_inputs(inputs), cutout)
    epochs = detect_epochs(inputs, cutout)
    tracks, stationary_pairs = link_epochs(epochs)
    return ComparisonResult(tuple(inputs), suitability, epochs, tracks, stationary_pairs)
