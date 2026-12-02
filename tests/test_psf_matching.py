"""Tests for PSF, background and flux-scale matching (task 14).

A reference and a target on one grid hold the same isolated stars with
Gaussian PSFs of known widths, a known flux scale and a background offset.
Matching must recover the kernel, scale and offset, and the held-out stars
and stationary injections must cancel. The fitted pixel kernel must reach a
lopsided PSF. Undersampled stars resampled by a sub-pixel shift (the real
SPHEREx case) leave a residual no kernel removes; the model-error term must
absorb it with a small jitter. A PSF that changes across the image, which no
single kernel reaches, needs a jitter beyond the cap and must close the gate.
"""

import json

import numpy as np
import pytest
from astropy.wcs import WCS
from scipy import ndimage
from scipy.special import erf

from spherex_reduction.alignment import AlignedImage, Grid
from spherex_reduction.psf_matching import (
    FWHM_PER_SIGMA,
    KERNEL_WEIGHT_FLOOR,
    MAX_FLUX_BIAS,
    MAX_INJECTION_BIAS,
    MAX_MODEL_ERROR_PIX,
    MatchReason,
    _convolve,
    match_psf_and_scale,
)

N = 320
NOISE = 0.01
FLUX = 5.0


def grid():
    w = WCS(naxis=2)
    w.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    w.wcs.crval = [150.0, 30.0]
    w.wcs.crpix = [N / 2 + 0.5, N / 2 + 0.5]
    w.wcs.cdelt = [-6.15 / 3600, 6.15 / 3600]
    return Grid(w, (N, N))


def star_positions(seed=1, spacing=22):
    rng = np.random.default_rng(seed)
    centres = np.arange(20, N - 20, spacing, dtype=float)
    return [(cx + rng.uniform(-0.5, 0.5), cy + rng.uniform(-0.5, 0.5),
             FLUX * rng.uniform(1, 3)) for cx in centres for cy in centres]  # fmt: skip


def image(stars, fwhm, *, scale=1.0, offset=0.0, seed=0, ghost=0.0):
    yy, xx = np.mgrid[:N, :N]
    science = offset + np.random.default_rng(seed).normal(0, NOISE, (N, N))
    s = fwhm / FWHM_PER_SIGMA
    for x, y, f in stars:
        for dx, share in ((0.0, 1 - ghost), (1.8, ghost)):  # ghost: a displaced copy
            if share:
                g = np.exp(-((xx - x - dx) ** 2 + (yy - y) ** 2) / (2 * s * s))
                science += scale * f * share * g / (2 * np.pi * s * s)
    return AlignedImage(science, np.full((N, N), NOISE**2), np.ones((N, N), bool))


def pixel_integrated(stars, fwhm, *, seed=0):
    """Stars integrated over each pixel, as a detector records them."""
    s = fwhm / FWHM_PER_SIGMA
    science = np.random.default_rng(seed).normal(0, NOISE, (N, N))
    edges = np.arange(N + 1) - 0.5
    share = lambda c: np.diff(0.5 * (1 + erf((edges - c) / (np.sqrt(2) * s))))  # noqa: E731
    for x, y, f in stars:
        science += f * np.outer(share(y), share(x))
    return AlignedImage(science, np.full((N, N), NOISE**2), np.ones((N, N), bool))


def test_a_broader_target_psf_is_matched_and_the_gate_opens():
    stars = star_positions()
    ref, tgt = image(stars, 2.0, seed=1), image(stars, 2.6, scale=1.1, offset=0.05, seed=2)
    result = match_psf_and_scale(grid(), ref, tgt)
    assert result.open and result.reason is MatchReason.OPEN, result.diagnostics()
    assert result.fwhm_reference_pix == pytest.approx(2.0, rel=0.05)
    assert result.fwhm_target_pix == pytest.approx(2.6, rel=0.05)
    assert result.kernel.applied_to == "reference"
    expected = np.sqrt(2.6**2 - 2.0**2) / FWHM_PER_SIGMA
    assert result.kernel.sigma_pix == pytest.approx(expected, rel=0.1)
    assert result.kernel.array.sum() == pytest.approx(1.0)
    assert 0 < result.kernel.noise_factor < 1  # smoothing lowers per-pixel noise
    assert result.scale == pytest.approx(1.1, rel=0.01)
    assert result.scale_uncertainty < 0.01
    assert result.background_offset == pytest.approx(0.05, abs=0.003)
    assert abs(result.heldout_flux_bias) <= MAX_FLUX_BIAS
    assert abs(result.injection_bias) <= MAX_INJECTION_BIAS
    assert result.reference is not None and result.target is not None


def test_undersampled_stars_resampled_by_a_sub_pixel_shift_open_with_a_small_jitter():
    # SPHEREx-like stars (FWHM 1.2 px) recorded 0.22 px apart, the target then
    # bilinearly resampled back onto the reference grid, as task 13 does
    stars = star_positions()
    ref = pixel_integrated(stars, 1.2, seed=1)
    seen = pixel_integrated([(x + 0.22, y + 0.22, f) for x, y, f in stars], 1.2, seed=2)
    back = ndimage.shift(seen.science, (-0.22, -0.22), order=1, mode="nearest")
    w = (0.78**2 + 0.22**2) ** 2  # bilinear weights shrink the per-pixel noise variance
    result = match_psf_and_scale(grid(), ref, AlignedImage(back, seen.variance * w, seen.valid))
    assert result.fwhm_target_pix > 1.1 * result.fwhm_reference_pix  # resampling blurred it
    assert result.open, result.diagnostics()
    assert 0.05 < result.model_error_pix < MAX_MODEL_ERROR_PIX
    assert result.heldout_residual_chi2 == pytest.approx(1.0, abs=0.3)  # held-out agree


def test_identical_sampling_needs_no_model_error():
    stars = star_positions()
    ref, tgt = pixel_integrated(stars, 1.2, seed=1), pixel_integrated(stars, 1.2, seed=2)
    result = match_psf_and_scale(grid(), ref, tgt)
    assert result.open and result.model_error_pix == 0.0


def test_a_sharper_target_is_the_one_convolved():
    stars = star_positions()
    result = match_psf_and_scale(grid(), image(stars, 2.6, seed=1), image(stars, 2.0, seed=2))
    assert result.open and result.kernel.applied_to == "target"


def test_matching_psfs_need_no_kernel():
    stars = star_positions()
    result = match_psf_and_scale(grid(), image(stars, 2.2, seed=1), image(stars, 2.25, seed=2))
    assert result.open and result.kernel.applied_to is None and result.kernel.array is None
    assert result.kernel.noise_factor == 1.0


def half_shifted(stars, dx, seed=2):
    """Stars in the left half moved dx pixels: no single kernel fits both halves."""
    return image([(x + dx, y, f) if x < N / 2 else (x, y, f) for x, y, f in stars], 2.2, seed=seed)


def test_a_lopsided_psf_is_reached_by_the_pixel_kernel():
    stars = star_positions()
    lopsided = image(stars, 2.2, seed=2, ghost=0.3)  # 30% of each star 1.8 px to the side
    result = match_psf_and_scale(grid(), image(stars, 2.2, seed=1), lopsided)
    assert result.open, result.diagnostics()
    k = result.kernel.array
    h = k.shape[0] // 2
    assert np.sum(k * np.arange(-h, h + 1)[None, :]) == pytest.approx(0.3 * 1.8, abs=0.1)


def test_a_mismatch_that_changes_across_the_image_closes_the_gate():
    stars = star_positions()
    result = match_psf_and_scale(grid(), image(stars, 2.2, seed=1), half_shifted(stars, 1.0))
    assert not result.open
    # the leftover is far more than a sub-pixel sampling jitter can explain
    assert result.reason is MatchReason.MODEL_ERROR_TOO_LARGE
    assert result.model_error_pix > MAX_MODEL_ERROR_PIX
    assert result.reference is None and result.target is None  # nothing for Task 15


def test_a_milder_partial_mismatch_is_not_hidden_but_raises_the_model_error():
    # half the stars 0.5 px off is absorbed (sensitivity near stars drops), and
    # the cost shows in sigma_m, not in a perfect-looking match
    stars = star_positions()
    clean = match_psf_and_scale(grid(), image(stars, 2.2, seed=1), image(stars, 2.2, seed=2))
    partial = match_psf_and_scale(grid(), image(stars, 2.2, seed=1), half_shifted(stars, 0.5))
    assert clean.model_error_pix < 0.05  # noise alone: none, or next to none
    assert partial.model_error_pix > 0.2


def test_too_few_stars_close_the_gate():
    stars = star_positions()[:8]
    result = match_psf_and_scale(grid(), image(stars, 2.0, seed=1), image(stars, 2.0, seed=2))
    assert not result.open and result.reason is MatchReason.TOO_FEW_STARS


def gaussian_kernel(sigma):
    r = int(np.ceil(4 * sigma))
    yy, xx = np.mgrid[-r : r + 1, -r : r + 1]
    k = np.exp(-(xx**2 + yy**2) / (2 * sigma**2))
    return k / k.sum()


def test_convolution_grows_the_mask_and_keeps_flux():
    img = AlignedImage(np.zeros((40, 40)), np.ones((40, 40)), np.ones((40, 40), bool))
    img.valid[20, 20] = False
    img.science[10, 10] = 1.0
    k = gaussian_kernel(1.0)
    out = _convolve(img, k)
    # the mask grows over the kernel pixels that carry real weight (>= 1% of the peak)
    r = int(np.sqrt(2 * np.log(1 / KERNEL_WEIGHT_FLOOR)))  # 1.0 sigma Gaussian: 3 px
    assert not out.valid[20 - r : 20 + r + 1, 20].any()
    assert out.valid[20, 20 + r + 1]
    assert np.nansum(out.science[0:20, 0:20]) == pytest.approx(1.0)
    assert np.nanmedian(out.variance) == pytest.approx(np.sum(k**2))  # unit noise, smoothed


def test_diagnostics_are_json_ready():
    stars = star_positions()
    result = match_psf_and_scale(grid(), image(stars, 2.0, seed=1), image(stars, 2.6, seed=2))
    loaded = json.loads(json.dumps(result.diagnostics()))
    assert loaded["kernel"]["applied_to"] == "reference" and loaded["open"] is True
