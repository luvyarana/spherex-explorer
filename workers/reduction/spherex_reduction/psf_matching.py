"""PSF, background and flux-scale matching before subtraction (tracker task 14).

Input: a reference A and a target B already on one grid (task 13) and
refined (A11). Before B - kA can mean anything, both must show a star the
same way and on the same flux scale:

1. **PSF.** The FWHM of isolated common stars (A11's star list) is measured
   in both images by a 2-D Gaussian fit. If the median FWHMs agree within
   ``PSF_TOLERANCE``, no kernel is applied. Otherwise a pixel kernel K, every
   value free, is fitted by linear least squares so that sharp * K matches
   the broader image on the training stars' stamps (each stamp with its own
   background, each star weighted by 1 / its flux so that every star counts
   the same), normalised to sum 1 and applied to the sharper image. Its
   half-width is 2 sigma of the Gaussian that would bridge the two FWHMs, at
   least 1 pixel (3 x 3). Unlike a Gaussian, it reproduces the blur that
   bilinear resampling gives an undersampled star (task 13) and a lopsided
   PSF. Its variance is convolved with K^2. A pixel becomes unusable when a
   masked pixel lies under kernel values of at least ``KERNEL_WEIGHT_FLOOR``
   of the peak. The kernel, an equivalent Gaussian sigma (its second moment)
   and its noise-correlation factor are recorded.
2. **Scale and background.** The flux scale k (B = k A) is a weighted
   least-squares fit through the origin to aperture fluxes of the training
   stars, with local annulus backgrounds; its uncertainty comes from the
   fit scatter. The background offset c is the median of B - kA over sky
   pixels.
3. **Model error.** SPHEREx stars are about one pixel wide, so two exposures
   that sample a star at different sub-pixel positions cannot be made
   identical by any kernel: resampling loses that information. The leftover
   looks like a small position jitter, so it is modelled the way difference
   imaging models astrometric noise (Zackay, Ofek & Gal-Yam 2016), taken to
   second order so star peaks are covered too: an extra variance
   sigma_m^2 |grad(kA')|^2 + sigma_m^4 ((tr H)^2/4 + |H|^2/2) per pixel, H the
   Hessian of kA' (``model_error_variance``). sigma_m (pixels) is fitted on
   the training stars so that their median reduced chi-square is 1. A jitter
   adds little at a star's peak, where what is left is a share of the peak,
   so a profile error (f x (kA' - median))^2 is added, with f fitted so that
   Z at the training stars' peak pixels has a robust scatter of 1. sigma_m
   may not exceed ``MAX_MODEL_ERROR_PIX`` nor f ``MAX_PROFILE_ERROR``. Task
   16 adds both terms to the difference variance.
4. **Gate.** On the held-out stars, the difference must leave at most
   ``MAX_FLUX_BIAS`` of the star's flux (median) and a median reduced
   chi-square (noise plus model error) of at most ``MAX_RESIDUAL_CHI2`` in a
   7 x 7 box, in every image quadrant with enough held-out stars (one
   sigma_m could otherwise hide a PSF that is wrong in one part), and Z at
   their peak pixels must scatter by at most ``MAX_PEAK_SCATTER``. Stationary
   sources injected into both images with each image's own PSF must
   cancel to within ``MAX_INJECTION_BIAS``. Otherwise subtraction is
   disabled, with a reason.

shortcut: one kernel and one sigma_m for the whole image, while SPHEREx's ePSF
varies across the detector. The sigma_m cap and the quadrant check close the gate on gross
changes; milder ones are absorbed by a larger sigma_m, which lowers the
sensitivity near stars. Fit per ePSF zone (epsf.py) when that cost matters.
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
STAMP_HALF = 5  # 11 x 11 broad-image stamp per training star for the kernel fit
KERNEL_WEIGHT_FLOOR = 0.01  # kernel pixels below this fraction of the peak do not grow masks
MIN_QUADRANT_STARS = 5  # held-out stars a quadrant needs for its own chi-square
MAX_MODEL_ERROR_PIX = 0.40  # sampling loss alone gives <= 0.20 px; a real PSF mismatch >= 0.75
MAX_PROFILE_ERROR = (
    0.25  # sampling loss alone gives <= 0.09; beyond this a star core is unsearchable
)
MAX_PEAK_SCATTER = float(np.sqrt(MAX_RESIDUAL_CHI2))  # held-out peak Z scatter, as the box chi2
N_INJECTIONS = 40
INJECTION_SEED = 14


class MatchReason(StrEnum):
    OPEN = "open"
    TOO_FEW_STARS = "too_few_stars"
    PSF_FIT_FAILED = "psf_fit_failed"
    FLUX_RESIDUAL_TOO_LARGE = "flux_residual_too_large"
    PSF_RESIDUAL_TOO_LARGE = "psf_residual_too_large"
    MODEL_ERROR_TOO_LARGE = "model_error_too_large"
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
    heldout_residual_chi2: float | None  # with the model-error variance included
    model_error_pix: float | None  # sigma_m of the model-error term
    profile_error: float | None  # fraction of the star's own brightness, fitted on its peak
    heldout_peak_scatter: float | None  # robust scatter of Z at held-out star peaks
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
            "max_model_error_pix": MAX_MODEL_ERROR_PIX,
            "max_profile_error": MAX_PROFILE_ERROR,
            "max_peak_scatter": MAX_PEAK_SCATTER,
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
            "model_error_pix": self.model_error_pix,
            "profile_error": self.profile_error,
            "heldout_peak_scatter": self.heldout_peak_scatter,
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


def model_error_variance(model: np.ndarray, sigma_pix: float, fraction: float = 0.0) -> np.ndarray:
    """Variance a random position jitter of sigma_m pixels adds to ``model``.

    Expanding S(x + d) - S(x) to second order with d ~ N(0, sigma^2 I) gives
    sigma^2 |grad S|^2 + sigma^4 ((tr H)^2 / 4 + |H|_F^2 / 2), H the Hessian:
    the gradient covers star edges, the curvature covers star peaks, where
    the gradient is zero. ``fraction`` adds a profile error, (fraction x S)^2
    with S above the median: what is left at star peaks after matching is a
    share of the peak, which a jitter (small at a peak) does not describe.
    Unusable pixels take their nearest usable value first.
    """
    if sigma_pix == 0 and fraction == 0:
        return np.zeros_like(model)
    bad = ~np.isfinite(model)
    if bad.any():  # nearest usable value, so a mask does not blank its neighbours
        _, (iy, ix) = ndimage.distance_transform_edt(bad, return_indices=True)
        model = model[iy, ix]
    gy, gx = np.gradient(model)
    hyy, hyx = np.gradient(gy)
    hxy, hxx = np.gradient(gx)
    trace2 = (hxx + hyy) ** 2
    frob2 = hxx**2 + hyy**2 + hxy**2 + hyx**2
    above = np.clip(model - np.median(model), 0.0, None)
    return (sigma_pix**2 * (gx**2 + gy**2) + sigma_pix**4 * (trace2 / 4 + frob2 / 2)
            + (fraction * above) ** 2)  # fmt: skip


def _box_chi2(diff, var, stars) -> list[float]:
    """Reduced chi-square of the difference in each star's 7 x 7 box."""
    out = []
    for s in stars:
        cut, _, _ = _box(diff, s.x_measured, s.y_measured)
        vcut, _, _ = _box(var, s.x_measured, s.y_measured)
        good = np.isfinite(cut) & np.isfinite(vcut) & (vcut > 0)
        if good.sum() > 1:
            out.append(float(np.sum(cut[good] ** 2 / vcut[good]) / good.sum()))
    return out


def _worst_quadrant_chi2(diff, var, heldout, shape) -> float | None:
    """Largest per-quadrant median chi-square of the held-out stars.

    One sigma_m is fitted for the whole image, so a PSF that is fine in one
    part and wrong in another could hide in an all-image median. Quadrants
    with fewer than ``MIN_QUADRANT_STARS`` held-out stars are skipped; with
    none usable, the all-image median is used.
    """
    ny, nx = shape
    medians = []
    for top in (True, False):
        for left in (True, False):
            here = [
                s
                for s in heldout
                if (s.y_measured < ny / 2) == top and (s.x_measured < nx / 2) == left
            ]
            chi2 = _box_chi2(diff, var, here) if len(here) >= MIN_QUADRANT_STARS else []
            if chi2:
                medians.append(float(np.median(chi2)))
    if medians:
        return max(medians)
    chi2 = _box_chi2(diff, var, heldout)
    return float(np.median(chi2)) if chi2 else None


def _peak_z(diff, var, model, stars) -> np.ndarray:
    """Z of the difference at each star's brightest model pixel (within 1 px of its centre)."""
    out = []
    for s in stars:
        cx, cy = int(round(s.x_measured)), int(round(s.y_measured))
        box = model[cy - 1 : cy + 2, cx - 1 : cx + 2]
        if box.shape != (3, 3) or not np.isfinite(box).all():
            continue
        j, i = np.unravel_index(np.argmax(box), box.shape)
        y, x = cy - 1 + j, cx - 1 + i
        if np.isfinite(diff[y, x]) and np.isfinite(var[y, x]) and var[y, x] > 0:
            out.append(diff[y, x] / np.sqrt(var[y, x]))
    return np.array(out)


def _bisect(excess, hi: float) -> float:
    """Smallest x in [0, hi] with excess(x) <= 1 (hi when even hi is not enough)."""
    if excess(0.0) <= 1.0:
        return 0.0
    if excess(hi) > 1.0:
        return hi
    lo = 0.0
    for _ in range(30):
        mid = 0.5 * (lo + hi)
        lo, hi = (mid, hi) if excess(mid) > 1.0 else (lo, mid)
    return hi


def _fit_model_error(diff, var, model, training) -> tuple[float, float] | None:
    """(sigma_m, profile fraction) for the training stars.

    sigma_m brings their median box chi2 to 1 (the box is mostly star wings);
    the fraction then brings the scatter of Z at their peak pixels
    (1.4826 x MAD) to 1, since Task 17 looks for changes there too.
    """

    def box(sig):
        return np.median(
            _box_chi2(diff, var + model_error_variance(model, sig), training) or [np.nan]
        )

    def peak(sig, frac):
        z = _peak_z(diff, var + model_error_variance(model, sig, frac), model, training)
        return (1.4826 * np.median(np.abs(z - np.median(z)))) ** 2 if z.size >= 3 else 0.0

    if not np.isfinite(box(0.0)):
        return None
    sigma = _bisect(box, 1.0)  # pixels; beyond the cap the gate closes anyway
    return sigma, _bisect(lambda f: peak(sigma, f), 1.0)


def _fit_pixel_kernel(sharp: AlignedImage, broad: AlignedImage, xy, h: int) -> np.ndarray | None:
    """Pixel kernel K, sum 1, with ndimage.convolve(sharp, K) ~ broad on the star stamps."""
    r = STAMP_HALF
    n = 2 * h + 1
    ny, nx = sharp.science.shape
    rows, rhs, weights, star_of_row = [], [], [], []
    for x, y in xy:
        cx, cy = int(round(x)), int(round(y))
        if not (r + h <= cx < nx - r - h and r + h <= cy < ny - r - h):
            continue
        outer = np.s_[cy - r - h : cy + r + h + 1, cx - r - h : cx + r + h + 1]
        inner = np.s_[cy - r : cy + r + 1, cx - r : cx + r + 1]
        big = np.where(sharp.valid[outer], sharp.science[outer], np.nan)
        b = np.where(broad.valid[inner], broad.science[inner], np.nan).ravel()
        # every star counts the same: weight 1 / its flux, so a few bright stars
        # (each at its own sub-pixel position) do not set the kernel for all
        flux = np.nansum(b) - b.size * np.nanmedian(b)
        if not (np.isfinite(flux) and flux > 0):
            continue
        w = np.full(b.size, 1 / flux)
        # convolve flips: output[y, x] = sum K[j, i] * sharp[y + h - j, x + h - i]
        design = np.stack([big[2 * h - j : 2 * h - j + 2 * r + 1,
                               2 * h - i : 2 * h - i + 2 * r + 1].ravel()
                           for j in range(n) for i in range(n)], axis=1)  # fmt: skip
        # drop only the pixels a masked or bad value touches, not the whole star
        use = np.isfinite(design).all(axis=1) & np.isfinite(b) & np.isfinite(w) & (w > 0)
        if use.sum() < b.size // 2:
            continue
        rows.append(design[use])
        rhs.append(b[use])
        weights.append(w[use])
        star_of_row.append(np.full(use.sum(), len(rows) - 1))
    if len(rows) < 3:
        return None
    design = np.concatenate(rows)
    stars = np.concatenate(star_of_row)
    background = np.zeros((design.shape[0], len(rows)))
    background[np.arange(design.shape[0]), stars] = 1.0  # each stamp its own sky level
    design = np.concatenate([design, background], axis=1)
    w = np.concatenate(weights)
    coef, *_ = np.linalg.lstsq(design * w[:, None], np.concatenate(rhs) * w, rcond=None)
    k = coef[: n * n].reshape(n, n)
    total = k.sum()
    return k / total if np.isfinite(total) and total > 0 else None


def _moment_sigma(k: np.ndarray) -> float:
    """Equivalent Gaussian sigma of a kernel: sqrt(second moment / 2), about its centroid."""
    h = k.shape[0] // 2
    yy, xx = np.mgrid[-h : h + 1, -h : h + 1]
    mx, my = np.sum(k * xx), np.sum(k * yy)
    m2 = np.sum(k * ((xx - mx) ** 2 + (yy - my) ** 2))
    return float(np.sqrt(max(m2, 0.0) / 2))


def _convolve(image: AlignedImage, kernel: np.ndarray) -> AlignedImage:
    valid = image.valid & np.isfinite(image.science)
    science = ndimage.convolve(np.where(valid, image.science, 0.0), kernel, mode="constant")
    variance = None
    if image.variance is not None:
        variance = ndimage.convolve(
            np.where(valid, image.variance, 0.0), kernel**2, mode="constant"
        )
    # a pixel is usable only if every pixel under real kernel weight was
    footprint = np.abs(kernel) >= KERNEL_WEIGHT_FLOOR * np.abs(kernel).max()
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
        target_is_sharp = fwhm_b < fwhm_a
        sharp, broad = (b, a) if target_is_sharp else (a, b)
        # half-width 2 sigma of the Gaussian bridging the two FWHMs, at least 3 x 3
        sigma = np.sqrt(abs(fwhm_a**2 - fwhm_b**2)) / FWHM_PER_SIGMA
        half = max(1, int(np.ceil(2 * sigma)))
        k = _fit_pixel_kernel(sharp, broad, [(s.x_ref, s.y_ref) for s in stars if not s.held_out],
                              half)  # fmt: skip
        if k is None:
            return MatchKernel(None, 0.0, None, 1.0), a, b, None, None, None
        kernel = MatchKernel("target" if target_is_sharp else "reference", _moment_sigma(k), k,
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
                        heldout_residual_chi2=None, model_error_pix=None,
                        profile_error=None, heldout_peak_scatter=None,
                        injection_bias=None)  # fmt: skip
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
    bias = []
    for s in heldout:
        star = _aperture(mb.science, s.x_measured, s.y_measured, radius)
        left = _aperture(diff, s.x_measured, s.y_measured, radius)
        if np.isfinite(star) and star > 0 and np.isfinite(left):
            bias.append(left / star)
    model_error = profile_error = residual_chi2 = peak_scatter = None
    if var is not None:
        model = scale * ma.science
        fitted = _fit_model_error(diff, var, model, training)
        if fitted is not None:
            model_error, profile_error = fitted
            total = var + model_error_variance(model, model_error, profile_error)
            residual_chi2 = _worst_quadrant_chi2(diff, total, heldout, diff.shape)
            z = _peak_z(diff, total, model, heldout)
            if z.size >= 3:
                peak_scatter = float(1.4826 * np.median(np.abs(z - np.median(z))))
    flux_bias = float(np.median(bias)) if bias else None
    found.update(heldout_flux_bias=flux_bias, heldout_residual_chi2=residual_chi2,
                 model_error_pix=model_error, profile_error=profile_error,
                 heldout_peak_scatter=peak_scatter)  # fmt: skip

    # stationary injections: the same source in both images, each with its own PSF
    injection_bias = _injection_bias(grid, reference, target, stars, fwhm_a, fwhm_b, scale)
    found.update(injection_bias=injection_bias)

    if flux_bias is None or abs(flux_bias) > MAX_FLUX_BIAS:
        return closed(MatchReason.FLUX_RESIDUAL_TOO_LARGE, **found)
    if model_error is not None and (
        model_error > MAX_MODEL_ERROR_PIX or profile_error > MAX_PROFILE_ERROR
    ):
        return closed(MatchReason.MODEL_ERROR_TOO_LARGE, **found)
    if residual_chi2 is not None and residual_chi2 > MAX_RESIDUAL_CHI2:
        return closed(MatchReason.PSF_RESIDUAL_TOO_LARGE, **found)
    if peak_scatter is not None and peak_scatter > MAX_PEAK_SCATTER:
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
