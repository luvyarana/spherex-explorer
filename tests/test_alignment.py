"""Tests for WCS-based image alignment (task 13).

Synthetic TAN images whose grids differ by known shifts or rotations give exact
answers: bilinear interpolation reproduces a linear sky gradient exactly, and a
half-pixel shift averages two pixels, halving the variance. A real SPHEREx pair
is tested when SPHEREX_SAMPLE_FITS and SPHEREX_SAMPLE_FITS_2 point to two
overlapping Level 2 files.
"""

import os

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from spherex_reduction.alignment import (
    AlignmentInput,
    AlignmentStatus,
    align,
    resample,
    select_grid,
)
from spherex_reduction.footprint import footprint_from_wcs, overlap
from spherex_reduction.quality import flag_bits, noise_arrays
from spherex_reduction.wcs import celestial_wcs

SCALE = 6.15 / 3600.0


def tan_wcs(ra=150.0, dec=30.0, n=48, shift_x=0.0, shift_y=0.0, rotation_deg=0.0):
    """TAN WCS of an n x n image; a shift moves the pixel grid by that many pixels."""
    w = WCS(naxis=2)
    w.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    w.wcs.crval = [ra, dec]
    w.wcs.crpix = [(n + 1) / 2 - shift_x, (n + 1) / 2 - shift_y]
    w.wcs.cdelt = [-SCALE, SCALE]
    c, s = np.cos(np.radians(rotation_deg)), np.sin(np.radians(rotation_deg))
    w.wcs.pc = [[c, -s], [s, c]]
    w.wcs.radesys = "ICRS"
    return w


def gradient(n=48, a=0.3, b=0.02, c=-0.01):
    y, x = np.mgrid[0:n, 0:n].astype(float)
    return a + b * x + c * y


def image(wcs, science, variance=None, usable=None):
    return AlignmentInput(science=science, wcs=wcs, variance=variance, usable=usable)


# --- grid selection ------------------------------------------------------------


def test_grid_is_the_reference_native_grid():
    ref = image(tan_wcs(), gradient())
    other = image(tan_wcs(shift_x=3), gradient())
    grid = select_grid([ref, other])
    assert grid.shape == (48, 48)
    assert np.allclose(grid.wcs.wcs.crpix, ref.wcs.wcs.crpix)


def test_grid_selection_is_deterministic():
    ref = image(tan_wcs(), gradient())
    a = image(tan_wcs(shift_x=3), gradient())
    b = image(tan_wcs(shift_y=-5, rotation_deg=10), gradient())
    first = select_grid([ref, a, b]).grid_id
    assert select_grid([ref, a, b]).grid_id == first  # same inputs, same grid
    assert select_grid([ref, b, a]).grid_id == first  # target order does not matter
    assert select_grid([image(tan_wcs(), gradient()), b]).grid_id == first  # a fresh copy too
    assert select_grid([a, ref, b]).grid_id != first  # the reference decides


def test_empty_comparison_is_refused():
    with pytest.raises(ValueError, match="at least one input"):
        select_grid([])


# --- exact resampling ----------------------------------------------------------


def test_reference_onto_itself_is_unchanged():
    science = gradient()
    variance = np.full_like(science, 0.04)
    result = align([image(tan_wcs(), science, variance), image(tan_wcs(), science, variance)])
    assert result.status is AlignmentStatus.ALIGNED
    target = result.images[1]
    assert target.valid.all()
    assert np.allclose(target.science, science, atol=1e-9)
    assert np.allclose(target.variance, variance, atol=1e-12)


def test_integer_shift_moves_pixels_and_masks_the_uncovered_strip():
    n = 48
    science = np.random.default_rng(1).normal(size=(n, n))
    target = image(tan_wcs(shift_x=5), science)
    aligned = resample(target, select_grid([image(tan_wcs(), science), target]))
    # reference pixel x shows target pixel x - 5; the 5 columns at the left are off the target
    assert not aligned.valid[:, :5].any()
    assert aligned.valid[:, 5:].all()
    assert np.allclose(aligned.science[:, 5:], science[:, :-5], atol=1e-8)
    assert np.isnan(aligned.science[:, :5]).all()


def test_half_pixel_shift_keeps_a_gradient_and_halves_the_variance():
    n = 48
    science = gradient(n)
    variance = np.full((n, n), 0.04)
    target = image(tan_wcs(shift_x=0.5), science, variance)
    aligned = resample(target, select_grid([image(tan_wcs(), science), target]))
    inner = aligned.valid
    y, x = np.mgrid[0:n, 0:n].astype(float)
    expected = 0.3 + 0.02 * (x - 0.5) - 0.01 * y
    assert np.allclose(aligned.science[inner], expected[inner], atol=1e-8)
    assert np.allclose(aligned.variance[inner], 0.02, atol=1e-8)  # (0.5^2 + 0.5^2) * 0.04


def test_rotated_grid_reproduces_a_constant_sky():
    target = image(tan_wcs(rotation_deg=33.0), np.full((48, 48), 0.25), np.full((48, 48), 1e-4))
    aligned = resample(target, select_grid([image(tan_wcs(), np.zeros((48, 48))), target]))
    assert 0.5 < aligned.coverage_fraction < 1.0  # the rotated corners fall outside
    assert np.allclose(aligned.science[aligned.valid], 0.25, atol=1e-12)
    # bilinear weights sum to 1, so the variance is between 1/4 and 1 of the input
    assert np.all(aligned.variance[aligned.valid] <= 1e-4 + 1e-15)
    assert np.all(aligned.variance[aligned.valid] >= 0.25e-4 - 1e-15)


def test_alignment_across_ra_zero():
    n = 48
    science = gradient(n)
    ref = image(tan_wcs(ra=0.02, dec=0.0), science)
    target = image(tan_wcs(ra=359.98, dec=0.0), science)  # 0.04 degrees = 23.4 pixels east
    result = align([ref, target])
    assert result.status is AlignmentStatus.ALIGNED
    aligned = result.images[1]
    shift = 0.04 / SCALE
    expected_columns = n - int(np.ceil(shift))
    assert aligned.valid.any(axis=0).sum() in (expected_columns, expected_columns + 1)
    assert np.isfinite(aligned.science[aligned.valid]).all()


# --- masking ---------------------------------------------------------------------


def test_a_rejected_source_pixel_masks_only_the_pixels_that_use_it():
    n = 48
    usable = np.ones((n, n), bool)
    usable[20, 30] = False
    target = image(tan_wcs(shift_x=0.5, shift_y=0.5), gradient(n), usable=usable)
    aligned = resample(target, select_grid([image(tan_wcs(), gradient(n)), target]))
    # with a half-pixel shift in both axes every output pixel uses a 2 x 2 block,
    # so exactly the four outputs around source pixel (30, 20) are lost
    lost = np.argwhere(~aligned.valid & np.isfinite(np.zeros((n, n))))
    covered_but_lost = [tuple(p) for p in lost if 1 <= p[0] < n and 1 <= p[1] < n]
    assert sorted(covered_but_lost) == [(20, 30), (20, 31), (21, 30), (21, 31)]


def test_nonfinite_science_or_variance_is_masked():
    n = 48
    science = gradient(n)
    variance = np.full((n, n), 0.04)
    science[10, 10] = np.nan
    variance[30, 30] = np.inf
    result = align([image(tan_wcs(), science, variance), image(tan_wcs(), science, variance)])
    for aligned in result.images:
        assert not aligned.valid[10, 10] and not aligned.valid[30, 30]
        assert np.isnan(aligned.science[10, 10]) and np.isnan(aligned.variance[30, 30])
        assert aligned.valid.sum() == n * n - 2


def test_reference_mask_is_applied_without_resampling():
    n = 48
    usable = np.ones((n, n), bool)
    usable[0, 0] = False
    science = gradient(n)
    result = align([image(tan_wcs(), science, usable=usable)])
    ref = result.images[0]
    assert not ref.valid[0, 0]
    assert np.array_equal(ref.science[1:, :], science[1:, :])


def test_mismatched_mask_shape_is_refused():
    with pytest.raises(ValueError, match="usable mask"):
        align([image(tan_wcs(), gradient(), usable=np.ones((4, 4), bool))])


# --- single image and no overlap ---------------------------------------------------


def test_single_image_is_reported_and_not_resampled():
    science = gradient()
    result = align([image(tan_wcs(), science, np.full_like(science, 0.04))])
    assert result.status is AlignmentStatus.SINGLE_IMAGE
    assert len(result.images) == 1
    assert np.array_equal(result.images[0].science, science)


def test_no_overlap_is_reported_and_targets_are_fully_masked():
    ref = image(tan_wcs(ra=150.0), gradient(), np.full((48, 48), 0.04))
    far = image(tan_wcs(ra=10.0), gradient(), np.full((48, 48), 0.04))
    result = align([ref, far])
    assert result.status is AlignmentStatus.NO_OVERLAP
    assert result.overlap_deg2[1] == 0.0
    assert not result.images[1].valid.any()
    assert np.isnan(result.images[1].science).all() and np.isnan(result.images[1].variance).all()


def test_one_disjoint_target_in_an_aligned_comparison_is_masked():
    ref = image(tan_wcs(), gradient())
    near = image(tan_wcs(shift_x=10), gradient())
    far = image(tan_wcs(ra=10.0), gradient())
    result = align([ref, near, far])
    assert result.status is AlignmentStatus.ALIGNED
    assert result.images[1].valid.any()
    assert not result.images[2].valid.any()


def test_touching_images_count_as_no_overlap():
    n = 48
    result = align([image(tan_wcs(n=n), gradient(n)), image(tan_wcs(n=n, shift_x=n), gradient(n))])
    assert result.status is AlignmentStatus.NO_OVERLAP


# --- a real SPHEREx pair -------------------------------------------------------------

SAMPLE = os.environ.get("SPHEREX_SAMPLE_FITS")
SAMPLE_2 = os.environ.get("SPHEREX_SAMPLE_FITS_2")


def _real(path):
    with fits.open(path) as hdus:
        header = hdus["IMAGE"].header
        science = hdus["IMAGE"].data.astype(float)
        variance = hdus["VARIANCE"].data.astype(float)
        flags = hdus["FLAGS"].data
        bits = flag_bits(hdus["FLAGS"].header)
    noise = noise_arrays(science, variance, flags, bits)
    return image(celestial_wcs(header), science, variance, noise.valid), header


@pytest.mark.skipif(
    not (SAMPLE and SAMPLE_2), reason="set SPHEREX_SAMPLE_FITS and SPHEREX_SAMPLE_FITS_2"
)
def test_real_pair_coverage_matches_the_footprint_overlap():
    ref, header_a = _real(SAMPLE)
    target, header_b = _real(SAMPLE_2)
    result = align([ref, target])
    assert result.status is AlignmentStatus.ALIGNED
    fa = footprint_from_wcs(ref.wcs, ref.shape)
    fb = footprint_from_wcs(target.wcs, target.shape)
    covered_fraction = overlap(fa, fb).fraction_of_a
    aligned = result.images[1]
    # pixels landing on the target at all (before quality masking) match A10's overlap
    ny, nx = ref.shape
    gy, gx = np.mgrid[0:ny, 0:nx].astype(float)
    u, v = target.wcs.all_world2pix(*ref.wcs.all_pix2world(gx, gy, 0), 0)
    landed = (u >= 0) & (u <= nx - 1) & (v >= 0) & (v <= ny - 1)
    assert landed.mean() == pytest.approx(covered_fraction, abs=2e-3)
    # quality masking only removes pixels, and the sky agrees where both are valid
    assert aligned.valid.mean() <= landed.mean()
    both = aligned.valid & result.images[0].valid
    difference = aligned.science[both] - result.images[0].science[both]
    assert abs(np.median(difference)) < 0.01  # MJy/sr: same sky, 2 minutes apart
