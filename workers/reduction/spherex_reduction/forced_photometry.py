"""Provisional Gaussian limits for fixed-position aperture photometry."""

from collections.abc import Callable
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from statistics import NormalDist

from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.time import Time

from spherex_reduction.photometry import (
    ApertureError,
    ApertureMeasurement,
    ApertureReason,
    measure_fits_aperture,
)
from spherex_reduction.wcs import observation_midpoint


@dataclass(frozen=True)
class GaussianUpperLimit:
    flux_ujy: float
    sigma_multiplier: float

    @property
    def confidence(self) -> float:
        """Nominal one-sided Gaussian coverage."""
        return NormalDist().cdf(self.sigma_multiplier)


def gaussian_aperture_upper_limit(
    measurement: ApertureMeasurement, *, sigma_multiplier: float
) -> GaussianUpperLimit | None:
    """Compute max(0, signed flux) + k sigma using independent-pixel noise.

    The caller selects k and decides when to report a limit. For a corrected
    measurement, the corrected uncertainty must be available. Coverage is
    nominal under the assumed Gaussian noise model.
    """
    if not isfinite(sigma_multiplier) or sigma_multiplier <= 0:
        raise ValueError("The sigma multiplier must be finite and positive.")

    flux = measurement.flux_ujy
    sigma = measurement.independent_pixel_uncertainty_ujy
    if measurement.corrected_flux_ujy is not None:
        flux = measurement.corrected_flux_ujy
        sigma = measurement.corrected_independent_pixel_uncertainty_ujy

    if sigma is None or not isfinite(sigma) or sigma <= 0 or not isfinite(flux):
        return None
    limit = max(0.0, flux) + sigma_multiplier * sigma
    if not isfinite(limit):
        return None
    return GaussianUpperLimit(limit, sigma_multiplier)


@dataclass(frozen=True)
class FixedPositionMeasurement:
    aperture: ApertureMeasurement
    upper_limit: GaussianUpperLimit | None


def measure_fixed_position(
    path: str | Path,
    position: SkyCoord,
    *,
    radius: float,
    annulus: tuple[float, float],
    limit_sigma: float | None = None,
    correct_epsf: bool = False,
) -> FixedPositionMeasurement:
    """Measure a supplied sky position and optionally attach a nominal limit."""
    aperture = measure_fits_aperture(
        path, position, radius=radius, annulus=annulus, correct_epsf=correct_epsf
    )
    upper_limit = (
        None
        if limit_sigma is None
        else gaussian_aperture_upper_limit(aperture, sigma_multiplier=limit_sigma)
    )
    return FixedPositionMeasurement(aperture, upper_limit)


@dataclass(frozen=True)
class TrackPositionMeasurement:
    observation_time: Time
    position: SkyCoord
    measurement: FixedPositionMeasurement


def measure_track_position(
    path: str | Path,
    position_at: Callable[[Time], SkyCoord],
    *,
    radius: float,
    annulus: tuple[float, float],
    limit_sigma: float | None = None,
    correct_epsf: bool = False,
) -> TrackPositionMeasurement:
    """Measure a caller-validated trajectory at the FITS exposure midpoint.

    The caller supplies an ephemeris or validated track prediction. No
    trajectory fitting, extrapolation policy or trailing correction is applied.
    Aperture errors retain their typed masked/no-coverage/invalid-input reasons.
    """
    with fits.open(path, lazy_load_hdus=True) as hdus:
        midpoint = observation_midpoint(hdus["IMAGE"].header).utc
    position = position_at(midpoint)
    if not isinstance(position, SkyCoord) or not position.isscalar:
        raise ApertureError(
            ApertureReason.INVALID_INPUT, "Track prediction must return one scalar SkyCoord."
        )
    if not (isfinite(position.icrs.ra.deg) and isfinite(position.icrs.dec.deg)):
        raise ApertureError(
            ApertureReason.INVALID_INPUT, "Track prediction must have finite sky coordinates."
        )
    measurement = measure_fixed_position(
        path,
        position,
        radius=radius,
        annulus=annulus,
        limit_sigma=limit_sigma,
        correct_epsf=correct_epsf,
    )
    return TrackPositionMeasurement(midpoint, position, measurement)
