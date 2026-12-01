"""Fixed-position aperture photometry on original calibrated science pixels."""

from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.wcs import WCS

from spherex_reduction.fits_reader import FitsObservation, read_observation
from spherex_reduction.quality import flag_bits, reject_mask, sky_reject
from spherex_reduction.wcs import celestial_wcs, local_pixel_solid_angle, sky_to_pixel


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


def measure_aperture(
    observation: FitsObservation,
    position: SkyCoord,
    *,
    radius: float,
    annulus: tuple[float, float],
) -> ApertureMeasurement:
    """Sum background-subtracted pixels with centers inside the aperture.

    The result is an aperture sum without a PSF correction. Sky uses the
    mean of usable annulus pixels. A masked aperture is refused.
    """
    inner, outer = annulus
    if not (0 < radius < inner < outer and np.isfinite(outer)):
        raise ValueError("Expected positive, increasing aperture and annulus radii.")
    if not position.isscalar:
        raise ValueError("Expected a single sky position.")
    if observation.flags is None or observation.flags_header is None:
        raise ValueError("Aperture photometry requires FLAGS and its header.")
    unit = u.Unit(observation.science_header["BUNIT"])
    if not unit.is_equivalent(u.MJy / u.sr):
        raise ValueError("Expected calibrated surface brightness.")
    wcs = celestial_wcs(observation.science_header)
    x, y = map(float, sky_to_pixel(wcs, position))
    height, width = observation.science.shape
    if not (outer <= x <= width - 1 - outer and outer <= y <= height - 1 - outer):
        raise ValueError("Aperture and sky annulus must fit inside the image.")

    xx = np.arange(np.ceil(x - outer), np.floor(x + outer) + 1, dtype=int)
    yy = np.arange(np.ceil(y - outer), np.floor(y + outer) + 1, dtype=int)
    cut = np.ix_(yy, xx)
    distance = np.hypot(xx[None, :] - x, yy[:, None] - y)
    image, flags = observation.science[cut], observation.flags[cut]
    bits = flag_bits(observation.flags_header)
    if "MP_SOURCE" not in bits:
        raise ValueError("The FLAGS header must identify the known-source bit.")
    aperture = distance <= radius
    if not aperture.any() or np.any((~np.isfinite(image) | reject_mask(flags, bits)) & aperture):
        raise ValueError("The aperture has missing or unusable pixels.")
    sky = (distance >= inner) & (distance <= outer) & np.isfinite(image)
    sky &= ~reject_mask(flags, bits, reject=sky_reject(bits))
    if not sky.any():
        raise ValueError("No usable pixels in the sky annulus.")

    background = np.mean(image[sky], dtype=np.float64)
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
                total += (n_aperture / n_sky) ** 2 * variance[sky].sum(dtype=float)
                uncertainty = float(np.sqrt(total) * scale)
    return ApertureMeasurement(
        float(signal * scale),
        background * unit,
        radius,
        annulus,
        n_aperture,
        n_sky,
        uncertainty,
    )


def measure_fits_aperture(
    path: str | Path,
    position: SkyCoord,
    *,
    radius: float,
    annulus: tuple[float, float],
) -> ApertureMeasurement:
    """Measure a FITS aperture and include local spectral coordinates when present."""
    observation = read_observation(path)
    result = measure_aperture(observation, position, radius=radius, annulus=annulus)
    with fits.open(path, lazy_load_hdus=True) as hdus:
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
