"""Difference-image variance and its blank-sky qualification (tracker task 16).

Task 15 forms D = B - kA - c from matched inputs and releases no
significance. This module:

1. **Propagates the variance** pixel by pixel:
   var(D) = var(B') + k^2 var(A') + (A' - sky)^2 sigma_k^2 + model error,
   where A' and B' are the matched images (their variances already carry the
   PSF-matching kernel, convolved with K^2), sigma_k is the flux-scale
   uncertainty and the model error is task 14's position jitter sigma_m and
   profile error f (``model_error_variance``): the sub-pixel sampling
   mismatch of undersampled stars, at star edges and peaks. The error of
   the background offset c (a median over ~10^5 pixels) is negligible and left
   out.
2. **Qualifies it on blank sky.** Pixels away from any source in either input
   (found in 3 x 3 box averages, so a pixel's own noise does not decide) give
   Z = D / sqrt(var(D)). The variance is accepted only if
   |median Z| <= MAX_MEDIAN_Z (the Task 13 criterion) and the robust scatter
   of Z lies within SCATTER_RANGE. Aperture sums on blank sky are measured too:
   the kernel correlates neighbouring pixels, so a sum over an aperture
   scatters more than independent pixels predict. That ratio is recorded for
   photometry on the difference; it is not gated.
3. **Releases significance** (Z per pixel) only through a passed
   qualification, and writes the ``difference_fits`` artifact with its
   variance, mask and provenance.

All limits are provisional.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

import numpy as np
from astropy.io import fits
from scipy import ndimage

from .difference import DifferenceImage
from .psf_matching import model_error_variance

MAX_MEDIAN_Z = 0.10  # agreed in the Task 13 findings
SCATTER_RANGE = (0.8, 1.25)  # robust scatter of blank-sky Z
SOURCE_SNR = 5.0  # a 3 x 3 box average above this is treated as a source
SOURCE_GROW_PIX = 3  # and so are its neighbours within this distance
MIN_BLANK_PIXELS = 1000
N_APERTURES = 200
APERTURE_SEED = 16
ROBUST = 1.4826  # median absolute deviation to sigma for a Gaussian


class NoiseReason(StrEnum):
    OPEN = "open"
    TOO_LITTLE_BLANK_SKY = "too_little_blank_sky"
    OFFSET_TOO_LARGE = "offset_too_large"
    SCATTER_OUT_OF_RANGE = "scatter_out_of_range"


class SignificanceRefused(RuntimeError):
    """The difference variance did not qualify; ``reason`` says why."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class NoiseQualification:
    open: bool
    reason: NoiseReason
    blank_pixels: int
    median_z: float | None
    scatter_z: float | None  # robust standard deviation of blank-sky Z
    aperture_radius_pix: float
    apertures: int
    aperture_scatter_z: float | None  # same for aperture sums: > 1 means correlated noise
    limits: dict = field(
        default_factory=lambda: {
            "max_median_z": MAX_MEDIAN_Z,
            "scatter_range": list(SCATTER_RANGE),
            "source_snr": SOURCE_SNR,
            "min_blank_pixels": MIN_BLANK_PIXELS,
        }
    )


@dataclass(frozen=True)
class QualifiedDifference:
    difference: DifferenceImage
    variance: np.ndarray  # var(D), NaN where D is
    blank: np.ndarray  # pixels used for the qualification
    qualification: NoiseQualification

    def significance(self) -> np.ndarray:
        """Z = D / sqrt(var(D)) per pixel; refused unless the variance qualified."""
        if not self.qualification.open:
            raise SignificanceRefused(f"noise:{self.qualification.reason}")
        return self.difference.science / np.sqrt(self.variance)


def difference_variance(d: DifferenceImage) -> np.ndarray:
    """var(B') + k^2 var(A') + (A' - sky)^2 sigma_k^2 + model error, NaN outside valid pixels.

    c is fitted after k as the median of B' - kA', so an error in k moves c
    too and the sky level cancels: only light above the sky carries k's error.
    """
    a, b = d.reference, d.target
    above_sky = a.science - np.nanmedian(a.science[d.valid])
    var = b.variance + d.scale**2 * a.variance + (above_sky * d.scale_uncertainty) ** 2
    m = d.match
    var = var + model_error_variance(
        d.scale * a.science, m.get("model_error_pix") or 0.0, m.get("profile_error") or 0.0
    )
    return np.where(d.valid & np.isfinite(var) & (var > 0), var, np.nan)


def _blank_sky(d: DifferenceImage, variance: np.ndarray) -> np.ndarray:
    """Valid pixels away from any source in either matched input.

    Sources are found in 3 x 3 box averages: a real source spans several
    pixels, while one pixel's own noise peak moves the box by only a third.
    Cutting on single pixels would drop the difference's own noise peaks and
    make the blank-sky tails look lighter than they are (task 17).
    """
    sources = np.zeros(d.valid.shape, dtype=bool)
    for img in (d.reference, d.target):
        ok = d.valid & np.isfinite(img.science) & np.isfinite(img.variance)
        excess = np.where(ok, img.science - np.nanmedian(img.science[ok]), 0.0)
        count = ndimage.uniform_filter(ok.astype(float), 3)
        with np.errstate(invalid="ignore", divide="ignore"):
            mean = ndimage.uniform_filter(excess, 3) / count
            mean_sigma = np.sqrt(ndimage.uniform_filter(np.where(ok, img.variance, 0.0), 3)
                                 / count / (9 * count))  # fmt: skip
            snr = np.abs(mean) / mean_sigma
        sources |= np.nan_to_num(snr, nan=0.0) > SOURCE_SNR
    grow = SOURCE_GROW_PIX
    disk = np.hypot(*np.mgrid[-grow : grow + 1, -grow : grow + 1]) <= grow
    sources = ndimage.binary_dilation(sources, structure=disk)
    return d.valid & ~sources & np.isfinite(variance)


def _robust(z: np.ndarray) -> tuple[float, float]:
    median = float(np.median(z))
    return median, float(ROBUST * np.median(np.abs(z - median)))


def _aperture_scatter(d, variance, blank, radius) -> tuple[int, float | None]:
    """Robust scatter of aperture-sum Z over fully blank apertures."""
    r = int(np.ceil(radius))
    yy, xx = np.mgrid[-r : r + 1, -r : r + 1]
    disk = np.hypot(xx, yy) <= radius
    fully_blank = ndimage.binary_erosion(blank, structure=disk, border_value=0)
    ys, xs = np.nonzero(fully_blank)
    if len(ys) == 0:
        return 0, None
    rng = np.random.default_rng(APERTURE_SEED)
    z, taken = [], np.zeros(blank.shape, dtype=bool)
    for i in rng.permutation(len(ys)):
        y, x = ys[i], xs[i]
        box = (slice(y - r, y + r + 1), slice(x - r, x + r + 1))
        if taken[box][disk].any():
            continue  # apertures must not overlap, or their sums are correlated
        taken[box] |= disk
        z.append(d.science[box][disk].sum() / np.sqrt(variance[box][disk].sum()))
        if len(z) == N_APERTURES:
            break
    if len(z) < 20:
        return len(z), None
    return len(z), _robust(np.array(z))[1]


def qualify(d: DifferenceImage, *, aperture_radius_pix: float | None = None) -> QualifiedDifference:
    """Propagate the difference variance and check it on blank sky."""
    variance = difference_variance(d)
    blank = _blank_sky(d, variance)
    if aperture_radius_pix is None:  # the Task 14 photometry aperture
        fwhm = [d.match.get("fwhm_reference_pix"), d.match.get("fwhm_target_pix")]
        aperture_radius_pix = 1.5 * max((f for f in fwhm if f), default=2.0)
    n = int(blank.sum())
    if n < MIN_BLANK_PIXELS:
        q = NoiseQualification(False, NoiseReason.TOO_LITTLE_BLANK_SKY, n, None, None,
                               aperture_radius_pix, 0, None)  # fmt: skip
        return QualifiedDifference(d, variance, blank, q)
    median, scatter = _robust(d.science[blank] / np.sqrt(variance[blank]))
    apertures, aperture_scatter = _aperture_scatter(d, variance, blank, aperture_radius_pix)
    if abs(median) > MAX_MEDIAN_Z:
        reason = NoiseReason.OFFSET_TOO_LARGE
    elif not SCATTER_RANGE[0] <= scatter <= SCATTER_RANGE[1]:
        reason = NoiseReason.SCATTER_OUT_OF_RANGE
    else:
        reason = NoiseReason.OPEN
    q = NoiseQualification(reason is NoiseReason.OPEN, reason, n, median, scatter,
                           aperture_radius_pix, apertures, aperture_scatter)  # fmt: skip
    return QualifiedDifference(d, variance, blank, q)


def write_difference_fits(qd: QualifiedDifference, path: str | Path, *, wcs=None) -> Path:
    """Write the ``difference_fits`` artifact: D, var(D), the valid mask, provenance.

    It is written whether or not the variance qualified; the header says which,
    so the file never stands in for a significance map.
    """
    d, q = qd.difference, qd.qualification
    # relax keeps the SIP distortion, which a plain WCS header drops
    header = wcs.to_header(relax=True) if wcs is not None else fits.Header()
    # long string values (64-character grid ID, archive IDs) carry no comment, to fit a card
    for key, value, comment in (
        ("GRID_ID", d.grid_id, ""),
        ("REF_ID", d.archive_ids[0], ""),
        ("TGT_ID", d.archive_ids[1], ""),
        ("SIGNCONV", d.sign_convention[:68], ""),
        ("SCALE_K", d.scale, "flux scale k"),
        ("SCALE_SE", d.scale_uncertainty, "uncertainty of k"),
        ("BKG_C", d.background_offset, "background offset c"),
        ("NOISE_OK", q.open, "variance qualified on blank sky (task 16)"),
        ("NOISEWHY", str(q.reason), "qualification reason"),
        ("Z_MEDIAN", np.nan if q.median_z is None else q.median_z, "blank-sky median Z"),
        ("Z_SCATT", np.nan if q.scatter_z is None else q.scatter_z, "blank-sky robust scatter Z"),
        ("APZ_SCAT", np.nan if q.aperture_scatter_z is None else q.aperture_scatter_z,
         "aperture-sum scatter of Z"),
    ):  # fmt: skip
        header[key] = (value, comment)
    hdus = fits.HDUList([
        fits.PrimaryHDU(),
        fits.ImageHDU(d.science.astype(np.float32), header=header, name="DIFF"),
        fits.ImageHDU(qd.variance.astype(np.float32), name="VARIANCE"),
        fits.ImageHDU(d.valid.astype(np.uint8), name="VALID"),
    ])  # fmt: skip
    path = Path(path)
    hdus.writeto(path, overwrite=False)
    return path
