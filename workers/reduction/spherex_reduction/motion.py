"""Estimate apparent motion for an associated short arc (Task 22)."""

from dataclasses import dataclass
from enum import StrEnum

import numpy as np

from .association import (
    TangentPlane,
    TrackCandidate,
    chi_square,
    fit_constant_velocity,
    hours_between,
)

# Provisional stellar proper-motion ceiling, using a Julian year.
DEFAULT_STELLAR_CEILING_ARCSEC_PER_HOUR = 11 / (365.25 * 24)


class MotionRegime(StrEnum):
    POSSIBLE_PROPER_MOTION = "possible_proper_motion"
    ABOVE_STELLAR_CEILING = "above_stellar_ceiling"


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

    def motion_regime(
        self,
        *,
        stellar_ceiling_arcsec_per_hour: float = DEFAULT_STELLAR_CEILING_ARCSEC_PER_HOUR,
        sigma_multiplier: float = 3,
    ) -> MotionRegime:
        """Compare a conservative lower speed bound with the provisional stellar ceiling."""
        if not np.isfinite(stellar_ceiling_arcsec_per_hour) or stellar_ceiling_arcsec_per_hour <= 0:
            raise ValueError("Stellar rate ceiling must be finite and positive.")
        if not np.isfinite(sigma_multiplier) or sigma_multiplier <= 0:
            raise ValueError("Sigma multiplier must be finite and positive.")
        speed = np.hypot(self.east_arcsec_per_hour, self.north_arcsec_per_hour)
        # The largest principal-axis uncertainty bounds the speed error in any direction.
        sigma = np.sqrt(np.linalg.eigvalsh(self.rate_covariance)[-1])
        if speed - sigma_multiplier * sigma <= stellar_ceiling_arcsec_per_hour:
            return MotionRegime.POSSIBLE_PROPER_MOTION
        return MotionRegime.ABOVE_STELLAR_CEILING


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
    times = np.array([hours_between(detection, origin) for detection in detections])
    if not np.isfinite(times).all() or not 0 < times.max() <= max_span_hours:
        raise ValueError("Track time span is outside the validated motion range.")
    plane = TangentPlane(origin.ra_deg, origin.dec_deg)
    intercept, velocity, covariance = fit_constant_velocity(plane, detections, origin)
    residuals = np.array([plane.xy(detection) for detection in detections])
    residuals -= intercept + times[:, None] * velocity
    chi2 = sum(
        chi_square(offset, detection.sky_covariance_arcsec2)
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
