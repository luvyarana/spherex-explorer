"""Tests for PSF-fit centroids and photometry (task 19).

Sources are injected with the same circular Gaussian PRF the fit uses, at known
sub-pixel positions and fluxes, on a noisy calibrated frame with a TAN WCS. At
the reference SNR the median position and flux errors must meet the proposed
bias limits, and the reported uncertainties must match the real scatter.
"""

import numpy as np
import pytest
from astropy import units as u
from astropy.io import fits
from astropy.wcs import WCS
from photutils.psf import CircularGaussianPRF

from spherex_reduction import source_photometry
from spherex_reduction.fits_reader import FitsObservation
from spherex_reduction.source_photometry import (
    MAX_FLUX_BIAS,
    MAX_POSITION_BIAS_PIX,
    REFERENCE_SNR,
    measure_sources,
)
from spherex_reduction.wcs import celestial_wcs, local_pixel_solid_angle

N = 220
FWHM = 2.0
SIGMA = 0.02  # MJy/sr per pixel
SKY = 0.22
# optimal SNR of a Gaussian PSF: flux / (sigma * sqrt(4 pi s^2)), s = FWHM / 2.355
FLUX_AT_REFERENCE = REFERENCE_SNR * SIGMA * np.sqrt(4 * np.pi * (FWHM / 2.3548) ** 2)


def frame(sources, seed=0, variance=True, flags=None):
    """A calibrated frame with Gaussian sources: (x, y, flux in MJy/sr x pixel)."""
    w = WCS(naxis=2)
    w.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    w.wcs.crval = [150.0, 30.0]
    w.wcs.crpix = [(N + 1) / 2, (N + 1) / 2]
    w.wcs.cdelt = [-6.15 / 3600, 6.15 / 3600]
    w.wcs.radesys = "ICRS"
    header = w.to_header()
    header["BUNIT"] = "MJy/sr"
    y, x = np.mgrid[0:N, 0:N]
    science = np.full((N, N), SKY) + np.random.default_rng(seed).normal(0, SIGMA, (N, N))
    for sx, sy, flux in sources:
        science += CircularGaussianPRF(flux=flux, x_0=sx, y_0=sy, fwhm=FWHM)(x, y)
    flags_header = fits.Header(
        {"MSKN0006": "NONFUNC", "MSKM0006": 64, "MSKN0021": "SOURCE", "MSKM0021": 1 << 21}
    )
    return FitsObservation(
        science,
        np.full((N, N), SIGMA**2) if variance else None,
        np.zeros((N, N), np.int32) if flags is None else flags,
        fits.Header(),
        header,
        fits.Header({"BUNIT": "MJy2 / sr2"}) if variance else None,
        flags_header,
    )


def grid(flux, seed, spacing=20):
    """Isolated sources on a grid, each at a random sub-pixel position."""
    rng = np.random.default_rng(seed)
    centres = np.arange(15, N - 15, spacing, dtype=float)
    return [
        (cx + rng.uniform(-0.5, 0.5), cy + rng.uniform(-0.5, 0.5), flux)
        for cx in centres
        for cy in centres
    ]


def to_ujy(observation, x, y, flux):
    wcs = celestial_wcs(observation.science_header)
    return flux * (u.MJy / u.sr * local_pixel_solid_angle(wcs, x, y)).to_value(u.uJy)


def run(sources, seed, start_offset=0.3, **kwargs):
    observation = frame(sources, seed=seed, **kwargs)
    starts = [(sx + start_offset, sy - start_offset) for sx, sy, _ in sources]
    return observation, measure_sources(observation, starts, fwhm_pix=FWHM)


def test_bias_at_the_reference_snr_meets_the_limits():
    dx, dy, dflux, pulls_x, pulls_flux, snr = [], [], [], [], [], []
    for seed in range(8):  # 8 frames x 100 sources: the pull width is known to +-0.03
        sources = grid(FLUX_AT_REFERENCE, seed)
        observation, measured = run(sources, seed)
        assert len(measured) == len(sources)
        for (sx, sy, flux), m in zip(sources, measured, strict=True):
            truth = to_ujy(observation, m.x_pixel, m.y_pixel, flux)
            dx.append(m.x_pixel - sx)
            dy.append(m.y_pixel - sy)
            dflux.append(m.flux_ujy / truth - 1)
            pulls_x.append((m.x_pixel - sx) / m.x_err_pix)
            pulls_flux.append((m.flux_ujy - truth) / m.flux_uncertainty_ujy)
            snr.append(m.snr)
    assert np.median(snr) == pytest.approx(REFERENCE_SNR, rel=0.15)
    assert abs(np.median(dx)) <= MAX_POSITION_BIAS_PIX
    assert abs(np.median(dy)) <= MAX_POSITION_BIAS_PIX
    assert abs(np.median(dflux)) <= MAX_FLUX_BIAS
    # the reported uncertainties describe the real scatter
    assert np.std(pulls_x) == pytest.approx(1.0, abs=0.15)
    # includes the background term; 1.13 without it (task 19 findings)
    assert np.std(pulls_flux) == pytest.approx(1.0, abs=0.08)


def test_bright_sources_are_nearly_exact():
    sources = grid(50 * FLUX_AT_REFERENCE, seed=9)
    observation, measured = run(sources, seed=9, start_offset=0.8)
    for (sx, sy, flux), m in zip(sources, measured, strict=True):
        assert abs(m.x_pixel - sx) < 0.01 and abs(m.y_pixel - sy) < 0.01
        assert m.flux_ujy == pytest.approx(to_ujy(observation, sx, sy, flux), rel=0.005)
        assert m.fit_flags == 0 and not m.blended


def test_a_blend_is_flagged_and_both_sources_are_kept():
    isolated = (60.3, 60.7, 10 * FLUX_AT_REFERENCE)
    pair = [(120.2, 110.4, 10 * FLUX_AT_REFERENCE), (122.4, 110.9, 5 * FLUX_AT_REFERENCE)]
    observation, measured = run([isolated, *pair], seed=3)
    alone, first, second = measured
    assert not alone.blended
    assert first.blended and second.blended
    assert first.group_id == second.group_id != alone.group_id
    assert first.group_size == second.group_size == 2
    for (sx, sy, flux), m in zip(pair, (first, second), strict=True):
        assert np.hypot(m.x_pixel - sx, m.y_pixel - sy) < 0.1
        assert m.flux_ujy == pytest.approx(to_ujy(observation, sx, sy, flux), rel=0.05)


def test_masked_pixels_are_left_out_of_the_fit():
    source = (100.4, 100.6, 20 * FLUX_AT_REFERENCE)
    flags = np.zeros((N, N), np.int32)
    flags[100, 101] = 64  # NONFUNC: rejected by the quality policy
    clean_obs, clean = run([source], seed=4)
    observation = frame([source], seed=4, flags=flags)
    observation.science[100, 101] = 1e6  # a hot pixel the flags reject
    (masked,) = measure_sources(observation, [(100.0, 100.0)], fwhm_pix=FWHM)
    assert np.hypot(masked.x_pixel - 100.4, masked.y_pixel - 100.6) < 0.05
    assert masked.flux_ujy == pytest.approx(clean[0].flux_ujy, rel=0.03)


def test_without_variance_uncertainties_are_unavailable():
    _, (m,) = run([(100.4, 100.6, 10 * FLUX_AT_REFERENCE)], seed=5, variance=False)
    assert m.x_err_pix is None and m.flux_uncertainty_ujy is None
    assert m.pixel_covariance is None and m.snr is None


def test_pixel_covariance_feeds_epoch_records():
    _, (m,) = run([(100.4, 100.6, FLUX_AT_REFERENCE)], seed=6)
    var_x, cov_xy, var_y = m.pixel_covariance
    assert var_x == pytest.approx(m.x_err_pix**2) and cov_xy == 0.0 and var_y > 0


def test_no_positions_give_no_measurements():
    assert measure_sources(frame([]), []) == []


def test_uncalibrated_units_are_refused():
    observation = frame([])
    observation.science_header["BUNIT"] = "DN"
    with pytest.raises(ValueError, match="surface brightness"):
        measure_sources(observation, [(50.0, 50.0)])


def _two_zone_epsf(sigmas=(0.8, 1.8), centres=((40.0, 50.0), (260.0, 50.0)), oversampling=5):
    """An EPSF extension with two zones of very different width, laid out like DR1."""
    size = 41
    half = (size - 1) / 2
    yy, xx = np.mgrid[:size, :size]
    stamps = []
    for sigma in sigmas:
        s = np.exp(-((xx - half) ** 2 + (yy - half) ** 2) / (2 * (sigma * oversampling) ** 2))
        stamps.append(s / s.sum())
    hdu = fits.BinTableHDU.from_columns(
        [
            fits.Column("XCENTER", "D", array=[c[0] for c in centres]),
            fits.Column("YCENTER", "D", array=[c[1] for c in centres]),
            fits.Column("BINX", "J", array=[0, 1]),
            fits.Column("BINY", "J", array=[0, 0]),
            fits.Column("EPSF", f"{size * size}D", dim=f"({size},{size})", array=stamps),
        ],
        name="EPSF",
    )
    hdu.header["OVSMPX"] = hdu.header["OVSMPY"] = oversampling
    return hdu


def test_each_source_is_fitted_with_its_own_epsf_zone():
    from spherex_reduction.epsf import local_epsf

    table = _two_zone_epsf()
    shape = (100, 300)
    yy, xx = np.mgrid[: shape[0], : shape[1]]
    stars = [(40.3, 50.2), (260.6, 49.7)]  # one in each zone, same flux
    science = sum(1000.0 * local_epsf(table, x, y).model(xx, yy) for x, y in stars)
    header = fits.Header({"BUNIT": "MJy/sr", "CTYPE1": "RA---TAN", "CTYPE2": "DEC--TAN",
                          "CRPIX1": 150, "CRPIX2": 50, "CRVAL1": 150.0, "CRVAL2": 30.0,
                          "CDELT1": -6.2 / 3600, "CDELT2": 6.2 / 3600})  # fmt: skip
    observation = FitsObservation(
        science=science, variance=np.full(shape, 1e-6), flags=None,
        primary_header=fits.Header(), science_header=header,
        variance_header=fits.Header({"BUNIT": "MJy2/sr2"}), flags_header=None,
    )  # fmt: skip
    near, far = measure_sources(observation, stars, epsf=table)
    assert near.fit_flags == 0 and far.fit_flags == 0
    # one shared zone would fit one of the two with the wrong width
    assert far.flux_ujy / near.flux_ujy == pytest.approx(1.0, rel=0.01)
    for star, (x, y) in zip((near, far), stars, strict=True):
        assert (star.x_pixel, star.y_pixel) == pytest.approx((x, y), abs=0.01)
    assert near.group_id != far.group_id


def test_a_fit_that_drifted_off_the_image_has_no_background_variance():
    mask, variance = np.zeros((32, 32), dtype=bool), np.ones((32, 32))
    model = CircularGaussianPRF(fwhm=2.0)
    for x, y in ((-40.0, 16.0), (16.0, 90.0)):
        assert (
            source_photometry._background_flux_variance(model, x, y, 7, mask, variance, (6, 10))
            is None
        )
