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
from .spectral_comparison import RESPONSE, SpectralMeasurement, compatibility, exposure_identity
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
    comparison_measurement: SpectralMeasurement | None = None


def measure_light_curve_point(
    path: str | Path,
    position: SkyCoord,
    *,
    passband_key: str | None,
    radius: float,
    annulus: tuple[float, float],
    limit_sigma: float | None = None,
    correct_epsf: bool = False,
    data_release: str | None = None,
    archive_id: str | None = None,
) -> LightCurvePoint:
    """Measure an epoch. Supply the archive release to enable automatic comparison.

    Pass the stored ``archive_id`` when the local file was renamed; it
    defaults to the file name.
    """
    path = Path(path)
    with fits.open(path, lazy_load_hdus=True) as hdus:
        midpoint = observation_midpoint(hdus["IMAGE"].header).utc
    fields = {
        "archive_id": archive_id or path.name.removesuffix(".fits"),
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
    flux = aperture.corrected_flux_ujy if corrected else aperture.flux_ujy
    uncertainty = (
        aperture.corrected_independent_pixel_uncertainty_ujy
        if corrected
        else aperture.independent_pixel_uncertainty_ujy
    )
    comparison = None
    if data_release and aperture.wavelength_um is not None and aperture.bandwidth_um is not None:
        detector, calibration = exposure_identity(path)
        if "unknown" not in calibration.split("/"):
            comparison = SpectralMeasurement(
                archive_id=fields["archive_id"],
                detector=detector,
                calibration=f"{data_release}/{calibration}",
                method="aperture",
                aperture_radius_pix=radius,
                epsf_corrected=corrected,
                flux_unit="uJy",
                value_status="measured",
                wavelength_source="local_response",
                wavelength_um=aperture.wavelength_um,
                bandwidth_um=aperture.bandwidth_um,
                flux=flux,
                flux_uncertainty=uncertainty,
            )
    return LightCurvePoint(
        **fields,
        status=LightCurveStatus.UPPER_LIMIT if limit is not None else LightCurveStatus.MEASURED,
        flux_ujy=flux,
        flux_uncertainty_ujy=uncertainty,
        upper_limit_ujy=limit.flux_ujy if limit is not None else None,
        limit_sigma=limit.sigma_multiplier if limit is not None else None,
        limit_confidence=limit.confidence if limit is not None else None,
        flux_method="epsf_corrected_aperture" if corrected else "aperture",
        wavelength_um=aperture.wavelength_um,
        bandwidth_um=aperture.bandwidth_um,
        wavelength_provenance=aperture.wavelength_provenance,
        response_provenance=aperture.response_provenance or (RESPONSE if comparison else None),
        comparison_measurement=comparison,
    )


@dataclass(frozen=True)
class LightCurve:
    passbands: dict[str, tuple[LightCurvePoint, ...]]
    unassigned: tuple[LightCurvePoint, ...]


def assemble_light_curve(points: Iterable[LightCurvePoint]) -> LightCurve:
    """Group explicit keys, measurements, and limits with pairwise A20 compatibility.

    Keep masked and uncovered epochs in time order. Missing passband metadata
    leaves a point unassigned, so it cannot be mistaken for a comparable sample.
    """
    groups = defaultdict(list)
    automatic = []
    unassigned = []
    for point in sorted(points, key=lambda p: (p.observation_time, p.archive_id, p.plane_selector)):
        if point.passband_key:
            groups[point.passband_key].append(point)
        elif (
            point.status in (LightCurveStatus.MEASURED, LightCurveStatus.UPPER_LIMIT)
            and point.comparison_measurement is not None
        ):
            for members in automatic:
                if all(
                    compatibility(
                        point.comparison_measurement, member.comparison_measurement
                    ).compatible
                    for member in members
                ):
                    members.append(point)
                    break
            else:
                automatic.append([point])
        else:
            unassigned.append(point)
    for index, members in enumerate(automatic, start=1):
        key = f"auto:{index:03d}"  # zero-padded so auto:010 sorts after auto:002
        while key in groups:
            key += ":auto"
        groups[key] = members
    return LightCurve(
        {key: tuple(value) for key, value in sorted(groups.items())}, tuple(unassigned)
    )
