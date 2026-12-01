"""Tests for PSF, background and flux-scale matching (task 14).

A reference and a target on one grid hold the same isolated stars with
Gaussian PSFs of known widths, a known flux scale and a background offset.
Matching must recover the kernel, scale and offset, and the held-out stars
and stationary injections must cancel. A target PSF that a Gaussian kernel
cannot reach must close the gate.
"""

import json

import numpy as np
import pytest
from astropy.wcs import WCS

from spherex_reduction.alignment import AlignedImage, Grid
from spherex_reduction.psf_matching import (
    FWHM_PER_SIGMA,
    MAX_FLUX_BIAS,
    MAX_INJECTION_BIAS,
    MatchReason,
    _convolve,
    _gaussian_kernel,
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


def test_a_sharper_target_is_the_one_convolved():
    stars = star_positions()
    result = match_psf_and_scale(grid(), image(stars, 2.6, seed=1), image(stars, 2.0, seed=2))
    assert result.open and result.kernel.applied_to == "target"


def test_matching_psfs_need_no_kernel():
    stars = star_positions()
    result = match_psf_and_scale(grid(), image(stars, 2.2, seed=1), image(stars, 2.25, seed=2))
    assert result.open and result.kernel.applied_to is None and result.kernel.array is None
    assert result.kernel.noise_factor == 1.0


def test_a_psf_no_gaussian_kernel_can_reach_closes_the_gate():
    stars = star_positions()
    ref = image(stars, 2.2, seed=1)
    lopsided = image(stars, 2.2, seed=2, ghost=0.3)  # 30% of each star 1.8 px to the side
    result = match_psf_and_scale(grid(), ref, lopsided)
    assert not result.open
    assert result.reason in (MatchReason.PSF_RESIDUAL_TOO_LARGE,
                             MatchReason.FLUX_RESIDUAL_TOO_LARGE)  # fmt: skip
    assert result.heldout_residual_chi2 > 3.0
    assert result.reference is None and result.target is None  # nothing for Task 15


def test_too_few_stars_close_the_gate():
    stars = star_positions()[:8]
    result = match_psf_and_scale(grid(), image(stars, 2.0, seed=1), image(stars, 2.0, seed=2))
    assert not result.open and result.reason is MatchReason.TOO_FEW_STARS


def test_convolution_grows_the_mask_and_keeps_flux():
    img = AlignedImage(np.zeros((40, 40)), np.ones((40, 40)), np.ones((40, 40), bool))
    img.valid[20, 20] = False
    img.science[10, 10] = 1.0
    k = _gaussian_kernel(1.0)
    out = _convolve(img, k)
    r = k.shape[0] // 2
    assert not out.valid[20 - r : 20 + r + 1, 20 - r : 20 + r + 1].any()
    assert out.valid[20, 20 + r + 1]
    assert np.nansum(out.science[0:20, 0:20]) == pytest.approx(1.0)
    assert np.nanmedian(out.variance) == pytest.approx(np.sum(k**2))  # unit noise, smoothed


def test_diagnostics_are_json_ready():
    stars = star_positions()
    result = match_psf_and_scale(grid(), image(stars, 2.0, seed=1), image(stars, 2.6, seed=2))
    loaded = json.loads(json.dumps(result.diagnostics()))
    assert loaded["kernel"]["applied_to"] == "reference" and loaded["open"] is True
