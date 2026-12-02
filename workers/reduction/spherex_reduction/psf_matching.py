"""PSF, background and flux-scale matching before subtraction (tracker task 14).

Input: a reference A and a target B already on one grid (task 13) and
refined (A11). Before B - kA can mean anything, both must show a star the
same way and on the same flux scale:

1. **PSF.** The FWHM of isolated common stars (A11's star list) is measured
   in both images by a 2-D Gaussian fit. If the median FWHMs agree within
   ``PSF_TOLERANCE``, no kernel is applied. Otherwise the sharper image is
   convolved with a Gaussian of sigma sqrt(sigma_broad^2 - sigma_sharp^2), so
   both reach the broader PSF. Its variance is convolved with the squared
   kernel, and any pixel whose kernel footprint touches a masked pixel is
   masked. The kernel and its noise-correlation factor are recorded.
2. **Scale and background.** The flux scale k (B = k A) is a weighted
   least-squares fit through the origin to aperture fluxes of the training
   stars, with local annulus backgrounds; its uncertainty comes from the
   fit scatter. The background offset c is the median of B - kA over sky
   pixels.
3. **Gate.** On the held-out stars, the difference must leave at most
   ``MAX_FLUX_BIAS`` of the star's flux (median) and a median reduced
   chi-square of at most ``MAX_RESIDUAL_CHI2`` in a 7 x 7 box. Stationary
   sources injected into both images with each image's own PSF must
   cancel to within ``MAX_INJECTION_BIAS``. Otherwise subtraction is
   disabled, with a reason.

shortcut: the PSF is modelled as a circular Gaussian, while SPHEREx's
embedded ePSF varies across the detector; use the ePSF zones (epsf.py) when
held-out residuals on real matched pairs show the Gaussian is not enough.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

import numpy as np
from astropy.modeling import fitting, models
from scipy import ndimage

from .alignment import AlignedImage, AlignmentInput, Grid
from .residual_alignment import BOX, StarResidual, measure_star_residuals

FWHM_PER_SIGMA = 2.0 * np.sqrt(2.0 * np.log(2.0))
#: provisional limits, to agree with Sainy (as A11 and Task 19)
PSF_TOLERANCE = 0.05  # relative FWHM difference treated as compatible
MAX_FLUX_BIAS = 0.02  # median held-out residual flux / star flux
MAX_RESIDUAL_CHI2 = 3.0  # median held-out reduced chi-square in the star box
MAX_INJECTION_BIAS = 0.02  # median injected residual flux / injected flux
MIN_HELDOUT_STARS = 10
N_INJECTIONS = 40
INJECTION_SEED = 14


class MatchReason(StrEnum):
    OPEN = "open"
    TOO_FEW_STARS = "too_few_stars"
    PSF_FIT_FAILED = "psf_fit_failed"
    FLUX_RESIDUAL_TOO_LARGE = "flux_residual_too_large"
    PSF_RESIDUAL_TOO_LARGE = "psf_residual_too_large"
    INJECTION_BIAS_TOO_LARGE = "injection_bias_too_large"


@dataclass(frozen=True)
class MatchKernel:
    applied_to: str | None  # "reference", "target", or None when the PSFs already agree
    sigma_pix: float  # 0 when not applied
    array: np.ndarray | None
    noise_factor: float  # sqrt(sum(K^2)): pixel noise after convolution, per unit noise before


@dataclass(frozen=True)
class MatchResult:
    open: bool
    reason: MatchReason
    fwhm_reference_pix: float | None
    fwhm_target_pix: float | None
    kernel: MatchKernel
    scale: float | None  # k in B = k A
    scale_uncertainty: float | None
    background_offset: float | None  # c, science units
    heldout_flux_bias: float | None
    heldout_residual_chi2: float | None
    injection_bias: float | None
    n_training: int
    n_heldout: int
    reference: AlignedImage | None = None  # matched images, for Tasks 15 and 16
    target: AlignedImage | None = None
    limits: dict = field(
        default_factory=lambda: {
            "psf_tolerance": PSF_TOLERANCE,
            "max_flux_bias": MAX_FLUX_BIAS,
            "max_residual_chi2": MAX_RESIDUAL_CHI2,
            "max_injection_bias": MAX_INJECTION_BIAS,
            "min_heldout_stars": MIN_HELDOUT_STARS,
        }
    )

    def diagnostics(self) -> dict:
        """What to record with the comparison (no image arrays)."""
        return {
            "open": self.open,
            "reason": str(self.reason),
            "fwhm_reference_pix": self.fwhm_reference_pix,
            "fwhm_target_pix": self.fwhm_target_pix,
            "kernel": {
                "applied_to": self.kernel.applied_to,
                "sigma_pix": self.kernel.sigma_pix,
                "noise_factor": self.kernel.noise_factor,
            },
            "scale": self.scale,
            "scale_uncertainty": self.scale_uncertainty,
            "background_offset": self.background_offset,
            "heldout_flux_bias": self.heldout_flux_bias,
            "heldout_residual_chi2": self.heldout_residual_chi2,
            "injection_bias": self.injection_bias,
            "n_training": self.n_training,
            "n_heldout": self.n_heldout,
            "limits": dict(self.limits),
        }


def _box(image: np.ndarray, x: float, y: float) -> tuple[np.ndarray, int, int]:
    half = BOX // 2
    cx, cy = int(round(x)), int(round(y))
    return image[cy - half : cy + half + 1, cx - half : cx + half + 1], cx - half, cy - half


def _fwhm(image: np.ndarray, x: float, y: float) -> float | None:
    """FWHM (pixels) of a 2-D Gaussian fitted to the star box, or None."""
    cut, x0, y0 = _box(image, x, y)
    if cut.shape != (BOX, BOX) or not np.isfinite(cut).all():
        return None
    data = cut - np.median(np.concatenate([cut[0], cut[-1], cut[1:-1, 0], cut[1:-1, -1]]))
    yy, xx = np.mgrid[:BOX, :BOX]
    guess = models.Gaussian2D(data.max(), x - x0, y - y0, 1.0, 1.0)
    fit = fitting.LevMarLSQFitter()(guess, xx, yy, data)
    sx, sy = abs(fit.x_stddev.value), abs(fit.y_stddev.value)
    fwhm = FWHM_PER_SIGMA * np.sqrt(sx * sy)
    return float(fwhm) if np.isfinite(fwhm) and 0.3 < fwhm < BOX else None


def _gaussian_kernel(sigma: float) -> np.ndarray:
    radius = max(1, int(np.ceil(4 * sigma)))
    yy, xx = np.mgrid[-radius : radius + 1, -radius : radius + 1]
    k = np.exp(-(xx**2 + yy**2) / (2 * sigma**2))
    return k / k.sum()


def _convolve(image: AlignedImage, kernel: np.ndarray) -> AlignedImage:
    valid = image.valid & np.isfinite(image.science)
    science = ndimage.convolve(np.where(valid, image.science, 0.0), kernel, mode="constant")
    variance = None
    if image.variance is not None:
        variance = ndimage.convolve(
            np.where(valid, image.variance, 0.0), kernel**2, mode="constant"
        )
    # a pixel is usable only if its whole kernel footprint was
    footprint = kernel > 0
    still = ~ndimage.binary_dilation(~valid, structure=footprint, border_value=1)
    science = np.where(still, science, np.nan)
    if variance is not None:
        variance = np.where(still, variance, np.nan)
    return AlignedImage(science, variance, still)


def _aperture(image: np.ndarray, x: float, y: float, radius: float) -> float:
    """Aperture sum minus the median of an annulus (radius*2 to radius*3)."""
    r_out = int(np.ceil(3 * radius)) + 1
    cx, cy = int(round(x)), int(round(y))
    ny, nx = image.shape
    y0, y1, x0, x1 = (
        max(cy - r_out, 0),
        min(cy + r_out + 1, ny),
        max(cx - r_out, 0),
        min(cx + r_out + 1, nx),
    )
    yy, xx = np.mgrid[y0:y1, x0:x1]
    cut = image[y0:y1, x0:x1]
    d = np.hypot(xx - x, yy - y)
    ring = (d >= 2 * radius) & (d <= 3 * radius) & np.isfinite(cut)
    inside = d <= radius
    if not ring.any() or not np.isfinite(cut[inside]).all():
        return np.nan
    return float(np.sum(cut[inside] - np.median(cut[ring])))


def _stars_on_grid(grid: Grid, a: AlignedImage, b: AlignedImage) -> list[StarResidual]:
    as_input = lambda img: AlignmentInput(img.science, grid.wcs, img.variance, img.valid)  # noqa: E731
    return measure_star_residuals(as_input(a), as_input(b))


def _inject(image: AlignedImage, xy: np.ndarray, flux: float, fwhm: float) -> AlignedImage:
    science = image.science.copy()
    sigma = fwhm / FWHM_PER_SIGMA
    ny, nx = science.shape
    r = int(np.ceil(5 * sigma)) + 1
    for x, y in xy:
        cx, cy = int(round(x)), int(round(y))
        y0, y1, x0, x1 = max(cy - r, 0), min(cy + r + 1, ny), max(cx - r, 0), min(cx + r + 1, nx)
        yy, xx = np.mgrid[y0:y1, x0:x1]  # the stamp only, not the whole image
        g = np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * sigma**2))
        science[y0:y1, x0:x1] += flux * g / (2 * np.pi * sigma**2)
    return AlignedImage(science, image.variance, image.valid)


def _match(grid, a, b, stars, fwhm_a, fwhm_b):
    """Kernel, scale, background and difference for one pair of images."""
    if abs(fwhm_a - fwhm_b) / max(fwhm_a, fwhm_b) <= PSF_TOLERANCE:
        kernel = MatchKernel(None, 0.0, None, 1.0)
        ma, mb = a, b
    else:
        sharp, broad = sorted((fwhm_a, fwhm_b))
        sigma = float(np.sqrt(broad**2 - sharp**2) / FWHM_PER_SIGMA)
        k = _gaussian_kernel(sigma)
        target_is_sharp = fwhm_b < fwhm_a
        kernel = MatchKernel("target" if target_is_sharp else "reference", sigma, k,
                             float(np.sqrt(np.sum(k**2))))  # fmt: skip
        ma, mb = (a, _convolve(b, k)) if target_is_sharp else (_convolve(a, k), b)
    radius = 1.5 * max(fwhm_a, fwhm_b)
    training = [s for s in stars if not s.held_out]
    fa = np.array([_aperture(ma.science, s.x_ref, s.y_ref, radius) for s in training])
    fb = np.array([_aperture(mb.science, s.x_measured, s.y_measured, radius) for s in training])
    ok = np.isfinite(fa) & np.isfinite(fb) & (fa > 0)
    fa, fb = fa[ok], fb[ok]
    if len(fa) < 3:
        return kernel, ma, mb, None, None, None
    scale = float(np.sum(fa * fb) / np.sum(fa * fa))
    for _ in range(2):  # one robust pass: drop 3-sigma outliers
        resid = fb - scale * fa
        keep = np.abs(resid) <= 3 * 1.4826 * np.median(np.abs(resid - np.median(resid))) + 1e-300
        if keep.sum() >= 3:
            scale = float(np.sum(fa[keep] * fb[keep]) / np.sum(fa[keep] ** 2))
    resid = fb - scale * fa
    scale_err = float(np.sqrt(np.sum(resid**2) / max(len(fa) - 1, 1) / np.sum(fa**2)))
    sky = ma.valid & mb.valid
    offset = float(np.nanmedian((mb.science - scale * ma.science)[sky]))
    return kernel, ma, mb, scale, scale_err, offset


def match_psf_and_scale(grid: Grid, reference: AlignedImage, target: AlignedImage) -> MatchResult:
    """Match target to reference (or the reverse) and decide whether subtraction may run."""
    stars = _stars_on_grid(grid, reference, target)
    training = [s for s in stars if not s.held_out]
    heldout = [s for s in stars if s.held_out]
    nt, nh = len(training), len(heldout)

    def closed(reason, **values):
        defaults = dict(fwhm_reference_pix=None, fwhm_target_pix=None,
                        kernel=MatchKernel(None, 0.0, None, 1.0), scale=None,
                        scale_uncertainty=None, background_offset=None, heldout_flux_bias=None,
                        heldout_residual_chi2=None, injection_bias=None)  # fmt: skip
        defaults.update(values)
        return MatchResult(False, reason, n_training=nt, n_heldout=nh, **defaults)

    if nh < MIN_HELDOUT_STARS or nt < 3:
        return closed(MatchReason.TOO_FEW_STARS)
    widths_a = [_fwhm(reference.science, s.x_ref, s.y_ref) for s in training]
    widths_b = [_fwhm(target.science, s.x_measured, s.y_measured) for s in training]
    pairs = [(wa, wb) for wa, wb in zip(widths_a, widths_b, strict=True) if wa and wb]
    if len(pairs) < 3:
        return closed(MatchReason.PSF_FIT_FAILED)
    fwhm_a = float(np.median([p[0] for p in pairs]))
    fwhm_b = float(np.median([p[1] for p in pairs]))

    kernel, ma, mb, scale, scale_err, offset = _match(
        grid, reference, target, stars, fwhm_a, fwhm_b
    )
    found = dict(fwhm_reference_pix=fwhm_a, fwhm_target_pix=fwhm_b, kernel=kernel)
    if scale is None:
        return closed(MatchReason.TOO_FEW_STARS, **found)
    found.update(scale=scale, scale_uncertainty=scale_err, background_offset=offset)

    # held-out stars: what the difference leaves behind
    diff = mb.science - scale * ma.science - offset
    var = None
    if ma.variance is not None and mb.variance is not None:
        var = mb.variance + scale**2 * ma.variance
    radius = 1.5 * max(fwhm_a, fwhm_b)
    bias, chi2 = [], []
    for s in heldout:
        star = _aperture(mb.science, s.x_measured, s.y_measured, radius)
        left = _aperture(diff, s.x_measured, s.y_measured, radius)
        if np.isfinite(star) and star > 0 and np.isfinite(left):
            bias.append(left / star)
        if var is not None:
            cut, _, _ = _box(diff, s.x_measured, s.y_measured)
            vcut, _, _ = _box(var, s.x_measured, s.y_measured)
            good = np.isfinite(cut) & np.isfinite(vcut) & (vcut > 0)
            if good.sum() > 1:
                chi2.append(float(np.sum(cut[good] ** 2 / vcut[good]) / good.sum()))
    flux_bias = float(np.median(bias)) if bias else None
    residual_chi2 = float(np.median(chi2)) if chi2 else None
    found.update(heldout_flux_bias=flux_bias, heldout_residual_chi2=residual_chi2)

    # stationary injections: the same source in both images, each with its own PSF
    injection_bias = _injection_bias(grid, reference, target, stars, fwhm_a, fwhm_b, scale)
    found.update(injection_bias=injection_bias)

    if flux_bias is None or abs(flux_bias) > MAX_FLUX_BIAS:
        return closed(MatchReason.FLUX_RESIDUAL_TOO_LARGE, **found)
    if residual_chi2 is not None and residual_chi2 > MAX_RESIDUAL_CHI2:
        return closed(MatchReason.PSF_RESIDUAL_TOO_LARGE, **found)
    if injection_bias is None or abs(injection_bias) > MAX_INJECTION_BIAS:
        return closed(MatchReason.INJECTION_BIAS_TOO_LARGE, **found)
    return MatchResult(True, MatchReason.OPEN, n_training=nt, n_heldout=nh, reference=ma,
                       target=mb, **found)  # fmt: skip


def _injection_bias(grid, reference, target, stars, fwhm_a, fwhm_b, scale) -> float | None:
    """Median residual / injected flux for stationary sources added to both images."""
    rng = np.random.default_rng(INJECTION_SEED)
    both = reference.valid & target.valid
    ny, nx = both.shape
    radius = 1.5 * max(fwhm_a, fwhm_b)
    # a site keeps stars out of its aperture and background ring (3 radii); its aperture
    # must be fully usable and the ring at least half usable, as the photometry needs
    clear = int(np.ceil(3 * radius)) + 2
    ap = int(np.ceil(radius))
    taken = np.array([(s.x_ref, s.y_ref) for s in stars]).reshape(-1, 2)
    spots = []
    for _ in range(N_INJECTIONS * 100):
        if len(spots) == N_INJECTIONS:
            break
        x, y = rng.uniform(clear, nx - clear - 1), rng.uniform(clear, ny - clear - 1)
        cx, cy = int(round(x)), int(round(y))
        if not both[cy - ap : cy + ap + 1, cx - ap : cx + ap + 1].all():
            continue
        if both[cy - clear : cy + clear + 1, cx - clear : cx + clear + 1].mean() < 0.5:
            continue
        if len(taken) and np.hypot(*(taken - (x, y)).T).min() <= clear:
            continue
        if any(np.hypot(x - sx, y - sy) <= 2 * clear for sx, sy in spots):
            continue
        spots.append((x, y))
    if len(spots) < 5:
        return None
    training = [s for s in stars if not s.held_out]
    flux_a = np.nanmedian(
        [_aperture(reference.science, s.x_ref, s.y_ref, radius) for s in training]
    )
    if not np.isfinite(flux_a) or flux_a <= 0:
        return None
    spots = np.array(spots)
    ia = _inject(reference, spots, flux_a, fwhm_a)
    ib = _inject(target, spots, scale * flux_a, fwhm_b)
    _, ma, mb, k, _, c = _match(grid, ia, ib, stars, fwhm_a, fwhm_b)
    if k is None:
        return None
    diff = mb.science - k * ma.science - c
    left = [_aperture(diff, x, y, radius) for x, y in spots]
    left = [v for v in left if np.isfinite(v)]
    return float(np.median(left) / (k * flux_a)) if left else None
