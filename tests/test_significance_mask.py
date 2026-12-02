"""Tests for the significance mask and the noise-tail policy (task 17).

The Task 15/16 pair: a source that appears only in the target (NEW) and a
star that is gone from it (FADING). Outliers added to blank sky show why the
tails need their own check: Task 16's robust spread does not notice them.
"""

from dataclasses import replace

import numpy as np
import pytest
from test_difference import FADING, NEW
from test_difference_noise import difference

from spherex_reduction.difference_noise import SignificanceRefused, qualify
from spherex_reduction.significance_mask import (
    THRESHOLD_SIGMA,
    THRESHOLD_VERSION,
    significance_mask,
    tail_checks,
)


def near(mask, xy, r=2):
    x, y = (int(round(v)) for v in xy)
    return mask[y - r : y + r + 1, x - r : x + r + 1].any()


def test_a_brightening_and_a_fading_land_in_their_own_masks():
    mask = significance_mask(qualify(difference()))
    assert mask.threshold_version == THRESHOLD_VERSION and mask.threshold_sigma == THRESHOLD_SIGMA
    assert near(mask.positive, NEW) and not near(mask.negative, NEW)
    assert near(mask.negative, FADING) and not near(mask.positive, FADING)
    assert all(t.passed for t in mask.tails)


def test_blank_sky_gives_essentially_no_masked_pixels():
    qd = qualify(difference())
    mask = significance_mask(qd)
    # Gaussian expectation at 5 sigma over ~77,000 blank pixels is ~0.04
    assert (mask.positive | mask.negative)[qd.blank].sum() <= 1
    for t in tail_checks(qd):
        assert t.observed == pytest.approx(t.expected, abs=4 * np.sqrt(t.expected) + 5)


def test_heavy_tails_refuse_the_mask_even_when_task_16_passes():
    d = difference()
    qd = qualify(d)
    rng = np.random.default_rng(17)
    ys, xs = np.nonzero(qd.blank)
    pick = rng.choice(ys.size, size=ys.size // 100, replace=False)  # 1% outliers
    science = d.science.copy()
    sigma = np.sqrt(qd.variance[ys[pick], xs[pick]])
    science[ys[pick], xs[pick]] += rng.choice([-4.5, 4.5], pick.size) * sigma
    spiky = qualify(replace(d, science=science))
    assert spiky.qualification.open  # the robust spread barely moves
    with pytest.raises(SignificanceRefused, match="noise:tail_too_heavy_at_3_sigma"):
        significance_mask(spiky)


def test_no_mask_without_a_qualified_variance():
    d = difference()
    shifted = replace(d, science=d.science + 1.0)  # a leftover background
    with pytest.raises(SignificanceRefused, match="noise:offset_too_large"):
        significance_mask(qualify(shifted))
