"""Fixed-position aperture photometry on original calibrated science pixels."""

from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.wcs import WCS

from spherex_reduction.fits_reader import FitsObservation, read_observation
from spherex_reduction.quality import flag_bits, reject_mask, sky_reject
from spherex_reduction.wcs import celestial_wcs, local_pixel_solid_angle, sky_to_pixel


class ApertureReason(StrEnum):
    MASKED = "masked"
    NO_COVERAGE = "no_coverage"
    INVALID_INPUT = "invalid_input"


class ApertureError(ValueError):
    """A measurement failure with a reason suitable for callers to inspect."""

    def __init__(self, reason: ApertureReason, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class ApertureMeasurement:
    flux_ujy: float
    background: u.Quantity
    aperture_radius_pix: float
    sky_annulus_pix: tuple[float, float]
    aperture_pixels: int
    sky_pixels: int
    independent_pixel_uncertainty_ujy: float | None
    plane_selector: str = "primary"
    wavelength_um: float | None = None
    bandwidth_um: float | None = None
    wavelength_provenance: str | None = None
    response_provenance: str | None = None
    epsf_throughput: float | None = None
    epsf_zone: tuple[int, int] | None = None
    corrected_flux_ujy: float | None = None
    corrected_independent_pixel_uncertainty_ujy: float | None = None


def measure_aperture(
    observation: FitsObservation,
    position: SkyCoord,
    *,
    radius: float,
    annulus: tuple[float, float],
    epsf: fits.BinTableHDU | None = None,
) -> ApertureMeasurement:
    """Sum background-subtracted pixels with centers inside the aperture.

    The result is an aperture sum without a PSF correction. Sky uses the
    median of usable annulus pixels. A masked aperture is refused.
    Pass the full-detector EPSF extension for a separate model-corrected
    estimate. Its uncertainty excludes uncertainty in the ePSF itself.
    """
    if len(annulus) != 2:
        raise ApertureError(ApertureReason.INVALID_INPUT, "Expected two annulus radii.")
    inner, outer = annulus
    if not (0 < radius < inner < outer and np.isfinite(outer)):
        raise ApertureError(
            ApertureReason.INVALID_INPUT,
            "Expected positive, increasing aperture and annulus radii.",
        )
    if not position.isscalar:
        raise ApertureError(ApertureReason.INVALID_INPUT, "Expected a single sky position.")
    if observation.flags is None or observation.flags_header is None:
        raise ApertureError(
            ApertureReason.INVALID_INPUT, "Aperture photometry requires FLAGS and its header."
        )
    unit = u.Unit(observation.science_header.get("BUNIT", ""), parse_strict="silent")
    if not unit.is_equivalent(u.MJy / u.sr):
        raise ApertureError(ApertureReason.INVALID_INPUT, "Expected calibrated surface brightness.")
    wcs = celestial_wcs(observation.science_header)
    x, y = map(float, sky_to_pixel(wcs, position))
    height, width = observation.science.shape
    if not (outer <= x <= width - 1 - outer and outer <= y <= height - 1 - outer):
        raise ApertureError(
            ApertureReason.NO_COVERAGE, "Aperture and sky annulus must fit inside the image."
        )

    xx = np.arange(np.ceil(x - outer), np.floor(x + outer) + 1, dtype=int)
    yy = np.arange(np.ceil(y - outer), np.floor(y + outer) + 1, dtype=int)
    cut = np.ix_(yy, xx)
    distance = np.hypot(xx[None, :] - x, yy[:, None] - y)
    image, flags = observation.science[cut], observation.flags[cut]
    bits = flag_bits(observation.flags_header)
    if "MP_SOURCE" not in bits:
        raise ApertureError(
            ApertureReason.INVALID_INPUT, "The FLAGS header must identify the known-source bit."
        )
    aperture = distance <= radius
    if not aperture.any():
        raise ApertureError(ApertureReason.NO_COVERAGE, "No pixel centers in the aperture.")
    if np.any((~np.isfinite(image) | reject_mask(flags, bits)) & aperture):
        raise ApertureError(ApertureReason.MASKED, "The aperture has missing or unusable pixels.")
    sky = (distance >= inner) & (distance <= outer) & np.isfinite(image)
    sky &= ~reject_mask(flags, bits, reject=sky_reject(bits))
    if not sky.any():
        raise ApertureError(ApertureReason.MASKED, "No usable pixels in the sky annulus.")

    background = np.median(image[sky].astype(float))
    signal = np.sum(image[aperture] - background, dtype=np.float64)
    scale = (unit * local_pixel_solid_angle(wcs, x, y)).to_value(u.uJy)
    n_aperture, n_sky = int(aperture.sum()), int(sky.sum())
    uncertainty = None
    if observation.variance is not None and observation.variance_header is not None:
        variance_unit = u.Unit(observation.variance_header.get("BUNIT", ""), parse_strict="silent")
        if variance_unit.is_equivalent(unit**2):
            variance = observation.variance[cut] * variance_unit.to(unit**2)
            selected = variance[aperture | sky]
            if np.all(np.isfinite(selected) & (selected > 0)):
                total = variance[aperture].sum(dtype=float)
                total += (np.pi / 2) * (n_aperture / n_sky) ** 2 * variance[sky].sum(dtype=float)
                uncertainty = float(np.sqrt(total) * scale)
    result = ApertureMeasurement(
        float(signal * scale),
        background * unit,
        radius,
        annulus,
        n_aperture,
        n_sky,
        uncertainty,
    )

    if epsf is None:
        return result

    from spherex_reduction.epsf import local_epsf

    local = local_epsf(epsf, x, y)
    model = local.model
    bounds = model.bounding_box
    (y_min, y_max), (x_min, x_max) = bounds.bounding_box(order="C")
    model_x = np.arange(np.ceil(x_min), np.floor(x_max) + 1)
    model_y = np.arange(np.ceil(y_min), np.floor(y_max) + 1)
    total_signal = model(model_x[None, :], model_y[:, None]).sum()
    model_cut = model(xx[None, :], yy[:, None])
    recovered_signal = model_cut[aperture].sum() - n_aperture * np.median(model_cut[sky])
    if not (
        np.isfinite(total_signal)
        and np.isfinite(recovered_signal)
        and total_signal > 0
        and recovered_signal > 0
    ):
        raise ApertureError(
            ApertureReason.INVALID_INPUT, "The local ePSF has no usable aperture throughput."
        )
    throughput = float(recovered_signal / total_signal)
    return replace(
        result,
        epsf_throughput=throughput,
        epsf_zone=(local.bin_x, local.bin_y),
        corrected_flux_ujy=result.flux_ujy / throughput,
        corrected_independent_pixel_uncertainty_ujy=(
            None if uncertainty is None else uncertainty / throughput
        ),
    )


def measure_fits_aperture(
    path: str | Path,
    position: SkyCoord,
    *,
    radius: float,
    annulus: tuple[float, float],
    correct_epsf: bool = False,
) -> ApertureMeasurement:
    """Measure a FITS aperture and include local spectral coordinates when present."""
    observation = read_observation(path)
    with fits.open(path, lazy_load_hdus=True) as hdus:
        if correct_epsf and "EPSF" not in hdus:
            raise ApertureError(
                ApertureReason.INVALID_INPUT,
                "Aperture correction requires an embedded EPSF extension.",
            )
        result = measure_aperture(
            observation,
            position,
            radius=radius,
            annulus=annulus,
            epsf=hdus["EPSF"] if correct_epsf else None,
        )
        if "WCS-WAVE" not in hdus:
            return result
        header = observation.science_header.copy()
        x, y = sky_to_pixel(celestial_wcs(header), position)
        # SIP belongs to the celestial transform, not the spectral lookup.
        for key in ("A_ORDER", "B_ORDER", "AP_ORDER", "BP_ORDER"):
            header.remove(key, ignore_missing=True)
        spectral_wcs = WCS(header, hdus, key="W")
        wavelength, bandwidth = spectral_wcs.pixel_to_world_values(x, y)
        wavelength_um, bandwidth_um = (
            float((value * u.Unit(unit)).to_value(u.um))
            for value, unit in zip(
                (wavelength, bandwidth), spectral_wcs.world_axis_units, strict=True
            )
        )
    if not all(np.isfinite(value) and value > 0 for value in (wavelength_um, bandwidth_um)):
        return result
    return replace(
        result,
        wavelength_um=wavelength_um,
        bandwidth_um=bandwidth_um,
        wavelength_provenance="IMAGE alternate WCS W / WCS-WAVE",
    )
