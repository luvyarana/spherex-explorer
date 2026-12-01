"""Estimate apparent motion for an associated short arc (Task 22)."""

from dataclasses import dataclass

import numpy as np

from .association import TrackCandidate
from .motion_fit import TangentPlane, elapsed_hours, fit_constant_velocity, offset_chi_squared


@dataclass(frozen=True)
class MotionEstimate:
    east_arcsec_per_hour: float
    north_arcsec_per_hour: float
    rate_covariance: np.ndarray
    residuals_arcsec: np.ndarray
    chi2: float
    dof: int

    @property
    def provisional(self) -> bool:
        """Two epochs constrain velocity but cannot test the linear model."""
        return self.dof == 0


def estimate_motion(track: TrackCandidate, *, max_span_hours: float) -> MotionEstimate:
    """Fit constant tangent-plane velocity within a caller-validated time span.

    Residuals follow the input member order. Rates describe apparent sky
    motion and do not identify the object's physical class.
    """
    if not np.isfinite(max_span_hours) or max_span_hours <= 0:
        raise ValueError("Maximum validated span must be finite and positive.")
    detections = [member.detection for member in track.members]
    if len(detections) < 2:
        raise ValueError("Motion requires at least two detections.")
    origin = min(detections, key=lambda detection: detection.observation_time)
    times = np.array([elapsed_hours(detection, origin) for detection in detections])
    if not np.isfinite(times).all() or not 0 < times.max() <= max_span_hours:
        raise ValueError("Track time span is outside the validated motion range.")
    plane = TangentPlane(origin.ra_deg, origin.dec_deg)
    intercept, velocity, covariance = fit_constant_velocity(plane, detections, origin)
    residuals = np.array([plane.xy(detection) for detection in detections])
    residuals -= intercept + times[:, None] * velocity
    chi2 = sum(
        offset_chi_squared(offset, detection.sky_covariance_arcsec2)
        for offset, detection in zip(residuals, detections, strict=True)
    )
    return MotionEstimate(
        float(velocity[0]),
        float(velocity[1]),
        covariance[2:, 2:],
        residuals,
        chi2,
        2 * len(detections) - 4,
    )
