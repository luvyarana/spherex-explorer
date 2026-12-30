"""Source centroids and photometry by PSF fitting (tracker task 19).

Each source near a starting position is fitted with a PSF model, giving its
centroid, its total flux and their uncertainties together:

* **Model.** The detector's embedded ePSF (the zone nearest each source, as in
  A17) when the product carries an ``EPSF`` extension; otherwise a circular
  Gaussian of the given FWHM (fixtures).
* **Data.** The calibrated science plane. Pixels rejected by the quality
  policy (task 9) are masked. The per-pixel error is the square root of the
  variance in the science unit. A local background is the median of an
  annulus, as in A17.
* **Blends.** Sources closer than ``blend_separation_pix`` are grouped and
  fitted simultaneously. Each keeps its own measurement, with ``group_id``
  and ``blended = True``, so blends stay identifiable instead of being merged.
* **Units.** Flux is converted to microjansky with the local pixel solid angle
  (decision 2). The centroid covariance (x_err^2, 0, y_err^2) feeds A12's
  epoch detection records.

Proposed bias limits at the reference SNR of 20 (to agree with Sainy):
``MAX_POSITION_BIAS_PIX = 0.05`` (median offset per axis) and
``MAX_FLUX_BIAS = 0.02`` (median fractional flux error).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from astropy import units as u
from astropy.io import fits
from astropy.table import QTable
from photutils import use_future_column_names
from photutils.background import LocalBackground, MedianBackground
from photutils.psf import CircularGaussianPRF, PSFPhotometry, SourceGrouper

from .fits_reader import FitsObservation
from .quality import flag_bits, reject_mask
from .wcs import celestial_wcs, local_pixel_solid_angle

REFERENCE_SNR = 20.0
MAX_POSITION_BIAS_PIX = 0.05
MAX_FLUX_BIAS = 0.02


@dataclass(frozen=True)
class SourceMeasurement:
    x_pixel: float
    y_pixel: float
    x_err_pix: float | None
    y_err_pix: float | None
    flux_ujy: float
    flux_uncertainty_ujy: float | None
    local_background: float  # science unit
    group_id: int
    group_size: int
    fit_flags: int  # photutils fit flags; 0 = clean
    model: str  # "epsf" or "gaussian"

    @property
    def blended(self) -> bool:
        return self.group_size > 1

    @property
    def pixel_covariance(self) -> tuple[float, float, float] | None:
        if self.x_err_pix is None or self.y_err_pix is None:
            return None
        return (self.x_err_pix**2, 0.0, self.y_err_pix**2)

    @property
    def snr(self) -> float | None:
        if not self.flux_uncertainty_ujy:
            return None
        return self.flux_ujy / self.flux_uncertainty_ujy


def _finite(value) -> float | None:
    value = float(value)
    return value if np.isfinite(value) else None


def _background_flux_variance(model, x, y, fit_size, mask, variance, annulus) -> float | None:
    """Flux variance from the uncertainty of the local background.

    The fit subtracts the annulus median as if it were exact. If it is off by
    db, the fitted flux moves by -db * sum(P) / sum(P^2), with P the unit-flux
    PSF over the fit box. The median of n independent pixels has variance
    (pi / 2) * sigma^2 / n.
    """
    ny, nx = mask.shape
    half = fit_size // 2
    cx, cy = int(round(x)), int(round(y))
    yy, xx = np.mgrid[cy - half : cy + half + 1, cx - half : cx + half + 1]
    inside = (xx >= 0) & (xx < nx) & (yy >= 0) & (yy < ny)
    unit_psf = model.copy()
    unit_psf.flux = 1.0
    unit_psf.x_0, unit_psf.y_0 = x, y
    p = np.where(inside, unit_psf(xx, yy), 0.0)
    p = p[inside & ~mask[np.clip(yy, 0, ny - 1), np.clip(xx, 0, nx - 1)]]
    reach = int(np.ceil(annulus[1])) + 1  # a cutout, not the whole image
    y0, y1 = max(cy - reach, 0), min(cy + reach + 1, ny)
    x0, x1 = max(cx - reach, 0), min(cx + reach + 1, nx)
    if y0 >= y1 or x0 >= x1:  # the fit drifted off the image
        return None
    gy, gx = np.mgrid[y0:y1, x0:x1]
    r = np.hypot(gx - x, gy - y)
    ring = (r >= annulus[0]) & (r <= annulus[1]) & ~mask[y0:y1, x0:x1]
    if not ring.any() or not np.sum(p**2) > 0:
        return None
    sky_variance = float(np.median(variance[y0:y1, x0:x1][ring]))
    leverage = float(np.sum(p) / np.sum(p**2))
    return leverage**2 * (np.pi / 2) * sky_variance / int(ring.sum())


def measure_sources(
    observation: FitsObservation,
    positions: list[tuple[float, float]],
    *,
    fwhm_pix: float = 2.0,
    epsf: fits.BinTableHDU | None = None,
    fit_size: int = 7,
    blend_separation_pix: float = 4.0,
    annulus: tuple[float, float] = (6.0, 10.0),
) -> list[SourceMeasurement]:
    """Fit every source starting from ``positions`` (zero-based x, y pixels)."""
    if not positions:
        return []
    science = np.asarray(observation.science, dtype=float)
    unit = u.Unit(observation.science_header["BUNIT"])
    if not unit.is_equivalent(u.MJy / u.sr):
        raise ValueError("expected calibrated surface brightness")
    mask = ~np.isfinite(science)
    if observation.flags is not None and observation.flags_header is not None:
        mask |= reject_mask(observation.flags, flag_bits(observation.flags_header))
    error = None
    variance = None
    if observation.variance is not None and observation.variance_header is not None:
        variance_unit = u.Unit(observation.variance_header.get("BUNIT", ""), parse_strict="silent")
        if variance_unit.is_equivalent(unit**2):
            variance = observation.variance * variance_unit.to(unit**2)
            mask |= ~(np.isfinite(variance) & (variance > 0))
            error = np.sqrt(np.where(mask, 1.0, variance))

    x0 = np.array([p[0] for p in positions], dtype=float)
    y0 = np.array([p[1] for p in positions], dtype=float)
    if epsf is not None:
        from .epsf import local_epsf

        # each source is fitted with the ePSF of its own zone, so sources are fitted
        # in one batch per zone. shortcut: a blend split by a zone boundary is fitted
        # as two groups; zones span hundreds of pixels, so revisit if that shows up.
        zones = [local_epsf(epsf, x, y) for x, y in zip(x0, y0, strict=True)]
        batches: dict[tuple[int, int], list[int]] = {}
        for i, zone in enumerate(zones):
            batches.setdefault((zone.bin_x, zone.bin_y), []).append(i)
        plan = [(idx, zones[idx[0]].model.copy(), "epsf") for idx in batches.values()]
    else:
        plan = [(list(range(len(x0))), CircularGaussianPRF(fwhm=fwhm_pix), "gaussian")]

    fitted = [None] * len(x0)  # (table row, model, model name, group-id offset)
    group_offset = 0
    for idx, model, model_name in plan:
        with use_future_column_names():
            photometry = PSFPhotometry(
                model,
                (fit_size, fit_size),
                grouper=SourceGrouper(blend_separation_pix),
                aperture_radius=fwhm_pix * 1.5,
                local_bkg_estimator=LocalBackground(*annulus, bkg_estimator=MedianBackground()),
            )
            table = photometry(
                np.where(mask, 0.0, science),
                mask=mask,
                error=error,
                init_params=QTable({"x": x0[idx], "y": y0[idx]}),
            )
        for row in table:  # ids follow init_params order, from 1
            fitted[idx[int(row["id"]) - 1]] = (row, model, model_name, group_offset)
        group_offset += int(np.max(table["group_id"]))

    wcs = celestial_wcs(observation.science_header)
    results = []
    for row, model, model_name, group_offset in fitted:
        x, y = float(row["x_fit"]), float(row["y_fit"])
        # PSF flux is the sum over pixels of surface brightness: times the
        # local pixel solid angle gives a flux density
        scale = (unit * local_pixel_solid_angle(wcs, x, y)).to_value(u.uJy)
        flux_err = _finite(row["flux_err"]) if error is not None else None
        if flux_err is not None:
            extra = _background_flux_variance(model, x, y, fit_size, mask, variance, annulus)
            flux_err = None if extra is None else float(np.sqrt(flux_err**2 + extra))
        results.append(
            SourceMeasurement(
                x_pixel=x,
                y_pixel=y,
                x_err_pix=_finite(row["x_err"]) if error is not None else None,
                y_err_pix=_finite(row["y_err"]) if error is not None else None,
                flux_ujy=float(row["flux_fit"]) * scale,
                flux_uncertainty_ujy=None if flux_err is None else flux_err * scale,
                local_background=float(row["local_bkg"]),
                group_id=group_offset + int(row["group_id"]),
                group_size=int(row["group_size"]),
                fit_flags=int(row["flags"]),
                model=model_name,
            )
        )
    return results
