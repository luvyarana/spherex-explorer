"""Group fixed-source epoch measurements by explicitly comparable passband."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.time import Time

from .forced_photometry import measure_fixed_position
from .photometry import ApertureError, ApertureReason
from .wcs import observation_midpoint


class LightCurveStatus(StrEnum):
    MEASURED = "measured"
    UPPER_LIMIT = "upper_limit"
    MASKED = "masked"
    NO_COVERAGE = "no_coverage"


@dataclass(frozen=True)
class LightCurvePoint:
    archive_id: str
    plane_selector: str
    observation_time: Time
    passband_key: str | None
    status: LightCurveStatus
    flux_ujy: float | None = None
    flux_uncertainty_ujy: float | None = None
    upper_limit_ujy: float | None = None
    limit_sigma: float | None = None
    flux_method: str | None = None
    wavelength_um: float | None = None
    bandwidth_um: float | None = None
    wavelength_provenance: str | None = None
    response_provenance: str | None = None
    limit_confidence: float | None = None  # nominal one-sided Gaussian probability


def measure_light_curve_point(
    path: str | Path,
    position: SkyCoord,
    *,
    passband_key: str | None,
    radius: float,
    annulus: tuple[float, float],
    limit_sigma: float | None = None,
    correct_epsf: bool = False,
) -> LightCurvePoint:
    """Measure an epoch using a caller-validated passband assignment, if available."""
    path = Path(path)
    with fits.open(path, lazy_load_hdus=True) as hdus:
        midpoint = observation_midpoint(hdus["IMAGE"].header).utc
    fields = {
        "archive_id": path.name.removesuffix(".fits"),
        "plane_selector": "primary",
        "observation_time": midpoint,
        "passband_key": passband_key,
    }
    try:
        result = measure_fixed_position(
            path,
            position,
            radius=radius,
            annulus=annulus,
            limit_sigma=limit_sigma,
            correct_epsf=correct_epsf,
        )
    except ApertureError as error:
        if error.reason is ApertureReason.INVALID_INPUT:
            raise
        return LightCurvePoint(**fields, status=LightCurveStatus(error.reason.value))

    aperture = result.aperture
    corrected = aperture.corrected_flux_ujy is not None
    limit = result.upper_limit
    fields["plane_selector"] = aperture.plane_selector
    return LightCurvePoint(
        **fields,
        status=LightCurveStatus.UPPER_LIMIT if limit is not None else LightCurveStatus.MEASURED,
        flux_ujy=aperture.corrected_flux_ujy if corrected else aperture.flux_ujy,
        flux_uncertainty_ujy=(
            aperture.corrected_independent_pixel_uncertainty_ujy
            if corrected
            else aperture.independent_pixel_uncertainty_ujy
        ),
        upper_limit_ujy=limit.flux_ujy if limit is not None else None,
        limit_sigma=limit.sigma_multiplier if limit is not None else None,
        limit_confidence=limit.confidence if limit is not None else None,
        flux_method="epsf_corrected_aperture" if corrected else "aperture",
        wavelength_um=aperture.wavelength_um,
        bandwidth_um=aperture.bandwidth_um,
        wavelength_provenance=aperture.wavelength_provenance,
        response_provenance=aperture.response_provenance,
    )


@dataclass(frozen=True)
class LightCurve:
    passbands: dict[str, tuple[LightCurvePoint, ...]]
    unassigned: tuple[LightCurvePoint, ...]


def assemble_light_curve(points: Iterable[LightCurvePoint]) -> LightCurve:
    """Assemble one source's points, grouping only equal known passband keys.

    Keep masked and uncovered epochs in time order. Missing passband metadata
    leaves a point unassigned, so it cannot be mistaken for a comparable sample.
    """
    groups = defaultdict(list)
    unassigned = []
    for point in sorted(points, key=lambda p: (p.observation_time, p.archive_id, p.plane_selector)):
        if point.passband_key:
            groups[point.passband_key].append(point)
        else:
            unassigned.append(point)
    return LightCurve(
        {key: tuple(value) for key, value in sorted(groups.items())}, tuple(unassigned)
    )
