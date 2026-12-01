"""Shared tangent-plane fit for association and motion estimation."""

import numpy as np

from .epoch_detections import ARCSEC_PER_RAD, EpochDetection, _local_frame
from .footprint import unit_vectors


class TangentPlane:
    """Gnomonic coordinates (arcsec, east and north) around one sky position."""

    def __init__(self, ra: float, dec: float) -> None:
        self.centre = unit_vectors(ra, dec)
        self.east, self.north = _local_frame(self.centre)

    def xy(self, d: EpochDetection) -> np.ndarray:
        v = unit_vectors(d.ra_deg, d.dec_deg)
        w = v @ self.centre
        return np.array([v @ self.east, v @ self.north]) / w * ARCSEC_PER_RAD


def elapsed_hours(d: EpochDetection, t0: EpochDetection) -> float:
    return (d.observation_time - t0.observation_time).to_value("hour")


def offset_chi_squared(offset: np.ndarray, cov: np.ndarray) -> float:
    return float(offset @ np.linalg.solve(cov, offset))


def fit_constant_velocity(plane: TangentPlane, members: list[EpochDetection], t0: EpochDetection):
    """Weighted least squares for p(t) = p0 + v t; returns p0, v, covariance of (p0, v)."""
    a_rows, b_rows, w_blocks = [], [], []
    for d in members:
        t = elapsed_hours(d, t0)
        a_rows.append(np.array([[1, 0, t, 0], [0, 1, 0, t]], dtype=float))
        b_rows.append(plane.xy(d))
        w_blocks.append(np.linalg.inv(d.sky_covariance_arcsec2))
    normal = sum(a.T @ w @ a for a, w in zip(a_rows, w_blocks, strict=True))
    rhs = sum(a.T @ w @ b for a, w, b in zip(a_rows, w_blocks, b_rows, strict=True))
    params_cov = np.linalg.inv(normal)
    params = params_cov @ rhs
    return params[:2], params[2:], params_cov


def predict_position(params, params_cov, t: float) -> tuple[np.ndarray, np.ndarray]:
    a = np.array([[1, 0, t, 0], [0, 1, 0, t]], dtype=float)
    return a @ np.concatenate(params), a @ params_cov @ a.T
