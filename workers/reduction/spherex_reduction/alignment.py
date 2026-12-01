"""Put the images of a comparison on one pixel grid using their WCS (tracker task 13).

Grid selection is deterministic: the grid is the native pixel grid of the
REFERENCE image, input 1 of the comparison (the order A2 stores). The
reference is never resampled, so its pixels, and detections measured on them,
stay on their native grid (A4). Every other input is resampled onto it.

Resampling is bilinear interpolation of surface brightness through both WCSs,
SIP distortion included. Each target pixel centre is mapped to the sky by the
reference WCS and back to a position (u, v) in the source image; the four
source pixels around (u, v) are combined with bilinear weights w_i:

    science  = sum(w_i * s_i)        (exact for a linear gradient)
    variance = sum(w_i**2 * v_i)     (independent source pixels)

Interpolation correlates neighbouring output pixels; the variance above is
per pixel and does not describe that covariance (task 16 handles it).

A target pixel is MASKED (science and variance NaN, ``valid`` False) when:

* its (u, v) lies outside the source image (incomplete coverage), or
* any of the four source pixels with non-zero weight is unusable: rejected by
  the quality policy, or not finite in science or variance.

Single-image and no-overlap comparisons are recognised before any
resampling and reported through ``AlignmentResult.status``.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from enum import StrEnum

import numpy as np
from astropy.wcs import WCS

from .footprint import MIN_OVERLAP_DEG2, footprint_from_wcs, overlap

#: Tolerance, in pixels, for a resampled position on the source image's edge.
#: Far below the agreed WCS round-trip tolerance of 1e-3 px (task 5).
EDGE_SLACK_PIX = 1e-6


class AlignmentStatus(StrEnum):
    ALIGNED = "aligned"
    SINGLE_IMAGE = "single_image"
    NO_OVERLAP = "no_overlap"


@dataclass(frozen=True)
class AlignmentInput:
    """One image of a comparison, in its native orientation (indexed [y, x]).

    ``usable`` is the quality mask (True = may be used); ``variance`` is in the
    science unit squared. Either may be None (all usable / no variance).
    """

    science: np.ndarray
    wcs: WCS
    variance: np.ndarray | None = None
    usable: np.ndarray | None = None

    @property
    def shape(self) -> tuple[int, int]:
        return self.science.shape


@dataclass(frozen=True)
class Grid:
    """The common pixel grid: the reference image's WCS and shape."""

    wcs: WCS
    shape: tuple[int, int]

    @property
    def grid_id(self) -> str:
        """A stable fingerprint of the grid (WCS cards and shape), for provenance."""
        header = self.wcs.to_header(relax=True)
        cards = sorted(
            f"{key}={header[key]!r}" for key in header if key not in ("DATE", "MJDREF", "COMMENT")
        )
        text = "|".join([f"shape={self.shape}", *cards])
        return hashlib.sha256(text.encode()).hexdigest()


@dataclass(frozen=True)
class AlignedImage:
    science: np.ndarray  # NaN where masked
    variance: np.ndarray | None  # NaN where masked
    valid: np.ndarray  # True where the value is usable

    @property
    def coverage_fraction(self) -> float:
        return float(self.valid.mean())


@dataclass(frozen=True)
class AlignmentResult:
    status: AlignmentStatus
    grid: Grid
    images: tuple[AlignedImage, ...]  # one per input, in input order
    overlap_deg2: tuple[float, ...]  # sky overlap of each input with the reference


def select_grid(inputs: list[AlignmentInput]) -> Grid:
    """The deterministic common grid: the reference (first) input's native grid."""
    if not inputs:
        raise ValueError("a comparison needs at least one input")
    reference = inputs[0]
    return Grid(wcs=reference.wcs.deepcopy(), shape=reference.shape)


def _usable(item: AlignmentInput) -> np.ndarray:
    good = np.isfinite(item.science)
    if item.usable is not None:
        if item.usable.shape != item.shape:
            raise ValueError("usable mask must match the science shape")
        good &= item.usable
    if item.variance is not None:
        if item.variance.shape != item.shape:
            raise ValueError("variance must match the science shape")
        good &= np.isfinite(item.variance) & (item.variance >= 0)
    return good


def _native(item: AlignmentInput) -> AlignedImage:
    good = _usable(item)
    science = np.where(good, item.science, np.nan)
    variance = None if item.variance is None else np.where(good, item.variance, np.nan)
    return AlignedImage(science, variance, good)


def _snap(fraction: np.ndarray) -> np.ndarray:
    fraction = np.where(fraction < EDGE_SLACK_PIX, 0.0, fraction)
    return np.where(fraction > 1 - EDGE_SLACK_PIX, 1.0, fraction)


def resample(
    item: AlignmentInput, grid: Grid, offset: tuple[float, float] = (0.0, 0.0)
) -> AlignedImage:
    """Resample one input onto ``grid`` (bilinear, WCS to WCS, SIP included).

    ``offset`` (dx, dy), in the input's pixels, is added to every predicted
    position: the star-based refinement from task A11. The WCS is not edited.
    """
    ny, nx = grid.shape
    gy, gx = np.mgrid[0:ny, 0:nx].astype(float)
    ra, dec = grid.wcs.all_pix2world(gx, gy, 0)
    u, v = item.wcs.all_world2pix(ra, dec, 0, tolerance=1e-8, maxiter=50, quiet=True)
    u = u + offset[0]
    v = v + offset[1]

    sy, sx = item.shape
    # A pixel -> sky -> pixel round trip lands up to ~1e-12 px off an exact
    # edge; allow EDGE_SLACK_PIX so edge pixels of an identical grid count as
    # covered, then clip into the image.
    inside = (
        np.isfinite(u)
        & np.isfinite(v)
        & (u >= -EDGE_SLACK_PIX)
        & (u <= sx - 1 + EDGE_SLACK_PIX)
        & (v >= -EDGE_SLACK_PIX)
        & (v <= sy - 1 + EDGE_SLACK_PIX)
    )
    u = np.where(inside, np.clip(u, 0, sx - 1), 0.0)
    v = np.where(inside, np.clip(v, 0, sy - 1), 0.0)
    x0 = np.minimum(np.floor(u).astype(int), sx - 2) if sx > 1 else np.zeros_like(u, dtype=int)
    y0 = np.minimum(np.floor(v).astype(int), sy - 2) if sy > 1 else np.zeros_like(v, dtype=int)
    # Snap offsets within EDGE_SLACK_PIX of a whole pixel, so round-trip noise
    # does not give a neighbour a ~1e-12 weight (and with it, its mask).
    fx = _snap(u - x0)
    fy = _snap(v - y0)
    good = _usable(item)
    science_in = np.where(good, item.science, 0.0)
    variance_in = None if item.variance is None else np.where(good, item.variance, 0.0)

    science = np.zeros(grid.shape)
    variance = None if variance_in is None else np.zeros(grid.shape)
    valid = inside.copy()
    corners = (
        (0, 0, (1 - fx) * (1 - fy)),
        (1, 0, fx * (1 - fy)),
        (0, 1, (1 - fx) * fy),
        (1, 1, fx * fy),
    )
    for dx, dy, weight in corners:
        xi = np.clip(x0 + dx, 0, sx - 1)
        yi = np.clip(y0 + dy, 0, sy - 1)
        used = weight > 0
        valid &= ~used | good[yi, xi]
        science += weight * science_in[yi, xi]
        if variance is not None:
            variance += weight**2 * variance_in[yi, xi]
    science[~valid] = np.nan
    if variance is not None:
        variance[~valid] = np.nan
    return AlignedImage(science, variance, valid)


def align(
    inputs: list[AlignmentInput], min_overlap_deg2: float = MIN_OVERLAP_DEG2
) -> AlignmentResult:
    """Put every input on the reference grid.

    * One input: status ``single_image``; the reference is returned on its own
      grid, masked by its quality mask, with nothing resampled.
    * No target overlaps the reference on the sky: status ``no_overlap``; the
      targets are returned fully masked and nothing is resampled.
    * Otherwise ``aligned``. A target that does not overlap the reference
      (in a comparison where others do) comes back fully masked.
    """
    grid = select_grid(inputs)
    reference = _native(inputs[0])
    if len(inputs) == 1:
        return AlignmentResult(AlignmentStatus.SINGLE_IMAGE, grid, (reference,), (0.0,))

    ref_fp = footprint_from_wcs(grid.wcs, grid.shape)
    shared = [ref_fp.area_deg2] + [
        overlap(ref_fp, footprint_from_wcs(item.wcs, item.shape)).area_deg2 for item in inputs[1:]
    ]

    def empty(item: AlignmentInput) -> AlignedImage:
        nan = np.full(grid.shape, np.nan)
        return AlignedImage(
            nan, None if item.variance is None else nan.copy(), np.zeros(grid.shape, bool)
        )

    images = [reference]
    for item, area in zip(inputs[1:], shared[1:], strict=True):
        images.append(resample(item, grid) if area > min_overlap_deg2 else empty(item))
    status = (
        AlignmentStatus.ALIGNED
        if any(area > min_overlap_deg2 for area in shared[1:])
        else AlignmentStatus.NO_OVERLAP
    )
    return AlignmentResult(status, grid, tuple(images), tuple(shared))
