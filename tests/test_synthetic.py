import numpy as np
import pytest
from astropy import units as u
from astropy.io import fits
from astropy.wcs import WCS

from spherex_reduction.synthetic import inject_epoch
from spherex_reduction.wcs import ROUND_TRIP_TOLERANCE_PIX, pixel_to_sky


@pytest.mark.parametrize("second_pointing_shift", [0, 8], ids=["same-pointing", "shifted-pointing"])
def test_two_epoch_injection_recovers_flux_and_sky_motion(tmp_path, second_pointing_shift):
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [120, 30]
    wcs.wcs.crpix = [33, 33]
    wcs.wcs.cdelt = [-6 / 3600, 6 / 3600]
    wcs.wcs.radesys = "ICRS"
    start = pixel_to_sky(wcs, 32.2, 31.7)
    end = start.spherical_offsets_by(12 * u.arcsec, -6 * u.arcsec)
    background = np.full((64, 64), 5.0)
    y, x = np.indices(background.shape)
    recovered = []
    midpoints = []

    for index, (position, flux) in enumerate(((start, 80.0), (end, 125.0))):
        path = tmp_path / f"epoch-{index}.fits"
        epoch_wcs = wcs.deepcopy()
        epoch_wcs.wcs.crpix[0] += index * second_pointing_shift
        header = epoch_wcs.to_header()
        header["DATE-AVG"] = f"2025-08-0{index + 1}T00:00:00"
        header["TIMESYS"] = "UTC"
        header["BUNIT"] = "MJy/sr"
        fits.HDUList(
            [fits.PrimaryHDU(), fits.ImageHDU(background, header=header, name="IMAGE")]
        ).writeto(path)

        actual = inject_epoch(path, position, flux)
        repeated = inject_epoch(path, position, flux)
        np.testing.assert_array_equal(actual.science, repeated.science)
        np.testing.assert_array_equal(fits.getdata(path, "IMAGE"), background)
        signal = actual.science - background
        assert (signal >= 0).all()
        assert actual.usable_fraction is None
        assert actual.signal_sum == flux
        assert actual.signal_unit == u.MJy / u.sr
        pixel_area = (6 * u.arcsec).to_value(u.rad) ** 2 * u.sr
        assert actual.flux_ujy == pytest.approx(
            (flux * actual.signal_unit * pixel_area).to_value(u.uJy), rel=1e-6
        )
        assert signal.sum() == pytest.approx(flux, rel=1e-12)
        measured_x = (x * signal).sum() / signal.sum()
        measured_y = (y * signal).sum() / signal.sum()
        assert np.hypot(measured_x - actual.x, measured_y - actual.y) < ROUND_TRIP_TOLERANCE_PIX
        recovered_sky = pixel_to_sky(epoch_wcs, measured_x, measured_y)
        assert recovered_sky.separation(position).arcsec < 0.006
        recovered.append(recovered_sky)
        midpoints.append(actual.midpoint)

    assert (midpoints[1] - midpoints[0]).to_value(u.day) == pytest.approx(1)
    east, north = recovered[0].spherical_offsets_to(recovered[1])
    assert east.to_value(u.arcsec) == pytest.approx(12, abs=0.006)
    assert north.to_value(u.arcsec) == pytest.approx(-6, abs=0.006)


@pytest.fixture
def injection_frame():
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [120, 30]
    wcs.wcs.crpix = [17, 17]
    wcs.wcs.cdelt = [-6 / 3600, 6 / 3600]
    wcs.wcs.radesys = "ICRS"
    return wcs, np.zeros((32, 32))


def write_epoch(path, wcs, image, midpoint="2025-08-01T00:00:00"):
    header = wcs.to_header()
    header["DATE-AVG"] = midpoint
    header["TIMESYS"] = "UTC"
    header["BUNIT"] = "MJy/sr"
    fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(image, header=header, name="IMAGE")]).writeto(
        path
    )


def test_stamp_must_fit_at_image_edge(tmp_path, injection_frame):
    wcs, image = injection_frame
    path = tmp_path / "edge.fits"
    write_epoch(path, wcs, image)

    with pytest.raises(ValueError, match="stamp extends beyond the image"):
        inject_epoch(path, pixel_to_sky(wcs, 5, 16), 80)

    result = inject_epoch(path, pixel_to_sky(wcs, 6, 16), 80)
    assert result.science.sum() == pytest.approx(80)
    assert result.science[:, 0].sum() > 0


@pytest.mark.parametrize("bad_pixel", [np.nan, np.inf], ids=["nan", "infinity"])
def test_nonfinite_stamp_is_rejected(tmp_path, injection_frame, bad_pixel):
    wcs, image = injection_frame
    image[16, 16] = bad_pixel
    path = tmp_path / "nonfinite.fits"
    write_epoch(path, wcs, image)

    with pytest.raises(ValueError, match="stamp contains nonfinite"):
        inject_epoch(path, pixel_to_sky(wcs, 16, 16), 80)

    result = inject_epoch(path, pixel_to_sky(wcs, 7, 16), 80)
    np.testing.assert_equal(result.science[16, 16], bad_pixel)
    assert result.science[:, 1:14].sum() == pytest.approx(80)


def test_irregular_epochs_recover_motion_rate(tmp_path, injection_frame):
    wcs, image = injection_frame
    initial_sky = pixel_to_sky(wcs, 16, 16)
    y, x = np.indices(image.shape)
    recovered = []
    for days, date in [(0, "01"), (1, "02"), (4, "05")]:
        path = tmp_path / f"epoch-{date}.fits"
        write_epoch(path, wcs, image, midpoint=f"2025-08-{date}T00:00:00")
        truth = initial_sky.spherical_offsets_by(days * u.arcsec, -2 * days * u.arcsec)
        result = inject_epoch(path, truth, 80)
        total = result.science.sum()
        measured_x = (x * result.science).sum() / total
        measured_y = (y * result.science).sum() / total
        recovered.append((result.midpoint, pixel_to_sky(wcs, measured_x, measured_y)))

    first_time, first_sky = recovered[0]
    for (midpoint, sky), expected_days in zip(recovered[1:], (1, 4), strict=True):
        days = (midpoint - first_time).to_value(u.day)
        assert days == pytest.approx(expected_days)
        east, north = first_sky.spherical_offsets_to(sky)
        assert east.arcsec / days == pytest.approx(1, abs=0.006)
        assert north.arcsec / days == pytest.approx(-2, abs=0.006)


def test_injected_observation_preserves_auxiliary_planes(tmp_path, injection_frame):
    from spherex_reduction.fits_reader import read_observation

    wcs, image = injection_frame
    path = tmp_path / "observation.fits"
    write_epoch(path, wcs, image)
    fits.append(path, np.ones_like(image), fits.Header({"EXTNAME": "VARIANCE"}))
    fits.append(
        path,
        np.zeros(image.shape, dtype=np.int32),
        fits.Header({"EXTNAME": "FLAGS", "HIERARCH MP_SOURCE": 21}),
    )
    original = read_observation(path)
    result = inject_epoch(path, pixel_to_sky(wcs, 16, 16), 80).observation

    np.testing.assert_array_equal(result.variance, original.variance)
    np.testing.assert_array_equal(result.flags, original.flags)
    for name in ("primary_header", "science_header", "variance_header", "flags_header"):
        assert getattr(result, name) == getattr(original, name)


def test_usable_fraction_accounts_for_flags_and_variance(tmp_path, injection_frame):
    wcs, image = injection_frame
    path = tmp_path / "masked.fits"
    write_epoch(path, wcs, image)
    variance = np.ones_like(image)
    variance[16, 17] = 0
    flags = np.zeros(image.shape, dtype=np.int32)
    flags[16, 16] = 1 << 6
    flags[16, 15] = 1 << 21
    fits.append(path, variance, fits.Header({"EXTNAME": "VARIANCE"}))
    fits.append(
        path,
        flags,
        fits.Header({"EXTNAME": "FLAGS", "HIERARCH MP_SOURCE": 21, "HIERARCH MP_NONFUNC": 6}),
    )

    result = inject_epoch(path, pixel_to_sky(wcs, 16, 16), 80)
    assert result.science.sum() == pytest.approx(80)
    rejected_signal = result.science[16, 16:18].sum()
    assert 0 < result.usable_fraction < 1
    assert result.usable_fraction == pytest.approx(1 - rejected_signal / 80)


def test_real_fits_injection():
    import os

    from spherex_reduction.fits_reader import read_observation
    from spherex_reduction.wcs import celestial_wcs, observation_midpoint

    path = os.environ.get("SPHEREX_SAMPLE_FITS")
    if not path:
        pytest.skip("set SPHEREX_SAMPLE_FITS to a SPHEREx Level 2 file")
    original = read_observation(path)
    wcs = celestial_wcs(original.science_header)
    height, width = original.science.shape
    for y in range(height // 4, 3 * height // 4, 15):
        x = width // 2
        if np.isfinite(original.science[y - 6 : y + 7, x - 6 : x + 7]).all():
            break
    else:
        pytest.fail("No finite injection stamp found in the sample image.")
    result = inject_epoch(path, pixel_to_sky(wcs, x, y), 50)
    delta = result.science[y - 6 : y + 7, x - 6 : x + 7]
    delta = delta - original.science[y - 6 : y + 7, x - 6 : x + 7]
    assert delta.sum() == pytest.approx(50)
    assert result.midpoint == observation_midpoint(original.science_header)
    assert np.hypot(result.x - x, result.y - y) < ROUND_TRIP_TOLERANCE_PIX
    assert result.flux_ujy > 0
    assert 0 <= result.usable_fraction <= 1 + 1e-12
