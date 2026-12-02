"""Tests for star-based alignment refinement and the difference gate (task A11).

Synthetic image pairs with Gaussian stars: the target's stars are drawn where its
WCS says they are, plus a known error the WCS does not know about. The
refinement must find that error, and the gate must open or close as the
held-out stars say. A real SPHEREx pair is tested when SPHEREX_SAMPLE_FITS and
SPHEREX_SAMPLE_FITS_2 point to two overlapping Level 2 files.
"""

import json
import os

import numpy as np
import pytest
from astropy.wcs import WCS

from spherex_reduction.alignment import AlignmentInput, resample, select_grid
from spherex_reduction.residual_alignment import (
    MAX_HELDOUT_RMS_PIX,
    MIN_HELDOUT_STARS,
    GateReason,
    check_alignment,
    decide,
    measure_star_residuals,
)

SCALE = 6.15 / 3600.0
N = 240
SIGMA_PSF = 2.0 / 2.355  # FWHM 2 pixels


def tan_wcs(shift_x=0.0, shift_y=0.0):
    w = WCS(naxis=2)
    w.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    w.wcs.crval = [150.0, 30.0]
    w.wcs.crpix = [(N + 1) / 2 - shift_x, (N + 1) / 2 - shift_y]
    w.wcs.cdelt = [-SCALE, SCALE]
    w.wcs.radesys = "ICRS"
    return w


def draw(positions, peaks, seed, noise=0.002):
    """Sky 0.2 plus Gaussian stars at pixel positions (x, y), plus Gaussian noise."""
    y, x = np.mgrid[0:N, 0:N].astype(float)
    image = np.full((N, N), 0.2)
    for (px, py), peak in zip(positions, peaks, strict=True):
        image += peak * np.exp(-((x - px) ** 2 + (y - py) ** 2) / (2 * SIGMA_PSF**2))
    return image + np.random.default_rng(seed).normal(0, noise, (N, N))


def star_field(count, seed=3):
    """Well-separated star positions (reference pixels) and peak brightnesses."""
    rng = np.random.default_rng(seed)
    positions = []
    while len(positions) < count:
        p = rng.uniform(20, N - 40, 2)
        if all(np.hypot(*(p - q)) > 14 for q in positions):
            positions.append(p)
    return np.array(positions), rng.uniform(0.5, 5.0, count)


def pair(count=40, error=(0.0, 0.0), jitter=0.0, seed=3, shift=(3.2, -1.7)):
    """A reference and a target whose true positions differ from the WCS by ``error``."""
    positions, peaks = star_field(count, seed)
    ref_wcs, target_wcs = tan_wcs(), tan_wcs(*shift)
    ra, dec = ref_wcs.all_pix2world(positions[:, 0], positions[:, 1], 0)
    tx, ty = target_wcs.all_world2pix(ra, dec, 0)
    rng = np.random.default_rng(seed + 100)
    tx = tx + error[0] + rng.normal(0, jitter, count)
    ty = ty + error[1] + rng.normal(0, jitter, count)
    reference = AlignmentInput(draw(positions, peaks, seed + 1), ref_wcs)
    target = AlignmentInput(draw(np.column_stack([tx, ty]), peaks, seed + 2), target_wcs)
    return reference, target


def test_a_wcs_error_is_found_and_the_gate_opens():
    reference, target = pair(error=(0.30, -0.20))
    gate = check_alignment(reference, target)
    assert gate.open and gate.reason is GateReason.OPEN
    assert gate.offset == pytest.approx((0.30, -0.20), abs=0.02)
    assert gate.heldout_rms_before > MAX_HELDOUT_RMS_PIX  # the WCS alone would fail
    assert gate.heldout_rms_after < 0.03
    assert gate.n_heldout >= MIN_HELDOUT_STARS


def test_a_correct_wcs_needs_no_refinement():
    gate = check_alignment(*pair())
    assert gate.open
    assert gate.offset == pytest.approx((0.0, 0.0), abs=0.02)
    assert gate.heldout_rms_before < 0.03


def test_too_few_stars_close_the_gate():
    gate = check_alignment(*pair(count=12))
    assert not gate.open and gate.reason is GateReason.TOO_FEW_STARS
    assert gate.offset == (0.0, 0.0)
    assert gate.n_heldout < MIN_HELDOUT_STARS
    assert gate.diagnostics()["reason"] == "too_few_stars"


def test_an_error_a_shift_cannot_fix_closes_the_gate():
    # every star off by its own 0.3 px: no single shift removes that
    gate = check_alignment(*pair(jitter=0.3))
    assert not gate.open and gate.reason is GateReason.RESIDUAL_TOO_LARGE
    assert gate.heldout_rms_after > MAX_HELDOUT_RMS_PIX
    assert gate.heldout_max_after >= gate.heldout_rms_after


def test_split_is_deterministic_and_alternates_by_brightness():
    reference, target = pair()
    first = measure_star_residuals(reference, target)
    second = measure_star_residuals(reference, target)
    assert first == second
    snr = [s.peak_snr for s in first]
    assert snr == sorted(snr, reverse=True)
    assert [s.held_out for s in first] == [k % 2 == 1 for k in range(len(first))]


def test_masked_stars_are_not_used():
    reference, target = pair()
    stars = measure_star_residuals(reference, target)
    usable = np.ones((N, N), bool)
    for s in stars[:5]:  # hide five stars in the target
        x, y = int(round(s.x_predicted)), int(round(s.y_predicted))
        usable[y - 1 : y + 2, x - 1 : x + 2] = False
    masked = AlignmentInput(target.science, target.wcs, usable=usable)
    again = measure_star_residuals(reference, masked)
    assert len(again) == len(stars) - 5


def test_failed_centroids_are_discarded_not_counted():
    reference, target = pair()
    # replace one target star by a bright blob 3 px away: its centroid leaves the box
    stars = measure_star_residuals(reference, target)
    s = stars[0]
    science = target.science.copy()
    y, x = np.mgrid[0:N, 0:N].astype(float)
    science -= 5.0 * np.exp(
        -((x - s.x_measured) ** 2 + (y - s.y_measured) ** 2) / (2 * SIGMA_PSF**2)
    )
    science += 50.0 * np.exp(-((x - s.x_measured - 6) ** 2 + (y - s.y_measured) ** 2) / 8.0)
    again = measure_star_residuals(reference, AlignmentInput(science, target.wcs))
    assert all(abs(r.dx) < 3.5 and abs(r.dy) < 3.5 for r in again)


def _star_residual(reference, target, offset=(0.0, 0.0)):
    """Mean |target - reference| on star pixels after resampling the target."""
    aligned = resample(target, select_grid([reference, target]), offset=offset)
    on_stars = aligned.valid & (reference.science > 0.3)  # sky pixels are just noise
    return np.abs(aligned.science - reference.science)[on_stars].mean()


def test_the_refinement_is_applied_when_resampling():
    # Bilinear interpolation of a 2-pixel PSF leaves a residual even when the
    # WCS is perfect: that is the floor. The refinement must reach it.
    floor = _star_residual(*pair())
    reference, target = pair(error=(0.30, -0.20))
    gate = check_alignment(reference, target)
    assert _star_residual(reference, target) > 1.5 * floor  # the WCS error shows
    assert _star_residual(reference, target, gate.offset) < 1.05 * floor  # and is gone


def test_decide_with_no_stars_closes_the_gate():
    gate = decide([])
    assert not gate.open and gate.reason is GateReason.TOO_FEW_STARS


def test_diagnostics_can_be_recorded_as_json():
    gate = check_alignment(*pair(error=(0.1, 0.1)))
    record = json.loads(json.dumps(gate.diagnostics()))
    assert record["limits"] == {"max_heldout_rms_pix": 0.10, "min_heldout_stars": 10}
    assert len(record["stars"]) == gate.n_training + gate.n_heldout
    assert {"dx", "dy", "held_out", "peak_snr"} <= set(record["stars"][0])


SAMPLE = os.environ.get("SPHEREX_SAMPLE_FITS")
SAMPLE_2 = os.environ.get("SPHEREX_SAMPLE_FITS_2")


@pytest.mark.skipif(
    not (SAMPLE and SAMPLE_2), reason="set SPHEREX_SAMPLE_FITS and SPHEREX_SAMPLE_FITS_2"
)
@pytest.mark.filterwarnings("ignore::astropy.utils.exceptions.AstropyUserWarning")
def test_real_pair_meets_the_limits_both_ways():
    from test_alignment import _real

    a, _ = _real(SAMPLE)
    b, _ = _real(SAMPLE_2)
    for reference, target in ((a, b), (b, a)):
        gate = check_alignment(reference, target)
        assert gate.open, gate.diagnostics()["reason"]
        assert gate.heldout_rms_after < MAX_HELDOUT_RMS_PIX
        assert gate.n_heldout > 50
        assert np.hypot(*gate.offset) < 0.05  # the WCS alone is already good


def test_a_few_outlier_stars_do_not_close_the_gate():
    from spherex_reduction.residual_alignment import StarResidual, decide

    rng = np.random.default_rng(11)
    stars = []
    for k in range(40):
        dx, dy = rng.normal(0.25, 0.03), rng.normal(-0.1, 0.03)  # a real shift plus noise
        if k in (5, 17, 29):  # three held-out stars blended or hit: 1 px off
            dx += 1.0
        stars.append(StarResidual(10.0 + k, 20.0, 10.0 + k, 20.0, 10.0 + k + dx, 20.0 + dy,
                                  100.0 - k, held_out=bool(k % 2)))  # fmt: skip
    gate = decide(stars)
    assert gate.open, gate
    assert gate.offset == pytest.approx((0.25, -0.1), abs=0.02)
    assert (
        gate.heldout_rms_after < 0.06 and gate.heldout_max_after > 0.9
    )  # the outliers stay visible
