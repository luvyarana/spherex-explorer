"""Scientific suitability gate for a pair of exposures (tracker task A1).

Before any processing, each capability is judged on its own, from metadata
and masks only:

* **browse**: show each image (and the two side by side). Needs a readable
  science plane with a celestial WCS, which every summary has.
* **measurement**: calibrated photometry on each image on its own (A17).
  Needs surface-brightness units and a FLAGS plane.
* **direct_tracking**: link sources detected in each image (Tasks 18, 19,
  21). Needs, in both images, calibrated units, FLAGS and VARIANCE (for
  centroid covariance), plus shared sky and two different times.
* **difference**: subtract one image from the other (Tasks 15, 16). Needs all
  of direct tracking plus the same detector and calibration, enough usable
  pixels in the shared area, and the A20 passband rule satisfied at every
  sampled point of it.

Every refusal carries stable reason codes. The fallback is the best allowed
capability (difference, then direct tracking, then measurement, then browse)
with the first reason difference was refused, so an incompatible pair never
reaches subtraction and the caller can say why.

PSF matching (Task 14) and residual alignment (A11) are checked when the job
runs, on the pixels; they can still close the difference path.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.time import Time
from astropy.wcs import WCS

from .fits_reader import read_observation
from .footprint import MIN_OVERLAP_DEG2, Footprint, Overlap, overlap
from .observation_index import index_fits
from .quality import flag_bits, reject_mask
from .spectral_comparison import SpectralMeasurement, compatibility, exposure_identity
from .wcs import celestial_wcs, pixel_to_sky, sky_to_pixel, spectral_wcs

#: provisional: share of sampled shared-area points usable in both images
MIN_USABLE_FRACTION = 0.5
#: shared area is sampled on a grid of the first image with this spacing (pixels)
SAMPLE_STEP_PIX = 32


class Capability(StrEnum):
    BROWSE = "browse"
    MEASUREMENT = "measurement"
    DIRECT_TRACKING = "direct_tracking"
    DIFFERENCE = "difference"


class Reason(StrEnum):
    UNCALIBRATED_UNIT = "uncalibrated_unit"
    NO_FLAGS = "no_flags"
    NO_VARIANCE = "no_variance"
    NO_OVERLAP = "no_overlap"
    SAME_EPOCH = "same_epoch"
    DIFFERENT_DETECTOR = "different_detector"  # or unknown
    DIFFERENT_CALIBRATION = "different_calibration"  # or unknown
    TOO_FEW_USABLE_PIXELS = "too_few_usable_pixels"
    WAVELENGTH_UNAVAILABLE = "wavelength_unavailable"
    PASSBAND_MISMATCH = "passband_mismatch"


@dataclass(frozen=True, eq=False)
class ExposureSummary:
    """What the gate needs to know about one exposure."""

    archive_id: str
    observation_time: Time
    detector: int | None  # IMAGE DETECTOR; None when absent
    calibration: str | None  # as A20: product version / pipeline version
    calibrated: bool  # surface-brightness units
    has_flags: bool
    has_variance: bool  # present, in a compatible unit
    usable: np.ndarray  # (ny, nx) pixels usable under the task 9 policy
    wcs: WCS  # celestial
    wave_wcs: object | None  # alternate WCS "W" (WCS-WAVE), or None
    footprint: Footprint


def summarize_exposure(path: str | Path, *, archive_id: str | None = None) -> ExposureSummary:
    """Read one Level 2 product. Raises if it has no readable celestial WCS."""
    path = Path(path)
    record = index_fits(path, archive_id=archive_id)
    try:
        detector, calibration = exposure_identity(path)
    except KeyError:  # no DETECTOR keyword: cannot be matched for differencing
        detector, calibration = None, None
    observation = read_observation(path)
    unit = u.Unit(observation.science_header.get("BUNIT", ""), parse_strict="silent")
    calibrated = unit.is_equivalent(u.MJy / u.sr)
    usable = np.isfinite(observation.science)
    has_flags = observation.flags is not None and observation.flags_header is not None
    if has_flags:
        usable &= ~reject_mask(observation.flags, flag_bits(observation.flags_header))
    has_variance = False
    if observation.variance is not None and observation.variance_header is not None:
        variance_unit = u.Unit(observation.variance_header.get("BUNIT", ""), parse_strict="silent")
        has_variance = calibrated and variance_unit.is_equivalent(unit**2)
        if has_variance:
            usable &= np.isfinite(observation.variance) & (observation.variance > 0)
    with fits.open(path, lazy_load_hdus=True) as hdus:
        wave_wcs = spectral_wcs(hdus, observation.science_header)
    return ExposureSummary(
        record.archive_id, record.observation_time, detector, calibration, calibrated,
        has_flags, has_variance, usable, celestial_wcs(observation.science_header), wave_wcs,
        record.footprint,
    )  # fmt: skip


@dataclass(frozen=True)
class CapabilityDecision:
    capability: Capability
    allowed: bool
    reasons: tuple[Reason, ...]  # empty when allowed


@dataclass(frozen=True)
class SharedArea:
    overlap: Overlap
    sampled_points: int  # grid points of the first image inside the second (and the region)
    usable_fraction: float | None  # usable in both images
    passband_fraction: float | None  # A20-compatible, among usable points


@dataclass(frozen=True)
class SuitabilityDecision:
    archive_ids: tuple[str, str]
    separation_hours: float
    shared: SharedArea
    decisions: tuple[CapabilityDecision, ...]  # browse, measurement, direct tracking, difference
    fallback: Capability | None  # the best allowed capability
    fallback_reason: Reason | None  # first reason difference was refused; None if allowed

    def allowed(self, capability: Capability) -> bool:
        return next(d.allowed for d in self.decisions if d.capability is capability)

    def to_dict(self) -> dict:
        return {
            "archive_ids": list(self.archive_ids),
            "separation_hours": self.separation_hours,
            "overlap_deg2": self.shared.overlap.area_deg2,
            "sampled_points": self.shared.sampled_points,
            "usable_fraction": self.shared.usable_fraction,
            "passband_fraction": self.shared.passband_fraction,
            "decisions": {
                str(d.capability): {"allowed": d.allowed, "reasons": [str(r) for r in d.reasons]}
                for d in self.decisions
            },
            "fallback": None if self.fallback is None else str(self.fallback),
            "fallback_reason": None if self.fallback_reason is None else str(self.fallback_reason),
        }


def _wavelengths(wave_wcs, x, y) -> tuple[np.ndarray, np.ndarray]:
    values = wave_wcs.pixel_to_world_values(np.asarray(x, float), np.asarray(y, float))
    wavelength, bandwidth = (
        np.asarray((np.asarray(v) * u.Unit(unit)).to_value(u.um), dtype=float)
        for v, unit in zip(values, wave_wcs.world_axis_units, strict=True)
    )
    return wavelength, bandwidth


def _shared_area(
    a: ExposureSummary, b: ExposureSummary, region: tuple[SkyCoord, float] | None
) -> tuple[SharedArea, np.ndarray | None]:
    """Sample the shared area on a grid of ``a``; return it and the compatible mask."""
    shared = overlap(a.footprint, b.footprint)
    ny, nx = a.usable.shape
    half = SAMPLE_STEP_PIX // 2
    gy, gx = np.mgrid[half:ny:SAMPLE_STEP_PIX, half:nx:SAMPLE_STEP_PIX]
    xa, ya = gx.ravel().astype(float), gy.ravel().astype(float)
    sky = pixel_to_sky(a.wcs, xa, ya)
    keep = b.footprint.contains(sky.ra.deg, sky.dec.deg)
    if region is not None:
        centre, radius_deg = region
        keep &= sky.separation(centre).deg <= radius_deg
    xb, yb = (np.asarray(v, float) for v in sky_to_pixel(b.wcs, sky))
    nyb, nxb = b.usable.shape
    ib, jb = np.rint(yb).astype(int), np.rint(xb).astype(int)
    keep &= (ib >= 0) & (ib < nyb) & (jb >= 0) & (jb < nxb)
    n = int(keep.sum())
    if n == 0:
        return SharedArea(shared, 0, None, None), None
    xa, ya, xb, yb = xa[keep], ya[keep], xb[keep], yb[keep]
    both = a.usable[ya.astype(int), xa.astype(int)] & b.usable[ib[keep], jb[keep]]
    usable_fraction = float(both.mean())
    if a.wave_wcs is None or b.wave_wcs is None or not both.any():
        return SharedArea(shared, n, usable_fraction, None), None
    wa, ba = _wavelengths(a.wave_wcs, xa[both], ya[both])
    wb, bb = _wavelengths(b.wave_wcs, xb[both], yb[both])
    # the A20 rule, with every non-wavelength field equal so only the passband is judged
    base = SpectralMeasurement("a", 0, "", "aperture", None, False, "uJy", "measured",
                               "local_response", None, None, None, None)  # fmt: skip
    ok = np.array(
        [
            compatibility(
                replace(base, wavelength_um=float(w1), bandwidth_um=float(b1)),
                replace(base, archive_id="b", wavelength_um=float(w2), bandwidth_um=float(b2)),
            ).compatible
            for w1, b1, w2, b2 in zip(wa, ba, wb, bb, strict=True)
        ]
    )
    return SharedArea(shared, n, usable_fraction, float(ok.mean())), ok


def assess_pair(
    a: ExposureSummary,
    b: ExposureSummary,
    *,
    region: tuple[SkyCoord, float] | None = None,
) -> SuitabilityDecision:
    """Judge each capability for exposures ``a`` and ``b``.

    ``region`` (centre, radius in degrees) limits the shared-area checks to a
    cutout, for example around a target, where a full-frame difference would
    fail the passband rule.
    """
    hours = float(abs((b.observation_time - a.observation_time).to_value(u.hour)))
    shared, _ = _shared_area(a, b, region)

    per_image = []
    for s in (a, b):
        if not s.calibrated:
            per_image.append(Reason.UNCALIBRATED_UNIT)
        if not s.has_flags:
            per_image.append(Reason.NO_FLAGS)
        if not s.has_variance:
            per_image.append(Reason.NO_VARIANCE)
    image = sorted(set(per_image), key=list(Reason).index)

    measurement = [r for r in image if r in (Reason.UNCALIBRATED_UNIT, Reason.NO_FLAGS)]
    pair = []
    if shared.overlap.area_deg2 <= MIN_OVERLAP_DEG2 or shared.sampled_points == 0:
        pair.append(Reason.NO_OVERLAP)
    if hours == 0 or a.archive_id == b.archive_id:
        pair.append(Reason.SAME_EPOCH)
    tracking = image + pair

    difference = list(tracking)
    if a.detector is None or a.detector != b.detector:  # unknown counts as different
        difference.append(Reason.DIFFERENT_DETECTOR)
    if a.calibration is None or a.calibration != b.calibration:
        difference.append(Reason.DIFFERENT_CALIBRATION)
    if Reason.NO_OVERLAP not in pair:
        if shared.usable_fraction is not None and shared.usable_fraction < MIN_USABLE_FRACTION:
            difference.append(Reason.TOO_FEW_USABLE_PIXELS)
        if a.wave_wcs is None or b.wave_wcs is None:
            difference.append(Reason.WAVELENGTH_UNAVAILABLE)
        elif shared.passband_fraction is not None and shared.passband_fraction < 1.0:
            difference.append(Reason.PASSBAND_MISMATCH)

    decisions = tuple(
        CapabilityDecision(capability, not reasons, tuple(reasons))
        for capability, reasons in (
            (Capability.BROWSE, []),
            (Capability.MEASUREMENT, measurement),
            (Capability.DIRECT_TRACKING, tracking),
            (Capability.DIFFERENCE, difference),
        )
    )
    fallback = next(
        (d.capability for d in reversed(decisions) if d.allowed), None
    )  # difference first
    return SuitabilityDecision(
        (a.archive_id, b.archive_id),
        hours,
        shared,
        decisions,
        fallback,
        difference[0] if difference else None,
    )
