"""Wavelength-aware spectra from many exposures (tracker task A19).

SPHEREx detectors see a different wavelength at each pixel (a linear variable
filter): on detector 2 of the l2b-v20 files the local central wavelength runs
from about 1.67 um at y = 0 to 1.09 um at y = 2039. A source observed in many
exposures, at different detector positions, therefore yields samples at
different wavelengths, and together they form its spectrum.

* **Metadata at the measured position.** Each sample's central wavelength and
  bandwidth come from the image's spectral lookup table (alternate WCS ``W``,
  extension ``WCS-WAVE``) evaluated at the pixel where that sample was
  measured, never at the image centre or a nominal band value.
* **Missing coverage is explicit.** An exposure where the aperture is masked,
  or the position is off the image, is still a sample: status ``masked`` or
  ``no_coverage``, with no flux (as ``source_measurement.value_status``).
* **Gaps stay unfilled.** The spectrum lists the wavelength intervals covered
  by measured samples and the gaps between them. Nothing is interpolated.

Fluxes come from A17 (``photometry.measure_fits_aperture``), in microjansky.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.time import Time
from astropy.wcs import WCS, FITSFixedWarning

from .photometry import ApertureError, ApertureReason, measure_fits_aperture
from .wcs import celestial_wcs, observation_midpoint, sky_to_pixel

PROVENANCE = "IMAGE alternate WCS W / WCS-WAVE, at the measured pixel"


@dataclass(frozen=True)
class SpectralSample:
    archive_id: str
    observation_time: Time
    x_pixel: float | None  # None when the position is off the image
    y_pixel: float | None
    wavelength_um: float | None
    bandwidth_um: float | None
    flux_ujy: float | None  # None unless measured
    flux_uncertainty_ujy: float | None
    status: str  # "measured", "masked" or "no_coverage"

    @property
    def interval_um(self) -> tuple[float, float] | None:
        if self.wavelength_um is None or self.bandwidth_um is None:
            return None
        half = self.bandwidth_um / 2
        return (self.wavelength_um - half, self.wavelength_um + half)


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


def spectral_sample(
    path: str | Path,
    position: SkyCoord,
    *,
    radius: float,
    annulus: tuple[float, float],
    correct_epsf: bool = False,
    archive_id: str | None = None,
) -> SpectralSample:
    """Measure one exposure of a source as a spectral sample.

    A masked aperture or a position off the image gives a sample with that
    status and no flux; other errors (bad inputs) are raised. Pass the stored
    ``archive_id`` when the local file was renamed; it defaults to the file name.
    """
    path = Path(path)
    with fits.open(path, lazy_load_hdus=True) as hdus:
        header = hdus["IMAGE"].header.copy()
        shape = (int(header["NAXIS2"]), int(header["NAXIS1"]))
        x, y = (float(v) for v in sky_to_pixel(celestial_wcs(header), position))
        on_image = np.isfinite(x) and np.isfinite(y)
        on_image = on_image and -0.5 <= x <= shape[1] - 0.5 and -0.5 <= y <= shape[0] - 0.5
        wave_wcs = spectral_wcs(hdus, header)
        local = wavelength_at(wave_wcs, x, y) if (wave_wcs is not None and on_image) else None
    archive_id = archive_id or path.name.removesuffix(".fits")
    time = observation_midpoint(header).utc
    try:
        m = measure_fits_aperture(
            path, position, radius=radius, annulus=annulus, correct_epsf=correct_epsf
        )
    except ApertureError as error:
        if error.reason is ApertureReason.INVALID_INPUT:
            raise
        status = "masked" if error.reason is ApertureReason.MASKED else "no_coverage"
        return SpectralSample(
            archive_id, time,
            x if on_image else None, y if on_image else None,
            *(local if local is not None else (None, None)),
            None, None, status,
        )  # fmt: skip
    flux = m.corrected_flux_ujy if m.corrected_flux_ujy is not None else m.flux_ujy
    error = (
        m.corrected_independent_pixel_uncertainty_ujy
        if m.corrected_flux_ujy is not None
        else m.independent_pixel_uncertainty_ujy
    )
    return SpectralSample(
        archive_id, time, x, y,
        *(local if local is not None else (None, None)),
        flux, error, "measured",
    )  # fmt: skip


@dataclass(frozen=True)
class Spectrum:
    samples: tuple[SpectralSample, ...]  # measured ones by wavelength, then the rest by time
    covered_um: tuple[tuple[float, float], ...]  # merged bandpasses of measured samples
    gaps_um: tuple[tuple[float, float], ...]  # uncovered stretches, never filled

    @property
    def measured(self) -> tuple[SpectralSample, ...]:
        return tuple(s for s in self.samples if s.status == "measured")

    @property
    def unmeasured(self) -> tuple[SpectralSample, ...]:
        return tuple(s for s in self.samples if s.status != "measured")


def assemble_spectrum(
    samples: list[SpectralSample], wanted_um: tuple[float, float] | None = None
) -> Spectrum:
    """Order samples by wavelength and list covered intervals and gaps.

    ``wanted_um`` (for example the detector's band) makes uncovered ends of
    that range explicit gaps too. Masked and no-coverage samples are kept but
    cover nothing.
    """
    measured = sorted(
        (s for s in samples if s.status == "measured" and s.interval_um is not None),
        key=lambda s: (s.wavelength_um, s.observation_time.mjd, s.archive_id),
    )
    chosen = {id(s) for s in measured}
    others = sorted(
        (s for s in samples if id(s) not in chosen),
        key=lambda s: (s.observation_time.mjd, s.archive_id),
    )
    covered: list[list[float]] = []
    for lo, hi in sorted(s.interval_um for s in measured):
        if covered and lo <= covered[-1][1]:
            covered[-1][1] = max(covered[-1][1], hi)
        else:
            covered.append([lo, hi])
    gaps = [(a[1], b[0]) for a, b in zip(covered, covered[1:], strict=False)]
    if wanted_um is not None:
        lo, hi = wanted_um
        if not covered:
            gaps = [(lo, hi)]
        else:
            if covered[0][0] > lo:
                gaps.insert(0, (lo, covered[0][0]))
            if covered[-1][1] < hi:
                gaps.append((covered[-1][1], hi))
    return Spectrum(
        tuple(measured) + tuple(others),
        tuple((a, b) for a, b in covered),
        tuple(gaps),
    )
