"""Test one comparable passband for departures from constant flux."""

from dataclasses import dataclass
from math import isfinite
from numbers import Integral

import numpy as np
from scipy.stats import chi2

from .light_curves import LightCurve, LightCurveStatus


@dataclass(frozen=True)
class ConstantFluxTest:
    sample_count: int
    mean_flux_ujy: float
    chi_squared: float
    degrees_of_freedom: int
    p_value: float


def assess_constant_flux(
    flux_ujy, uncertainty_ujy, *, min_epochs: int = 3
) -> ConstantFluxTest | None:
    """Return a chi-square test under independent, calibrated Gaussian errors.

    Supply signed measurements from distinct epochs in one comparable
    passband. The caller handles masks, missing epochs and upper limits.
    Return None for too few epochs or a statistic outside floating-point range.
    """
    if not isinstance(min_epochs, Integral) or min_epochs < 2:
        raise ValueError("Minimum epoch count must be an integer of at least two.")
    flux = np.asarray(flux_ujy, dtype=float)
    sigma = np.asarray(uncertainty_ujy, dtype=float)
    if flux.ndim != 1 or flux.shape != sigma.shape:
        raise ValueError("Flux and uncertainty must be equally sized one-dimensional arrays.")
    if not np.isfinite(flux).all() or not (np.isfinite(sigma) & (sigma > 0)).all():
        raise ValueError("Each measurement needs finite flux and positive finite uncertainty.")
    if flux.size < min_epochs:
        return None

    # Normalize before multiplying by flux so the weighted mean stays in range.
    weights = (sigma.min() / sigma) ** 2
    weights /= weights.sum()
    mean = float(weights @ flux)
    with np.errstate(over="ignore", invalid="ignore"):
        differences = flux - mean
        residuals = differences / sigma
        # Subtraction can overflow even when the standardized residual fits.
        overflow = ~np.isfinite(differences)
        residuals[overflow] = flux[overflow] / sigma[overflow] - mean / sigma[overflow]
        statistic = float(np.sum(residuals**2))
    if not np.isfinite(statistic):
        return None
    dof = flux.size - 1
    return ConstantFluxTest(flux.size, mean, statistic, dof, float(chi2.sf(statistic, dof)))


def assess_light_curve(
    curve: LightCurve, *, min_epochs: int = 3
) -> dict[str, ConstantFluxTest | None]:
    """Test each assigned passband using usable signed measurements.

    Limits, gaps and unassigned points are excluded. Multiple usable
    measurements from one archive product require an upstream selection.
    """
    if not isinstance(min_epochs, Integral) or min_epochs < 2:
        raise ValueError("Minimum epoch count must be an integer of at least two.")

    results = {}
    for passband, points in curve.passbands.items():
        archive_ids = set()
        fluxes = []
        uncertainties = []
        for point in points:
            if point.status is not LightCurveStatus.MEASURED:
                continue
            flux, sigma = point.flux_ujy, point.flux_uncertainty_ujy
            if (
                flux is None
                or sigma is None
                or not (isfinite(flux) and isfinite(sigma) and sigma > 0)
            ):
                continue
            if point.archive_id in archive_ids:
                raise ValueError(
                    f"Repeated observation {point.archive_id!r} in passband {passband!r}."
                )
            archive_ids.add(point.archive_id)
            fluxes.append(flux)
            uncertainties.append(sigma)
        results[passband] = assess_constant_flux(fluxes, uncertainties, min_epochs=min_epochs)
    return results
