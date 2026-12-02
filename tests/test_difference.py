"""Tests for gated image subtraction (task 15).

Scenes reuse the task 14 star fields: the same stars in both images, plus a
source that appears in the target (a brightening) and a faint star that is
gone from it (a fading). The A1 decisions reuse the A1 test summaries.
"""

from dataclasses import replace

import numpy as np
import pytest
from test_psf_matching import FLUX, N, grid, image, star_positions
from test_suitability import PIX, summary

from spherex_reduction.alignment import AlignedImage
from spherex_reduction.difference import SIGN_CONVENTION, SubtractionRefused, subtract
from spherex_reduction.psf_matching import FWHM_PER_SIGMA, _aperture, match_psf_and_scale
from spherex_reduction.residual_alignment import GateDecision, GateReason
from spherex_reduction.suitability import assess_pair

ALLOWED = assess_pair(summary("a"), summary("b", hours=2.0))
MISMATCHED = assess_pair(summary("a"), summary("b", dec=30.0 + 120 * PIX, hours=2.0))
ALIGNED = GateDecision(True, GateReason.OPEN, (0.0, 0.0), 0.05, 0.03, 0.08, 40, 40)
MISALIGNED = GateDecision(False, GateReason.RESIDUAL_TOO_LARGE, (0.0, 0.0), 0.4, 0.3, 0.9, 40, 40)

NEW = (164.4, 132.3)  # a cell centre, ~22 px from any star: appears only in the target
FADING = (100.2, 196.1)  # in the reference only, below A11's 20-sigma star cut


def add_source(img, x, y, flux, fwhm):
    yy, xx = np.mgrid[:N, :N]
    s = fwhm / FWHM_PER_SIGMA
    science = img.science + flux * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * s * s)) / (
        2 * np.pi * s * s
    )
    return AlignedImage(science, img.variance, img.valid)


def scene():
    stars = star_positions(spacing=32)  # clean sky around the variable sources
    ref = add_source(image(stars, 2.0, seed=1), *FADING, 0.17 * FLUX, 2.0)
    tgt = add_source(image(stars, 2.6, scale=1.1, offset=0.05, seed=2), *NEW, 0.6 * FLUX, 2.6)
    return stars, ref, tgt


def test_a_brightening_is_positive_and_a_fading_negative():
    stars, ref, tgt = scene()
    g = grid()
    match = match_psf_and_scale(g, ref, tgt)
    assert match.open, match.diagnostics()
    d = subtract(g, ALLOWED, ALIGNED, match)
    assert d.sign_convention == SIGN_CONVENTION
    radius = 1.5 * 2.6
    new = _aperture(d.science, *NEW, radius)
    gone = _aperture(d.science, *FADING, radius)
    assert new > 0 and new == pytest.approx(0.6 * FLUX, rel=0.05)
    # faint (peak ~19 sigma): aperture noise is ~7% of it, so 3 sigma
    assert gone < 0 and gone == pytest.approx(-match.scale * 0.17 * FLUX, rel=0.25)
    # unchanged stars cancel: far below the variable sources
    static = [abs(_aperture(d.science, x, y, radius)) / f for x, y, f in stars[:40]]
    assert np.median(static) < 0.02
    assert (d.scale, d.background_offset) == (match.scale, match.background_offset)
    assert d.archive_ids == ALLOWED.archive_ids and d.grid_id == g.grid_id


def test_masked_pixels_stay_masked():
    stars, ref, tgt = scene()
    tgt.valid[200:203, 50:53] = False
    g = grid()
    d = subtract(g, ALLOWED, ALIGNED, match_psf_and_scale(g, ref, tgt))
    assert not d.valid[200:203, 50:53].any() and np.isnan(d.science[201, 51])
    assert np.isfinite(d.science[d.valid]).all() and 0.9 < d.coverage_fraction < 1.0


def test_each_closed_gate_refuses_with_its_reason():
    stars, ref, tgt = scene()
    g = grid()
    match = match_psf_and_scale(g, ref, tgt)
    with pytest.raises(SubtractionRefused, match="suitability:passband_mismatch"):
        subtract(g, MISMATCHED, ALIGNED, match)
    with pytest.raises(SubtractionRefused, match="alignment:residual_too_large"):
        subtract(g, ALLOWED, MISALIGNED, match)
    lopsided = image(stars, 2.2, seed=2, ghost=0.3)
    closed = match_psf_and_scale(g, image(stars, 2.2, seed=1), lopsided)
    with pytest.raises(SubtractionRefused, match="psf_match:") as refused:
        subtract(g, ALLOWED, ALIGNED, closed)
    assert refused.value.reason == f"psf_match:{closed.reason}"


def test_inputs_without_variance_are_refused():
    stars, ref, tgt = scene()
    g = grid()
    match = match_psf_and_scale(g, ref, tgt)
    bare = replace(match, reference=AlignedImage(match.reference.science, None,
                                                 match.reference.valid))  # fmt: skip
    with pytest.raises(SubtractionRefused, match="input_uncertainty:missing_variance"):
        subtract(g, ALLOWED, ALIGNED, bare)
