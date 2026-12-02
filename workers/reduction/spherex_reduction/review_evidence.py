"""Evidence packet for reviewing one candidate track (tracker task A14).

A reviewer deciding whether a Task 21 track is a real moving object needs to
see, for each epoch, what was found and what was expected:

* **Members** are traced to their input: archive ID, image plane and pixel
  centroid, with the sky position and its covariance, the flux, and the
  chi-square of the offset from the fitted track (``match_score``). The
  packet also gives the position the fit predicts at that time and the
  east/north residual in arcsec.
* **Alternatives** are the other detections that fell inside the
  association gate at an epoch (A13 ``competing_detections``). Each is shown
  with its own pixel and sky position and its chi-square against the
  prediction, so the reviewer can see how close the choice was.
* **Missing epochs** get the predicted position and its uncertainty, so the
  reviewer can look where the object should have been.
* **Masks and flags.** Given the input planes, the packet reports the FLAGS
  names set around each member's pixel and whether the quality policy
  (task 9) rejects any of them. For a missing epoch it says whether the
  predicted position was off the image, masked, or on clean pixels where
  nothing was detected.
* **Flags** are A13's track-quality flags plus four review flags, agreed in
  the PR #16 review: ``blended_member`` (Task 19 group size above one),
  ``masked_member``, ``possible_proper_motion`` (Task 22) and
  ``rate_near_window_edge`` (within 10% of either end of the rate window).

The packet never changes the track: its member keys are the track's.
Rates are arcsec per hour, offsets arcsec, fluxes microjansky.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from enum import StrEnum
from pathlib import Path

import numpy as np
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.time import Time
from astropy.wcs import WCS

from .association import (
    RateWindow,
    TangentPlane,
    TrackCandidate,
    chi_square,
    fit_track,
)
from .epoch_detections import ARCSEC_PER_RAD, EpochDetection
from .motion import MotionEstimate, MotionRegime
from .quality import bit_counts, flag_bits, reject_mask
from .track_quality import assess_track
from .wcs import celestial_wcs, observer_position_km, sky_to_pixel

FORMAT_VERSION = "1.1"  # 1.1: missing epochs carry a near-miss detection
#: a rate this close to either end of the window (as a fraction of that end)
RATE_EDGE_FRACTION = 0.10
#: a supplied detection at a missing epoch within this chi-square of the prediction
#: is shown as a near miss (outside the association gate, but close); provisional
NEAR_MISS_CHI2 = 100.0
#: half-size of the pixel box inspected around a position (3 x 3)
INSPECT_HALF_PIX = 1


class ReviewFlag(StrEnum):
    BLENDED_MEMBER = "blended_member"
    MASKED_MEMBER = "masked_member"
    POSSIBLE_PROPER_MOTION = "possible_proper_motion"
    RATE_NEAR_WINDOW_EDGE = "rate_near_window_edge"


@dataclass(frozen=True)
class InputPlane:
    """What the packet needs from one input image."""

    archive_id: str
    wcs: WCS
    shape: tuple[int, int]  # (ny, nx)
    flags: np.ndarray | None
    bits: Mapping[str, int]
    fits_uri: str | None = None
    sha256: str | None = None
    observer_km: tuple[float, float, float] | None = None  # spacecraft, for parallax


def input_plane(
    path: str | Path, *, archive_id: str | None = None, sha256: str | None = None
) -> InputPlane:
    """Read the celestial WCS and FLAGS plane of a Level 2 product.

    Pass the stored ``archive_id`` when the local file was renamed; it
    defaults to the file name.
    """
    path = Path(path)
    with fits.open(path) as hdus:
        header = hdus["IMAGE"].header
        shape = (int(header["NAXIS2"]), int(header["NAXIS1"]))
        flags = bits = None
        if "FLAGS" in hdus:
            flags = np.asarray(hdus["FLAGS"].data)
            bits = flag_bits(hdus["FLAGS"].header)
        return InputPlane(
            archive_id or path.name.removesuffix(".fits"), celestial_wcs(header), shape, flags,
            bits or {}, str(path), sha256, observer_position_km(header),
        )  # fmt: skip


@dataclass(frozen=True)
class PlaneInspection:
    x_pixel: float
    y_pixel: float
    on_image: bool
    flags: tuple[str, ...]  # names set in the box; undocumented bits as bit<n>
    rejected: bool  # the quality policy rejects at least one pixel of the box
    fits_uri: str | None
    sha256: str | None


def inspect(plane: InputPlane, x: float, y: float) -> PlaneInspection:
    """FLAGS around zero-based pixel (x, y), in a box of side 2 * INSPECT_HALF_PIX + 1."""
    ny, nx = plane.shape
    on_image = bool(np.isfinite(x) and np.isfinite(y))
    on_image = on_image and -0.5 <= x <= nx - 0.5 and -0.5 <= y <= ny - 0.5
    if not on_image or plane.flags is None:
        return PlaneInspection(float(x), float(y), on_image, (), False, plane.fits_uri,
                               plane.sha256)  # fmt: skip
    cx, cy, h = int(round(x)), int(round(y)), INSPECT_HALF_PIX
    box = plane.flags[max(cy - h, 0) : cy + h + 1, max(cx - h, 0) : cx + h + 1]
    set_names = tuple(sorted(bit_counts(box, dict(plane.bits))))
    rejected = bool(reject_mask(box, dict(plane.bits)).any())
    return PlaneInspection(float(x), float(y), True, set_names, rejected, plane.fits_uri,
                           plane.sha256)  # fmt: skip


@dataclass(frozen=True)
class SkyPrediction:
    ra_deg: float
    dec_deg: float
    covariance_arcsec2: tuple[tuple[float, float], tuple[float, float]]  # east, north


@dataclass(frozen=True)
class DetectionEvidence:
    key: str
    archive_id: str
    plane_selector: str
    observation_time_utc: str
    x_pixel: float
    y_pixel: float
    ra_deg: float
    dec_deg: float
    sigma_ra_arcsec: float  # east, includes cos(dec)
    sigma_dec_arcsec: float
    ra_dec_corr: float
    flux_ujy: float
    flux_uncertainty_ujy: float
    predicted: SkyPrediction  # where the fitted track puts the object at this time
    residual_east_arcsec: float
    residual_north_arcsec: float
    chi2: float  # members: match_score; alternatives: against the prediction
    blend_group_size: int | None = None  # Task 19 group size, when supplied
    inspection: PlaneInspection | None = None  # FLAGS at the pixel, when the plane is supplied


@dataclass(frozen=True)
class MissingEpoch:
    archive_id: str
    observation_time_utc: str | None  # None when the epoch's time was not supplied
    predicted: SkyPrediction | None
    inspection: PlaneInspection | None = None  # at the predicted pixel
    # off_image, outside_gate, masked or not_detected, when it can be told
    reason: str | None = None
    nearest: DetectionEvidence | None = None  # closest supplied detection, if a near miss


@dataclass(frozen=True)
class ReviewPacket:
    format_version: str
    track_keys: tuple[str, ...]  # member detection keys, time order
    rate_arcsec_per_hour: float
    position_angle_deg: float
    chi2: float
    dof: int
    flags: tuple[str, ...]
    members: tuple[DetectionEvidence, ...]
    alternatives: tuple[tuple[str, tuple[DetectionEvidence, ...]], ...]  # by epoch
    unresolved_alternatives: tuple[str, ...]  # keys whose detections were not supplied
    missing_epochs: tuple[MissingEpoch, ...]

    def to_dict(self) -> dict:
        """JSON-ready form (tuples become lists)."""
        return asdict(self)


def _utc(t: Time) -> str:
    return t.utc.isot + "Z"


class _Fit:
    """The track's constant-velocity fit, with predictions in the sky."""

    def __init__(self, track: TrackCandidate) -> None:
        detections = [m.detection for m in track.members]
        self.origin = detections[0]
        self.plane = TangentPlane(self.origin.ra_deg, self.origin.dec_deg)
        self.fit = fit_track(self.plane, detections, self.origin)

    def predict(self, t: Time, observer_km=None) -> tuple[np.ndarray, np.ndarray]:
        # without the observer position a fitted parallax term contributes nothing
        return self.fit.predict(t, observer_km)

    def to_sky(self, xy: np.ndarray, cov: np.ndarray) -> SkyPrediction:
        v = self.plane.centre + (xy[0] * self.plane.east + xy[1] * self.plane.north) / (
            ARCSEC_PER_RAD
        )
        v = v / np.linalg.norm(v)
        ra = float(np.degrees(np.arctan2(v[1], v[0])) % 360.0)
        dec = float(np.degrees(np.arcsin(np.clip(v[2], -1.0, 1.0))))
        return SkyPrediction(ra, dec, tuple(tuple(float(c) for c in row) for row in cov))

    def evidence(self, d: EpochDetection, chi2: float | None = None) -> DetectionEvidence:
        predicted, predicted_cov = self.predict(d.observation_time, d.observer_km)
        residual = self.plane.xy(d) - predicted
        if chi2 is None:  # an alternative: its offset from the prediction
            chi2 = chi_square(residual, d.sky_covariance_arcsec2 + predicted_cov)
        return DetectionEvidence(
            key=d.key,
            archive_id=d.archive_id,
            plane_selector=d.plane_selector,
            observation_time_utc=_utc(d.observation_time),
            x_pixel=d.x_pixel,
            y_pixel=d.y_pixel,
            ra_deg=d.ra_deg,
            dec_deg=d.dec_deg,
            sigma_ra_arcsec=d.sigma_ra_arcsec,
            sigma_dec_arcsec=d.sigma_dec_arcsec,
            ra_dec_corr=d.ra_dec_corr,
            flux_ujy=d.flux_ujy,
            flux_uncertainty_ujy=d.flux_uncertainty_ujy,
            predicted=self.to_sky(predicted, predicted_cov),
            residual_east_arcsec=float(residual[0]),
            residual_north_arcsec=float(residual[1]),
            chi2=float(chi2),
        )


def build_review_packet(
    track: TrackCandidate,
    *,
    detections: Mapping[str, EpochDetection] | None = None,
    epoch_times: Mapping[str, Time] | None = None,
    rate_window: RateWindow | None = None,
    max_reduced_chi2: float | None = None,
    max_member_chi2: float | None = None,
    planes: Mapping[str, InputPlane] | None = None,
    blends: Mapping[str, int] | None = None,
    motion: MotionEstimate | None = None,
) -> ReviewPacket:
    """Package the evidence for one track.

    ``detections`` (key -> detection) resolves alternative keys; any that are
    not supplied are listed as unresolved rather than dropped. ``epoch_times``
    (archive ID -> exposure midpoint) lets missing epochs carry a predicted
    position. The limits are passed to A13's ``assess_track``. ``planes``
    (archive ID -> input plane) adds FLAGS inspections, ``blends`` (detection
    key -> Task 19 group size) marks blended members, and ``motion`` (Task 22)
    adds the proper-motion flag.
    """
    if len(track.members) < 2:
        raise ValueError("a track has at least two members")
    detections = detections or {}
    epoch_times = epoch_times or {}
    planes = planes or {}
    blends = blends or {}
    fit = _Fit(track)

    def annotate(evidence: DetectionEvidence) -> DetectionEvidence:
        plane = planes.get(evidence.archive_id)
        return replace(
            evidence,
            blend_group_size=blends.get(evidence.key),
            inspection=inspect(plane, evidence.x_pixel, evidence.y_pixel) if plane else None,
        )

    members = tuple(annotate(fit.evidence(m.detection, m.match_score)) for m in track.members)

    alternatives = []
    unresolved = []
    for epoch, keys in sorted(track.alternatives.items()):
        found = []
        for key in keys:
            if key in detections:
                found.append(annotate(fit.evidence(detections[key])))
            else:
                unresolved.append(key)
        if found:
            alternatives.append((epoch, tuple(sorted(found, key=lambda e: (e.chi2, e.key)))))

    missing = []
    for archive_id in track.missing_epochs:
        t = epoch_times.get(archive_id)
        plane = planes.get(archive_id)
        # the plane's header gives the spacecraft position, so the prediction carries parallax
        observer = None if plane is None else plane.observer_km
        predicted = None if t is None else fit.to_sky(*fit.predict(t, observer))
        inspection = reason = nearest = None
        # a detection that was found but fell outside the gate must not read as "not detected"
        near = [fit.evidence(d) for d in detections.values() if d.archive_id == archive_id]
        near = [e for e in near if e.chi2 <= NEAR_MISS_CHI2]
        if near:
            nearest = annotate(min(near, key=lambda e: (e.chi2, e.key)))
        if predicted is not None and plane is not None:
            sky = SkyCoord(predicted.ra_deg, predicted.dec_deg, unit="deg")
            x, y = (float(v) for v in sky_to_pixel(plane.wcs, sky))
            inspection = inspect(plane, x, y)
            if not inspection.on_image:
                reason = "off_image"
            elif nearest is not None:
                reason = "outside_gate"
            elif inspection.rejected:
                reason = "masked"
            elif plane.flags is not None:
                reason = "not_detected"
        elif nearest is not None:
            reason = "outside_gate"
        missing.append(
            MissingEpoch(
                archive_id, None if t is None else _utc(t), predicted, inspection, reason, nearest
            )
        )

    quality = assess_track(
        track,
        rate_window=rate_window,
        max_reduced_chi2=max_reduced_chi2,
        max_member_chi2=max_member_chi2,
    )
    flags = [str(f) for f in quality.flags]
    if any((m.blend_group_size or 1) > 1 for m in members):
        flags.append(ReviewFlag.BLENDED_MEMBER)
    if any(m.inspection is not None and m.inspection.rejected for m in members):
        flags.append(ReviewFlag.MASKED_MEMBER)
    if motion is not None and motion.motion_regime() is MotionRegime.POSSIBLE_PROPER_MOTION:
        flags.append(ReviewFlag.POSSIBLE_PROPER_MOTION)
    window = rate_window or RateWindow()
    rate = track.rate_arcsec_per_hour
    if (
        window.min_arcsec_per_hour <= rate <= window.min_arcsec_per_hour * (1 + RATE_EDGE_FRACTION)
        or window.max_arcsec_per_hour * (1 - RATE_EDGE_FRACTION) <= rate
        <= window.max_arcsec_per_hour
    ):  # fmt: skip
        flags.append(ReviewFlag.RATE_NEAR_WINDOW_EDGE)
    return ReviewPacket(
        format_version=FORMAT_VERSION,
        track_keys=tuple(m.detection.key for m in track.members),
        rate_arcsec_per_hour=track.rate_arcsec_per_hour,
        position_angle_deg=track.position_angle_deg,
        chi2=track.chi2,
        dof=track.dof,
        flags=tuple(str(f) for f in flags),
        members=members,
        alternatives=tuple(alternatives),
        unresolved_alternatives=tuple(unresolved),
        missing_epochs=tuple(missing),
    )
