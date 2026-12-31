"""Pixel <-> sky coordinate helpers for SPHEREx Level 2 images (tracker task 5).

Conventions (checked against SPHEREx Level 2 headers; see the task 5 findings):

* Pixels are ZERO-BASED, as in NumPy and Astropy's ``pixel_to_world``: the centre
  of the first pixel is (0, 0). FITS keywords such as CRPIX are one-based, so FITS
  pixel ``CRPIX`` is zero-based pixel ``CRPIX - 1``.
* ``x`` is the FITS axis 1 (columns) and ``y`` is FITS axis 2 (rows), so a NumPy
  array is indexed ``image[y, x]``.
* Sky coordinates are ICRS, in degrees. RA is always returned in [0, 360).
* Positions use the celestial WCS. SPHEREx images also carry a spectral WCS
  under the alternate key ``W`` (local wavelength): ``spectral_wcs`` and
  ``wavelength_at`` read it, shared by A17 photometry and A19 spectra.
* SIP distortion terms in the header are kept, so positions include the optical
  distortion of the detector.
* Times come from ``DATE-AVG`` (exposure midpoint) in the scale named by
  ``TIMESYS``.
"""

from __future__ import annotations

import warnings

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.time import Time
from astropy.wcs import WCS, FITSFixedWarning

#: Agreed round-trip tolerance for pixel -> sky -> pixel, in pixels. At the
#: SPHEREx scale of about 6.14 arcsec per pixel this is about 0.006 arcsec, far
#: below the centroid uncertainties the tracker expects.
ROUND_TRIP_TOLERANCE_PIX = 1e-3


def celestial_wcs(header: fits.Header) -> WCS:
    """Return the celestial (RA/Dec) WCS of an image header, SIP distortion included.

    Raises ``ValueError`` if the header has no celestial axes or a frame other
    than ICRS.
    """
    with warnings.catch_warnings():
        # SPHEREx headers trigger harmless "fixed" notices (for example date formats).
        warnings.simplefilter("ignore", FITSFixedWarning)
        wcs = WCS(header).celestial
    if wcs.naxis != 2 or not wcs.has_celestial:
        raise ValueError("header has no celestial WCS")
    frame = (wcs.wcs.radesys or "ICRS").strip().upper()
    if frame != "ICRS":
        raise ValueError(f"expected an ICRS celestial frame, found {frame!r}")
    return wcs


def pixel_to_sky(wcs: WCS, x, y) -> SkyCoord:
    """Convert zero-based pixel positions to ICRS sky coordinates."""
    sky = wcs.pixel_to_world(np.asarray(x, dtype=float), np.asarray(y, dtype=float))
    return sky.icrs


def sky_to_pixel(wcs: WCS, sky: SkyCoord) -> tuple[np.ndarray, np.ndarray]:
    """Convert sky coordinates to zero-based pixel positions ``(x, y)``.

    A position the image cannot see gives NaN. Far from the image the SIP inversion
    can diverge, and the projection puts the opposite point of the sky on the image;
    both would return a plausible pixel, so each result is mapped back and compared.
    """
    x, y = wcs.world_to_pixel(sky.icrs)
    found = pixel_to_sky(wcs, x, y).separation(sky).arcsec < 1
    return np.where(found, x, np.nan), np.where(found, y, np.nan)


def round_trip_error_pix(wcs: WCS, x, y) -> np.ndarray:
    """Distance in pixels between (x, y) and the same points sent to the sky and back."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    x2, y2 = sky_to_pixel(wcs, pixel_to_sky(wcs, x, y))
    return np.hypot(x2 - x, y2 - y)


def observation_midpoint(header: fits.Header) -> Time:
    """Return the exposure midpoint (``DATE-AVG``) in the time scale named by ``TIMESYS``.

    Raises ``KeyError`` if ``DATE-AVG`` is missing, so a missing time is never
    silently replaced by another keyword.
    """
    if "DATE-AVG" not in header:
        raise KeyError("DATE-AVG (exposure midpoint) is missing from the header")
    scale = str(header.get("TIMESYS", "UTC")).strip().lower()
    return Time(header["DATE-AVG"], format="isot", scale=scale)


def local_pixel_solid_angle(wcs: WCS, x: float, y: float) -> u.Quantity:
    """Estimate the local sky area of a pixel using the celestial WCS Jacobian."""
    center = pixel_to_sky(wcs, x, y)
    neighbors = pixel_to_sky(wcs, [x + 0.5, x - 0.5, x, x], [y, y, y + 0.5, y - 0.5])
    east, north = center.spherical_offsets_to(neighbors)
    offsets = np.vstack([east.rad, north.rad])
    jacobian = np.column_stack([offsets[:, 0] - offsets[:, 1], offsets[:, 2] - offsets[:, 3]])
    return abs(np.linalg.det(jacobian)) * u.sr


def spectral_wcs(hdus: fits.HDUList, header: fits.Header) -> WCS | None:
    """The wavelength lookup WCS of an image, or None without ``WCS-WAVE``."""
    if "WCS-WAVE" not in hdus:
        return None
    header = header.copy()
    # SIP belongs to the celestial transform, not to the spectral lookup (as A17)
    for key in ("A_ORDER", "B_ORDER", "AP_ORDER", "BP_ORDER"):
        header.remove(key, ignore_missing=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", FITSFixedWarning)
        return WCS(header, hdus, key="W")


def wavelength_at(wave_wcs: WCS, x: float, y: float) -> tuple[float, float] | None:
    """Central wavelength and bandwidth (um) at zero-based pixel (x, y)."""
    values = wave_wcs.pixel_to_world_values(float(x), float(y))
    wavelength, bandwidth = (
        float((value * u.Unit(unit)).to_value(u.um))
        for value, unit in zip(values, wave_wcs.world_axis_units, strict=True)
    )
    if not (
        np.isfinite(wavelength) and np.isfinite(bandwidth) and wavelength > 0 and bandwidth > 0
    ):
        return None
    return wavelength, bandwidth


def observer_position_km(header: fits.Header) -> tuple[float, float, float] | None:
    """Spacecraft position (km, geocentric) at the exposure midpoint, or None.

    Level 2 IMAGE headers carry X_SC, Y_SC, Z_SC with XYZ_SC_SYSTEM = GEOCENTER.
    """
    if header.get("XYZ_SC_SYSTEM") != "GEOCENTER":
        return None
    try:
        position = tuple(float(header[k]) for k in ("X_SC", "Y_SC", "Z_SC"))
    except (KeyError, TypeError, ValueError):
        return None
    return position if np.all(np.isfinite(position)) else None
