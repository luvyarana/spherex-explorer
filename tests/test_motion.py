import numpy as np
import pytest

from spherex_reduction.motion import MotionEstimate, MotionRegime


@pytest.mark.parametrize(
    ("speed", "sigma", "expected"),
    [
        (0, 0.0001, MotionRegime.POSSIBLE_PROPER_MOTION),
        (0.003, 0.001, MotionRegime.POSSIBLE_PROPER_MOTION),
        (0.003, 0.0001, MotionRegime.ABOVE_STELLAR_CEILING),
    ],
)
def test_motion_regime_accounts_for_rate_uncertainty(speed, sigma, expected):
    estimate = MotionEstimate(
        speed, 0, np.diag([(sigma / 2) ** 2, sigma**2]), np.zeros((2, 2)), 0, 0
    )
    assert estimate.motion_regime(stellar_ceiling_arcsec_per_hour=10 / (365.25 * 24)) is expected


def test_nonzero_speed_with_negative_lower_bound_is_stellar_compatible():
    speed, sigma = 0.002, 0.001
    estimate = MotionEstimate(speed, 0, np.eye(2) * sigma**2, np.zeros((2, 2)), 0, 0)
    assert speed - 3 * sigma < 0
    assert estimate.motion_regime() is MotionRegime.POSSIBLE_PROPER_MOTION


def test_named_default_ceiling_and_explicit_override():
    speed = 10.5 / (365.25 * 24)
    estimate = MotionEstimate(speed, 0, np.eye(2) * 1e-12, np.zeros((2, 2)), 0, 0)
    assert estimate.motion_regime() is MotionRegime.POSSIBLE_PROPER_MOTION
    assert (
        estimate.motion_regime(stellar_ceiling_arcsec_per_hour=10 / (365.25 * 24))
        is MotionRegime.ABOVE_STELLAR_CEILING
    )
