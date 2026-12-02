import os

import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.io import fits

from spherex_reduction.epsf import local_epsf
from spherex_reduction.fits_reader import FitsObservation
from spherex_reduction.photometry import measure_aperture
from spherex_reduction.source_photometry import measure_sources


def _gaussian_epsf_table(sigma_pix=1.0, oversampling=5, size=33):
    """One-zone EPSF extension laid out like DR1: summing to 1 on the oversampled grid."""
    half = (size - 1) / 2
    yy, xx = np.mgrid[:size, :size]
    stamp = np.exp(-((xx - half) ** 2 + (yy - half) ** 2) / (2 * (sigma_pix * oversampling) ** 2))
    stamp /= stamp.sum()
    columns = [
        fits.Column("XCENTER", "D", array=[50.0]),
        fits.Column("YCENTER", "D", array=[50.0]),
        fits.Column("BINX", "J", array=[0]),
        fits.Column("BINY", "J", array=[0]),
        fits.Column("EPSF", f"{size * size}D", dim=f"({size},{size})", array=[stamp]),
    ]
    hdu = fits.BinTableHDU.from_columns(columns, name="EPSF")
    hdu.header["OVSMPX"] = hdu.header["OVSMPY"] = oversampling
    return hdu


def _star_observation(table, flux=1000.0):
    """A 100 x 100 calibrated image holding one ePSF star at (50.3, 49.8)."""
    yy, xx = np.mgrid[:100, :100]
    profile = local_epsf(table, 50.3, 49.8).model(xx, yy)
    header = fits.Header({"BUNIT": "MJy/sr", "CTYPE1": "RA---TAN", "CTYPE2": "DEC--TAN",
                          "CRPIX1": 50, "CRPIX2": 50, "CRVAL1": 150.0, "CRVAL2": 30.0,
                          "CDELT1": -6.2 / 3600, "CDELT2": 6.2 / 3600})  # fmt: skip
    observation = FitsObservation(
        science=flux * profile, variance=np.full(profile.shape, 1e-4),
        flags=np.zeros(profile.shape, dtype=np.int32), primary_header=fits.Header(),
        science_header=header, variance_header=fits.Header({"BUNIT": "MJy2/sr2"}),
        flags_header=fits.Header(
            {"MSKN0006": "NONFUNC", "MSKM0006": 1 << 6, "MSKN0021": "SOURCE", "MSKM0021": 1 << 21}
        ),
    )  # fmt: skip
    return observation, profile


def test_epsf_with_unit_flux_sums_to_one_on_native_pixels():
    model = local_epsf(_gaussian_epsf_table(), 50.3, 49.8).model
    yy, xx = np.mgrid[40:61, 40:61]
    assert model(xx, yy).sum() == pytest.approx(1.0, rel=0.01)


def test_epsf_fit_recovers_injected_flux():
    table = _gaussian_epsf_table()
    observation, profile = _star_observation(table)
    [fitted] = measure_sources(observation, [(50.0, 50.0)], epsf=table)
    # 1000 MJy/sr summed over pixels of (6.2 arcsec)^2, in uJy
    truth = 1000.0 * profile.sum() * (6.2 / 206264.806) ** 2 * 1e12
    assert fitted.fit_flags == 0
    assert fitted.flux_ujy == pytest.approx(truth, rel=0.01)


def test_ophelia_epsf_selects_local_zone_and_preserves_subpixel_phase():
    path = os.environ.get("SPHEREX_OPHELIA_DR1_FITS")
    if not path:
        pytest.skip("set SPHEREX_OPHELIA_DR1_FITS to the August 3 D2 image")

    with fits.open(path) as hdus:
        assert hdus["IMAGE"].header["OBSID"] == "2025W31_2A_0552_1"
        extension = hdus["EPSF"]
        row = extension.data[220]
        x, y = float(row["XCENTER"]), float(row["YCENTER"])
        centered = local_epsf(extension, x, y)
        shifted = local_epsf(extension, x + 0.4, y - 0.3)

    assert (centered.bin_x, centered.bin_y) == (row["BINX"], row["BINY"])
    yy, xx = np.mgrid[round(y) - 4 : round(y) + 5, round(x) - 4 : round(x) + 5]
    native = centered.model(xx, yy)
    assert np.isfinite(native).all()
    assert native.sum() > 0
    assert not np.allclose(native, shifted.model(xx, yy))


def test_aperture_throughput_does_not_depend_on_epsf_normalization():
    # throughput is model signal in the aperture over total model signal, so
    # rescaling the stored ePSF (as the normalization fix does) must cancel
    table = _gaussian_epsf_table()
    rescaled = _gaussian_epsf_table()
    rescaled.data["EPSF"] *= 7.0
    observation, _ = _star_observation(table)
    position = SkyCoord(150.0, 30.0, unit="deg")
    plain = measure_aperture(observation, position, radius=2.5, annulus=(5, 9), epsf=table)
    scaled = measure_aperture(observation, position, radius=2.5, annulus=(5, 9), epsf=rescaled)
    assert 0 < plain.epsf_throughput < 1
    assert scaled.epsf_throughput == pytest.approx(plain.epsf_throughput, rel=1e-12)
    assert scaled.corrected_flux_ujy == pytest.approx(plain.corrected_flux_ujy, rel=1e-12)
