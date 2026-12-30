"""Signed residuals are grouped by sign and flagged, never dropped (Task 18)."""

import numpy as np
import pytest

from spherex_reduction.residuals import ResidualFlag, group_residuals
from spherex_reduction.significance_mask import THRESHOLD_SIGMA, SignificanceMask


def residuals(pixels, *, masked=()):
    """Group a 20 x 20 significance map that is zero except at ``pixels``."""
    z, valid = np.zeros((20, 20)), np.ones((20, 20), dtype=bool)
    for (x, y), value in pixels.items():
        z[y, x] = value
    for x, y in masked:
        z[y, x], valid[y, x] = np.nan, False
    mask = SignificanceMask(z >= THRESHOLD_SIGMA, z <= -THRESHOLD_SIGMA, THRESHOLD_SIGMA, "t", ())
    return group_residuals(z, mask, valid)


def test_each_sign_is_grouped_on_its_own_with_its_peak():
    found = residuals({(5, 5): 6.0, (6, 6): 9.0, (14, 14): -8.0, (14, 15): -5.5, (10, 3): 4.9})
    assert [(r.x, r.y, r.peak_z, r.npix, r.flags) for r in found] == [
        (6, 6, 9.0, 2, 0),
        (14, 14, -8.0, 2, 0),
    ]


@pytest.mark.parametrize(
    ("pixels", "masked", "flag"),
    [
        ({(0, 9): 7.0, (1, 9): 6.0}, (), ResidualFlag.EDGE),
        ({(9, 9): 7.0, (9, 10): 6.0}, [(10, 11)], ResidualFlag.MASKED_NEIGHBOUR),
        ({(9, 9): 7.0}, (), ResidualFlag.SPIKE),
    ],
)
def test_a_likely_artefact_is_kept_with_its_flag(pixels, masked, flag):
    [residual] = residuals(pixels, masked=masked)
    assert residual.flags == flag


def test_opposite_signs_side_by_side_are_a_dipole():
    pair = {(8, 9): 7.0, (8, 10): 6.0, (10, 9): -7.0, (10, 10): -6.0}
    assert [r.flags for r in residuals(pair)] == [ResidualFlag.DIPOLE] * 2
    apart = {(8, 9): 7.0, (8, 10): 6.0, (11, 9): -7.0, (11, 10): -6.0}
    assert [r.flags for r in residuals(apart)] == [0, 0]


def test_a_quiet_difference_has_no_residuals():
    assert residuals({}) == ()
