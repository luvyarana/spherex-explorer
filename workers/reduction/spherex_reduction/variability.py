"""Test one comparable passband for departures from constant flux."""

from dataclasses import dataclass
from numbers import Integral
from typing import TYPE_CHECKING

import numpy as np
from scipy.stats import chi2

if TYPE_CHECKING:
    from collections.abc import Iterable

    from .light_curves import LightCurve, LightCurvePoint


@dataclass(frozen=True)
class ConstantFluxTest:
    sample_count: int
    mean_flux_ujy: float
    chi_squared: float
    degrees_of_freedom: int
    p_value: float
    mean_flux_uncertainty_ujy: float


def assess_light_curve(
    light_curve: "LightCurve", *, min_epochs: int = 3
) -> dict[str, ConstantFluxTest | None]:
    """Assess each A21 passband separately; retain None for insufficient series.

    Unassigned points have no validated passband and are excluded.
    """
    # Validate even when the light curve contains no passband groups.
    if not isinstance(min_epochs, Integral) or min_epochs < 2:
        raise ValueError("Minimum epoch count must be an integer of at least two.")
    return {
        key: assess_passband_series(points, min_epochs=min_epochs)
        for key, points in light_curve.passbands.items()
    }


def assess_passband_series(
    points: "Iterable[LightCurvePoint]", *, min_epochs: int = 3
) -> ConstantFluxTest | None:
    """Test one upstream-validated A21 passband series.

    Exclude limits, gaps and measurements without usable uncertainties.
    Reject duplicate observations so repeated rows cannot inflate evidence.
    Passband compatibility remains the responsibility of A21 grouping.
    """
    flux, sigma = [], []
    seen = set()
    for point in points:
        if point.status != "measured":
            continue
        uncertainty = point.flux_uncertainty_ujy
        if uncertainty is None or not np.isfinite(uncertainty) or uncertainty <= 0:
            continue
        if point.flux_ujy is None or not np.isfinite(point.flux_ujy):
            raise ValueError("Measured points with usable uncertainty require finite flux.")
        if point.archive_id in seen:
            raise ValueError("A passband series must contain distinct observations.")
        seen.add(point.archive_id)
        flux.append(point.flux_ujy)
        sigma.append(uncertainty)
    return assess_constant_flux(flux, sigma, min_epochs=min_epochs)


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
    mean_uncertainty = float(sigma.min() / np.sqrt(weights.sum()))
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
    return ConstantFluxTest(
        flux.size, mean, statistic, dof, float(chi2.sf(statistic, dof)), mean_uncertainty
    )
