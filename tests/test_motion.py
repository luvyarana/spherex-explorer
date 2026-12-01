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
