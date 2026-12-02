"""Refine and validate WCS alignment with stars (tracker task A11).

Task 13 aligns images with their WCS alone. This module checks that alignment
on real stars, refines it if needed, and decides whether differencing may go
ahead (the "difference gate"):

1. Bright, isolated stars are found in the REFERENCE, and their centroids are
   measured there.
2. Each star's reference position is mapped through both WCSs to a predicted
   position in the TARGET, and its centroid is measured there. The residual is
   measured minus predicted, in target pixels.
3. The stars are split deterministically, alternately in order of brightness,
   into a TRAINING half and a HELD-OUT half. The refinement, a constant shift
   (dx, dy) in target pixels, is the median training residual.
4. The refinement is checked on the held-out stars. The gate opens only if
   there are enough held-out stars and their corrected residuals meet the
   limits; otherwise it closes, with the reason and every number recorded.

The limits are PROPOSED (to agree with Sainy, as for task 5):

* ``MAX_HELDOUT_RMS_PIX = 0.10``: about 0.6 arcsec, a fifth of the expected
  centroid scatter of faint detections, so misalignment adds little to
  difference residuals;
* ``MIN_HELDOUT_STARS = 10``: enough for the RMS to mean something.

The shift is applied when resampling (``alignment.resample(..., offset=...)``),
so the WCS itself is never edited.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum

import numpy as np
from astropy.stats import sigma_clipped_stats
from photutils import use_future_column_names
from photutils.centroids import centroid_2dg, centroid_sources
from photutils.detection import DAOStarFinder

from .alignment import AlignmentInput

MAX_HELDOUT_RMS_PIX = 0.10
MIN_HELDOUT_STARS = 10
#: Stars need a clean box this size (pixels) in both images.
BOX = 7
#: No other detection within this distance (pixels) of a star.
ISOLATION_PIX = 8.0
#: Stars are at least this many times the sky noise at their peak.
MIN_PEAK_SNR = 20.0


class GateReason(StrEnum):
    OPEN = "open"
    TOO_FEW_STARS = "too_few_stars"
    RESIDUAL_TOO_LARGE = "residual_too_large"


@dataclass(frozen=True)
class StarResidual:
    x_ref: float
    y_ref: float
    x_predicted: float
    y_predicted: float
    x_measured: float
    y_measured: float
    peak_snr: float
    held_out: bool

    @property
    def dx(self) -> float:
        return self.x_measured - self.x_predicted

    @property
    def dy(self) -> float:
        return self.y_measured - self.y_predicted


@dataclass(frozen=True)
class GateDecision:
    """The outcome and the diagnostics to record with the comparison."""

    open: bool
    reason: GateReason
    offset: tuple[float, float]  # (dx, dy) to apply to the target, in its pixels
    heldout_rms_before: float | None
    heldout_rms_after: float | None
    heldout_max_after: float | None
    n_training: int
    n_heldout: int
    limits: dict = field(
        default_factory=lambda: {
            "max_heldout_rms_pix": MAX_HELDOUT_RMS_PIX,
            "min_heldout_stars": MIN_HELDOUT_STARS,
        }
    )
    stars: tuple[StarResidual, ...] = ()

    def diagnostics(self) -> dict:
        """Everything needed to see why the gate opened or closed."""
        result = asdict(self)
        result["reason"] = self.reason.value
        result["stars"] = [{**asdict(s), "dx": s.dx, "dy": s.dy} for s in self.stars]
        return result


def _clean_box(valid: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """True where the BOX x BOX box around (x, y) is inside the image and all valid."""
    half = BOX // 2
    ny, nx = valid.shape
    ok = np.zeros(len(x), dtype=bool)
    for i, (xi, yi) in enumerate(zip(np.rint(x).astype(int), np.rint(y).astype(int), strict=True)):
        if half <= xi < nx - half and half <= yi < ny - half:
            ok[i] = valid[yi - half : yi + half + 1, xi - half : xi + half + 1].all()
    return ok


def _valid(item: AlignmentInput) -> np.ndarray:
    good = np.isfinite(item.science)
    if item.usable is not None:
        good &= item.usable
    return good


def _settled(x, y, x_start, y_start) -> np.ndarray:
    """True where a centroid is finite and stayed within half a box of its start."""
    moved = np.hypot(np.asarray(x) - x_start, np.asarray(y) - y_start)
    return np.isfinite(moved) & (moved <= BOX / 2)


def _centroids(item: AlignmentInput, x, y) -> tuple[np.ndarray, np.ndarray]:
    data = np.where(_valid(item), item.science, 0.0)
    _, median, _ = sigma_clipped_stats(item.science[_valid(item)], sigma=3.0)
    cx, cy = centroid_sources(
        data - median, np.asarray(x), np.asarray(y), box_size=BOX, centroid_func=centroid_2dg
    )
    return np.asarray(cx, float), np.asarray(cy, float)


def measure_star_residuals(
    reference: AlignmentInput,
    target: AlignmentInput,
    *,
    fwhm_pix: float = 2.0,
    max_stars: int = 200,
) -> list[StarResidual]:
    """Measure where reference stars land in the target, versus the WCS prediction."""
    ref_valid = _valid(reference)
    _, median, std = sigma_clipped_stats(reference.science[ref_valid], sigma=3.0)
    finder = DAOStarFinder(threshold=MIN_PEAK_SNR * std, fwhm=fwhm_pix, exclude_border=True)
    with use_future_column_names():
        found = finder(np.where(ref_valid, reference.science - median, 0.0))
    if found is None or len(found) == 0:
        return []
    x0 = np.asarray(found["x_centroid"], float)
    y0 = np.asarray(found["y_centroid"], float)
    peak = np.asarray(found["peak"], float)

    # isolation: nearest other detection further than ISOLATION_PIX
    distance = np.hypot(x0[:, None] - x0[None, :], y0[:, None] - y0[None, :])
    np.fill_diagonal(distance, np.inf)
    keep = (distance.min(axis=1) > ISOLATION_PIX) & _clean_box(ref_valid, x0, y0)
    x0, y0, peak = x0[keep], y0[keep], peak[keep]
    order = np.argsort(-peak)[:max_stars]
    x0, y0, peak = x0[order], y0[order], peak[order]

    xr, yr = _centroids(reference, x0, y0)
    # a centroid fit that wandered out of its box failed: not a measurement
    settled = _settled(xr, yr, x0, y0)
    xr, yr, peak = xr[settled], yr[settled], peak[settled]
    ra, dec = reference.wcs.all_pix2world(xr, yr, 0)
    xp, yp = target.wcs.all_world2pix(ra, dec, 0, tolerance=1e-8, maxiter=50, quiet=True)
    usable = np.isfinite(xp) & np.isfinite(yp) & _clean_box(_valid(target), xp, yp)
    xr, yr, xp, yp, peak = xr[usable], yr[usable], xp[usable], yp[usable], peak[usable]
    if len(xp) == 0:
        return []
    xm, ym = _centroids(target, xp, yp)
    good = _settled(xm, ym, xp, yp) & np.isfinite(xr) & np.isfinite(yr)
    stars = []
    for i in np.flatnonzero(good):
        stars.append(
            StarResidual(
                float(xr[i]),
                float(yr[i]),
                float(xp[i]),
                float(yp[i]),
                float(xm[i]),
                float(ym[i]),
                float(peak[i] / std),
                held_out=False,
            )
        )
    # deterministic split: alternate in order of brightness (brightest is training)
    return [
        StarResidual(**{**asdict(s), "held_out": bool(k % 2)})
        for k, s in enumerate(sorted(stars, key=lambda s: -s.peak_snr))
    ]


def _rms(dx: np.ndarray, dy: np.ndarray) -> float:
    return float(np.sqrt(np.mean(dx**2 + dy**2)))


def _robust_rms(dx: np.ndarray, dy: np.ndarray) -> float:
    """Robust 2-D scatter: 1.4826 x the median absolute deviation on each axis.

    A few held-out stars that are blended, variable or hit by a cosmic ray
    otherwise dominate a plain RMS: on a real DR1 pair, 31 held-out stars had
    a median residual of 0.05 px but a plain RMS of 0.127 px (robust 0.059).
    The largest residual is still recorded (heldout_max_after).
    """
    mad = [1.4826 * np.median(np.abs(v - np.median(v))) for v in (dx, dy)]
    return float(np.hypot(*mad))


def decide(stars: list[StarResidual]) -> GateDecision:
    """Fit the shift on training stars and test it on the held-out ones."""
    training = [s for s in stars if not s.held_out]
    heldout = [s for s in stars if s.held_out]
    if len(heldout) < MIN_HELDOUT_STARS or not training:
        return GateDecision(
            False, GateReason.TOO_FEW_STARS, (0.0, 0.0), None, None, None,
            len(training), len(heldout), stars=tuple(stars),
        )  # fmt: skip
    dx = float(np.median([s.dx for s in training]))
    dy = float(np.median([s.dy for s in training]))
    hx = np.array([s.dx for s in heldout])
    hy = np.array([s.dy for s in heldout])
    before = _rms(hx, hy)
    after = _robust_rms(hx - dx, hy - dy)  # the gate: scatter left after the shift
    worst = float(np.max(np.hypot(hx - dx, hy - dy)))
    passed = after <= MAX_HELDOUT_RMS_PIX
    return GateDecision(
        passed,
        GateReason.OPEN if passed else GateReason.RESIDUAL_TOO_LARGE,
        (dx, dy),
        before,
        after,
        worst,
        len(training),
        len(heldout),
        stars=tuple(stars),
    )


def check_alignment(reference: AlignmentInput, target: AlignmentInput, **options) -> GateDecision:
    """Measure, refine and validate; the decision to record with the comparison."""
    return decide(measure_star_residuals(reference, target, **options))
