"""Tests for spherex_reduction.wcs (tracker task 5).

Synthetic headers cover the cases real data rarely hits on demand: the RA 0/360
seam, the celestial pole, SIP distortion and the zero-based pixel origin. A real
SPHEREx Level 2 file is tested when SPHEREX_SAMPLE_FITS points to one; FITS
products are never committed (see .gitignore).
"""

import os

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.wcs.utils import proj_plane_pixel_scales

from spherex_reduction.wcs import (
    ROUND_TRIP_TOLERANCE_PIX,
    celestial_wcs,
    observation_midpoint,
    pixel_to_sky,
    round_trip_error_pix,
    sky_to_pixel,
)

SCALE_DEG = 6.15 / 3600  # about the SPHEREx pixel scale
SIZE = 2040  # SPHEREx detector size in pixels


def make_header(ra, dec, *, sip=False, radesys="ICRS"):
    """A 2040 x 2040 TAN (or TAN-SIP) header centred on (ra, dec)."""
    suffix = "-SIP" if sip else ""
    h = fits.Header()
    h["NAXIS"] = 2
    h["NAXIS1"] = SIZE
    h["NAXIS2"] = SIZE
    h["CTYPE1"] = "RA---TAN" + suffix
    h["CTYPE2"] = "DEC--TAN" + suffix
    h["CRVAL1"] = ra
    h["CRVAL2"] = dec
    h["CRPIX1"] = 1020.5  # one-based FITS pixel
    h["CRPIX2"] = 1020.5
    h["CD1_1"] = -SCALE_DEG
    h["CD1_2"] = 0.0
    h["CD2_1"] = 0.0
    h["CD2_2"] = SCALE_DEG
    h["RADESYS"] = radesys
    if sip:
        h["A_ORDER"] = 2
        h["B_ORDER"] = 2
        h["A_2_0"] = 2e-6
        h["A_0_2"] = -1e-6
        h["B_1_1"] = 1.5e-6
        h["B_0_2"] = 1e-6
    return h


def pixel_grid(step=85):
    ys, xs = np.mgrid[0:SIZE:step, 0:SIZE:step]
    return xs.ravel().astype(float), ys.ravel().astype(float)


def test_reference_pixel_is_zero_based():
    wcs = celestial_wcs(make_header(150.0, 2.0))
    sky = pixel_to_sky(wcs, 1019.5, 1019.5)  # FITS CRPIX 1020.5 minus one
    assert sky.ra.deg == pytest.approx(150.0, abs=1e-9)
    assert sky.dec.deg == pytest.approx(2.0, abs=1e-9)


@pytest.mark.parametrize("sip", [False, True], ids=["TAN", "TAN-SIP"])
def test_round_trip_within_tolerance(sip):
    wcs = celestial_wcs(make_header(210.80227, 54.34895, sip=sip))
    x, y = pixel_grid()
    assert round_trip_error_pix(wcs, x, y).max() < ROUND_TRIP_TOLERANCE_PIX


def test_ra_seam_returns_ra_in_range_and_neighbouring_pixels():
    wcs = celestial_wcs(make_header(0.0, 10.0))
    x, y = pixel_grid()
    sky = pixel_to_sky(wcs, x, y)
    assert np.all((sky.ra.deg >= 0) & (sky.ra.deg < 360))
    assert sky.ra.deg.min() < 1 and sky.ra.deg.max() > 359  # the image spans the seam
    assert round_trip_error_pix(wcs, x, y).max() < ROUND_TRIP_TOLERANCE_PIX

    # Two points 7.2 arcsec apart on either side of RA = 0 land on neighbouring pixels.
    either_side = SkyCoord([359.999, 0.001] * u.deg, [10.0, 10.0] * u.deg)
    px, py = sky_to_pixel(wcs, either_side)
    separation_pix = np.hypot(px[1] - px[0], py[1] - py[0])
    expected_pix = either_side[0].separation(either_side[1]).deg / SCALE_DEG
    assert separation_pix == pytest.approx(expected_pix, rel=1e-3)


def test_near_the_pole():
    wcs = celestial_wcs(make_header(45.0, 89.95))
    x, y = pixel_grid()
    assert round_trip_error_pix(wcs, x, y).max() < ROUND_TRIP_TOLERANCE_PIX

    pole = SkyCoord(0 * u.deg, 90 * u.deg)
    px, py = sky_to_pixel(wcs, pole)
    assert 0 <= px < SIZE and 0 <= py < SIZE  # the pole is on this image
    back = pixel_to_sky(wcs, px, py)
    assert back.dec.deg == pytest.approx(90.0, abs=1e-8)


def test_non_icrs_frame_is_rejected():
    with pytest.raises(ValueError, match="ICRS"):
        celestial_wcs(make_header(150.0, 2.0, radesys="FK5"))


def test_observation_midpoint_uses_date_avg_and_timesys():
    h = fits.Header({"DATE-AVG": "2025-05-10T17:05:35.300", "TIMESYS": "UTC"})
    t = observation_midpoint(h)
    assert t.scale == "utc"
    assert t.isot == "2025-05-10T17:05:35.300"

    h["TIMESYS"] = "TDB"
    assert observation_midpoint(h).scale == "tdb"


def test_missing_midpoint_raises():
    with pytest.raises(KeyError, match="DATE-AVG"):
        observation_midpoint(fits.Header({"DATE-BEG": "2025-05-10T17:04:37.741"}))


SAMPLE = os.environ.get("SPHEREX_SAMPLE_FITS")


@pytest.mark.skipif(not SAMPLE, reason="set SPHEREX_SAMPLE_FITS to a SPHEREx Level 2 file")
def test_a_diverged_inversion_never_lands_on_a_real_image():
    wcs = celestial_wcs(fits.getheader(SAMPLE, "IMAGE"))
    centre = SkyCoord(*wcs.wcs.crval, unit="deg")
    angles, distances = np.meshgrid(np.arange(0, 360, 2), np.arange(10, 181, 2))
    far = centre.directional_offset_by(angles.ravel() * u.deg, distances.ravel() * u.deg)
    x, y = wcs.world_to_pixel(far)
    assert np.any((x > 0) & (x < SIZE) & (y > 0) & (y < SIZE))  # Astropy alone is fooled
    x, y = sky_to_pixel(wcs, far)
    assert not np.any((x > 0) & (x < SIZE) & (y > 0) & (y < SIZE))


@pytest.mark.skipif(not SAMPLE, reason="set SPHEREX_SAMPLE_FITS to a SPHEREx Level 2 file")
def test_real_spherex_image():
    header = fits.getheader(SAMPLE, "IMAGE")
    wcs = celestial_wcs(header)
    assert list(wcs.wcs.ctype) == ["RA---TAN-SIP", "DEC--TAN-SIP"]
    scales_arcsec = proj_plane_pixel_scales(wcs) * 3600
    assert np.all((scales_arcsec > 6.0) & (scales_arcsec < 6.3))
    x, y = pixel_grid()
    assert round_trip_error_pix(wcs, x, y).max() < ROUND_TRIP_TOLERANCE_PIX
    assert observation_midpoint(header).scale == "utc"


def test_observer_position_comes_from_the_geocentric_header_keywords():
    from astropy.io import fits

    from spherex_reduction.wcs import observer_position_km

    header = fits.Header(
        {"X_SC": 5358.1, "Y_SC": 4514.7, "Z_SC": 646.3, "XYZ_SC_SYSTEM": "GEOCENTER"}
    )
    assert observer_position_km(header) == (5358.1, 4514.7, 646.3)
    header["XYZ_SC_SYSTEM"] = "HELIOCENTER"  # another frame is not used
    assert observer_position_km(header) is None
    assert observer_position_km(fits.Header()) is None


def test_the_opposite_side_of_the_sky_is_not_on_the_image(science_frame):
    wcs = celestial_wcs(fits.getheader(science_frame().path, "IMAGE"))
    x, y = sky_to_pixel(wcs, SkyCoord([120, 300], [30, -30], unit="deg"))
    assert (x[0], y[0]) == pytest.approx((15.5, 15.5))
    assert np.isnan([x[1], y[1]]).all()
