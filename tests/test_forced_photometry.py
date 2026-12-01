from dataclasses import replace
from math import isfinite

import pytest
from astropy import units as u

from spherex_reduction.forced_photometry import gaussian_aperture_upper_limit
from spherex_reduction.photometry import ApertureMeasurement


@pytest.fixture
def measurement():
    return ApertureMeasurement(-2, 5 * u.MJy / u.sr, 2, (4, 6), 13, 60, 4)


def test_limit_retains_the_signed_measurement(measurement):
    limit = gaussian_aperture_upper_limit(measurement, sigma_multiplier=3)
    assert limit.flux_ujy == 12
    assert limit.confidence == pytest.approx(0.9986501)
    assert measurement.flux_ujy == -2


def test_limit_uses_matching_corrected_uncertainty(measurement):
    corrected = replace(
        measurement, corrected_flux_ujy=2, corrected_independent_pixel_uncertainty_ujy=5
    )
    assert gaussian_aperture_upper_limit(corrected, sigma_multiplier=3).flux_ujy == 17
    unavailable = replace(corrected, corrected_independent_pixel_uncertainty_ujy=None)
    assert gaussian_aperture_upper_limit(unavailable, sigma_multiplier=3) is None


@pytest.mark.parametrize("sigma", [None, 0, -1, float("nan"), float("inf")])
def test_limit_requires_usable_noise(measurement, sigma):
    unavailable = replace(measurement, independent_pixel_uncertainty_ujy=sigma)
    assert gaussian_aperture_upper_limit(unavailable, sigma_multiplier=3) is None


def test_limit_rejects_invalid_confidence_multiplier(measurement):
    with pytest.raises(ValueError, match="finite and positive"):
        gaussian_aperture_upper_limit(measurement, sigma_multiplier=0)


def test_fixed_position_measures_seeded_fits_and_attaches_limit(low_signal_frame):
    from astropy.io import fits

    from spherex_reduction.forced_photometry import measure_fixed_position

    frame, truth = low_signal_frame
    with fits.open(frame.path, mode="update") as hdus:
        hdus["IMAGE"].data = truth.science

    plain = measure_fixed_position(frame.path, truth.sky, radius=2, annulus=(4, 6))
    result = measure_fixed_position(frame.path, truth.sky, radius=2, annulus=(4, 6), limit_sigma=3)
    assert plain.upper_limit is None
    assert result.aperture == plain.aperture
    assert result.upper_limit.flux_ujy == pytest.approx(
        max(0, plain.aperture.flux_ujy) + 3 * plain.aperture.independent_pixel_uncertainty_ujy
    )


def test_missing_variance_preserves_flux_without_reporting_limit(science_frame):
    from spherex_reduction.fits_reader import read_observation
    from spherex_reduction.forced_photometry import measure_fixed_position
    from spherex_reduction.wcs import celestial_wcs, pixel_to_sky

    frame = science_frame(omit=("VARIANCE",))
    header = read_observation(frame.path).science_header
    position = pixel_to_sky(celestial_wcs(header), 16, 16)

    result = measure_fixed_position(frame.path, position, radius=2, annulus=(4, 6), limit_sigma=3)

    assert isfinite(result.aperture.flux_ujy)
    assert result.aperture.independent_pixel_uncertainty_ujy is None
    assert result.upper_limit is None


@pytest.mark.parametrize("true_flux", [0.0, 12.0])
def test_gaussian_limit_coverage_under_independent_noise(measurement, true_flux):
    import numpy as np

    sigma = measurement.independent_pixel_uncertainty_ujy
    multiplier = 1.645
    rng = np.random.default_rng(42)
    samples = rng.normal(true_flux, sigma, 10_000)
    limits = [
        gaussian_aperture_upper_limit(
            replace(measurement, flux_ujy=float(sample)), sigma_multiplier=multiplier
        )
        for sample in samples
    ]
    coverage = np.mean([limit.flux_ujy >= true_flux for limit in limits])
    if true_flux == 0:
        assert coverage == 1
    else:
        assert coverage == pytest.approx(limits[0].confidence, abs=0.01)


def test_track_prediction_uses_midpoint_and_preserves_measurement_options(tmp_path, monkeypatch):
    import numpy as np
    from astropy.coordinates import SkyCoord
    from astropy.io import fits

    from spherex_reduction import forced_photometry as module

    path = tmp_path / "epoch.fits"
    image = fits.ImageHDU(np.zeros((5, 5)), name="IMAGE")
    image.header["DATE-AVG"] = "2025-08-03T06:28:00.796"
    image.header["TIMESYS"] = "UTC"
    fits.HDUList([fits.PrimaryHDU(), image]).writeto(path)
    position = SkyCoord(38, 12, unit="deg")
    calls = []
    sentinel = object()

    def predict(time):
        assert time.utc.isot == "2025-08-03T06:28:00.796"
        return position

    def measure(path_arg, position_arg, **kwargs):
        calls.append((path_arg, position_arg, kwargs))
        return sentinel

    monkeypatch.setattr(module, "measure_fixed_position", measure)
    result = module.measure_track_position(
        path, predict, radius=2.5, annulus=(5, 9), limit_sigma=3, correct_epsf=True
    )
    assert result.measurement is sentinel
    assert result.position is position
    assert calls[0][2] == dict(radius=2.5, annulus=(5, 9), limit_sigma=3, correct_epsf=True)
    with pytest.raises(module.ApertureError, match="scalar SkyCoord") as invalid:
        module.measure_track_position(path, lambda time: None, radius=2.5, annulus=(5, 9))
    assert invalid.value.reason is module.ApertureReason.INVALID_INPUT

    from spherex_reduction.photometry import ApertureError, ApertureReason

    for reason in ApertureReason:
        failure = ApertureError(reason, "measurement refused")

        def refuse(*args, error=failure, **kwargs):
            raise error

        monkeypatch.setattr(module, "measure_fixed_position", refuse)
        with pytest.raises(ApertureError) as caught:
            module.measure_track_position(path, predict, radius=2.5, annulus=(5, 9))
        assert caught.value is failure


def test_track_wrapper_recovers_signal_at_different_epoch_positions(science_frame):
    import numpy as np
    from astropy.io import fits
    from astropy.time import Time

    from spherex_reduction.forced_photometry import measure_track_position
    from spherex_reduction.wcs import celestial_wcs, pixel_to_sky

    epochs = [("first", "2025-08-03T06:00:00", 12, 14), ("second", "2025-08-03T08:00:00", 20, 18)]
    expected_positions = {}
    frames = []
    for name, midpoint, x, y in epochs:
        frame = science_frame(name, midpoint=midpoint)
        with fits.open(frame.path, mode="update") as hdus:
            hdus["IMAGE"].data[:] = 5
            hdus["IMAGE"].data[y, x] += 2
            wcs = celestial_wcs(hdus["IMAGE"].header)
            expected_positions[Time(midpoint).isot] = pixel_to_sky(wcs, x, y)
        frames.append(frame)

    results = [
        measure_track_position(
            frame.path,
            lambda time: expected_positions[time.isot],
            radius=2,
            annulus=(4, 6),
            limit_sigma=3,
        )
        for frame in frames
    ]
    area = (6 * u.arcsec).to_value(u.rad) ** 2 * u.sr
    truth = (2 * u.MJy / u.sr * area).to_value(u.uJy)
    for result in results:
        assert result.measurement.aperture.flux_ujy == pytest.approx(truth, rel=1e-6)
        assert np.isfinite(result.measurement.upper_limit.flux_ujy)
    assert results[0].position.separation(results[1].position).arcsec > 40
