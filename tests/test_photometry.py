import os
from dataclasses import replace

import numpy as np
import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord

from spherex_reduction.fits_reader import read_observation
from spherex_reduction.photometry import (
    ApertureError,
    ApertureReason,
    measure_aperture,
    measure_fits_aperture,
)
from spherex_reduction.wcs import celestial_wcs, pixel_to_sky


def test_recovers_signed_aperture_signal(science_frame):
    frame = science_frame()
    observation = read_observation(frame.path)
    image = np.full_like(observation.science, 5)
    image[16, 16] -= 2
    observation = replace(observation, science=image)
    position = pixel_to_sky(celestial_wcs(observation.science_header), 16, 16)
    result = measure_aperture(observation, position, radius=2, annulus=(4, 6))

    area = (6 * u.arcsec).to_value(u.rad) ** 2 * u.sr
    expected = (-2 * u.MJy / u.sr * area).to_value(u.uJy)
    assert result.flux_ujy == pytest.approx(expected, rel=1e-6)
    assert result.background == 5 * u.MJy / u.sr
    assert result.plane_selector == "primary"
    assert result.wavelength_um is None
    assert result.response_provenance is None
    assert image[16, 16] == 3


def test_masked_aperture_is_refused(science_frame):
    frame = science_frame(bad_pixels=((16, 16),))
    observation = read_observation(frame.path)
    position = pixel_to_sky(celestial_wcs(observation.science_header), 16, 16)
    with pytest.raises(ApertureError) as error:
        measure_aperture(observation, position, radius=2, annulus=(4, 6))
    assert error.value.reason is ApertureReason.MASKED


@pytest.mark.parametrize("missing_variance", [False, True])
def test_uncertainty_includes_aperture_and_sky_terms(science_frame, missing_variance):
    frame = science_frame(omit=("VARIANCE",) if missing_variance else ())
    observation = read_observation(frame.path)
    position = pixel_to_sky(celestial_wcs(observation.science_header), 16, 16)
    result = measure_aperture(observation, position, radius=2, annulus=(4, 6))

    if missing_variance:
        assert result.independent_pixel_uncertainty_ujy is None
    else:
        n, m = result.aperture_pixels, result.sky_pixels
        area = (6 * u.arcsec).to_value(u.rad) ** 2 * u.sr
        scale = (1 * u.MJy / u.sr * area).to_value(u.uJy)
        expected = scale * np.sqrt(0.25 * (n + (np.pi / 2) * n**2 / m))
        assert result.independent_pixel_uncertainty_ujy == pytest.approx(expected, rel=1e-6)


@pytest.mark.parametrize("correct_epsf", [False, True], ids=["raw", "epsf-corrected"])
def test_ophelia_dr1_fixed_position(correct_epsf):
    path = os.environ.get("SPHEREX_OPHELIA_DR1_FITS")
    if not path:
        pytest.skip("set SPHEREX_OPHELIA_DR1_FITS to the August 3 D2 image")
    observation = read_observation(path)
    assert observation.science_header["OBSID"] == "2025W31_2A_0552_1"
    assert observation.science_header["DETECTOR"] == 2
    result = measure_fits_aperture(
        path,
        SkyCoord(38.222978, 12.247950, unit="deg"),
        radius=2.5,
        annulus=(5, 9),
        correct_epsf=correct_epsf,
    )

    assert result.aperture_pixels == 20
    assert result.sky_pixels == 122
    assert result.wavelength_um == pytest.approx(1.28217232, abs=1e-7)
    assert result.bandwidth_um == pytest.approx(0.03077817, abs=1e-7)
    assert result.wavelength_provenance == "IMAGE alternate WCS W / WCS-WAVE"
    assert result.response_provenance is None
    assert result.flux_ujy == pytest.approx(6138.88, abs=0.05)
    assert result.independent_pixel_uncertainty_ujy == pytest.approx(127.80, abs=0.05)
    if correct_epsf:
        assert result.epsf_zone == (11, 12)
        assert result.epsf_throughput == pytest.approx(0.986247, abs=1e-5)
        assert result.corrected_flux_ujy == pytest.approx(6224.49, abs=0.1)
        assert result.corrected_independent_pixel_uncertainty_ujy == pytest.approx(129.58, abs=0.05)
    else:
        assert result.corrected_flux_ujy is None


def test_fits_aperture_without_spectral_table(science_frame):
    frame = science_frame()
    header = read_observation(frame.path).science_header
    position = pixel_to_sky(celestial_wcs(header), 16, 16)
    result = measure_fits_aperture(frame.path, position, radius=2, annulus=(4, 6))

    assert result.wavelength_um is None
    assert result.bandwidth_um is None
    assert result.wavelength_provenance is None


def test_epsf_correction_recovers_injected_signal(science_frame):
    from astropy.io import fits

    from spherex_reduction.epsf import local_epsf

    frame = science_frame(bad_pixels=((16, 19),))
    observation = read_observation(frame.path)
    wcs = celestial_wcs(observation.science_header)
    x, y = 16.2, 16.3
    position = pixel_to_sky(wcs, x, y)
    coordinates = (np.arange(25) - 12) / 2
    kernel = np.exp(-(coordinates[:, None] ** 2 + coordinates**2) / 8)
    columns = [
        fits.Column(name=name, format=fmt, array=[value])
        for name, fmt, value in (
            ("XCENTER", "D", x),
            ("YCENTER", "D", y),
            ("BINX", "J", 3),
            ("BINY", "J", 4),
        )
    ]
    columns.append(fits.Column(name="EPSF", format="625D", dim="(25,25)", array=[kernel]))
    epsf = fits.BinTableHDU.from_columns(columns)
    epsf.header["OVSMPX"] = epsf.header["OVSMPY"] = 2
    yy, xx = np.indices(observation.science.shape)
    profile = local_epsf(epsf, x, y).model(xx, yy)
    observation = replace(observation, science=5 + 50 * profile / profile.sum())

    measurement = measure_aperture(observation, position, radius=2, annulus=(3, 5), epsf=epsf)

    area = (6 * u.arcsec).to_value(u.rad) ** 2 * u.sr
    expected = (50 * u.MJy / u.sr * area).to_value(u.uJy)
    assert measurement.epsf_zone == (3, 4)
    assert 0 < measurement.epsf_throughput < 1
    assert measurement.flux_ujy < expected
    assert measurement.corrected_flux_ujy == pytest.approx(expected, rel=1e-6)
    assert measurement.corrected_independent_pixel_uncertainty_ujy == pytest.approx(
        measurement.independent_pixel_uncertainty_ujy / measurement.epsf_throughput
    )


def test_unflagged_annulus_star_does_not_bias_flux(science_frame):
    frame = science_frame()
    observation = read_observation(frame.path)
    yy, xx = np.indices(observation.science.shape)
    star = 2 * np.exp(-((xx - 24) ** 2 + (yy - 16) ** 2) / 2)
    observation = replace(observation, science=5 + star)
    position = pixel_to_sky(celestial_wcs(observation.science_header), 16, 16)

    result = measure_aperture(observation, position, radius=3, annulus=(6, 10))

    assert abs(result.flux_ujy) < 0.01 * result.independent_pixel_uncertainty_ujy


@pytest.mark.parametrize("x", [-5, 2])
def test_no_coverage_has_distinct_reason(science_frame, x):
    observation = read_observation(science_frame().path)
    position = pixel_to_sky(celestial_wcs(observation.science_header), x, 16)

    with pytest.raises(ApertureError) as error:
        measure_aperture(observation, position, radius=2, annulus=(4, 6))
    assert error.value.reason is ApertureReason.NO_COVERAGE


def test_the_opposite_point_of_the_sky_has_no_coverage(science_frame):
    observation = read_observation(science_frame().path)
    here = pixel_to_sky(celestial_wcs(observation.science_header), 16, 16)
    opposite = here.directional_offset_by(0 * u.deg, 180 * u.deg)

    with pytest.raises(ApertureError) as error:
        measure_aperture(observation, opposite, radius=2, annulus=(4, 6))
    assert error.value.reason is ApertureReason.NO_COVERAGE


@pytest.mark.parametrize("invalid", ["radii", "flags", "unit"])
def test_invalid_input_has_distinct_reason(science_frame, invalid):
    observation = read_observation(science_frame().path)
    position = pixel_to_sky(celestial_wcs(observation.science_header), 16, 16)
    if invalid == "flags":
        observation = replace(observation, flags=None)
    if invalid == "unit":
        observation.science_header["BUNIT"] = "seconds"
    radius = -1 if invalid == "radii" else 2

    with pytest.raises(ApertureError) as error:
        measure_aperture(observation, position, radius=radius, annulus=(4, 6))
    assert error.value.reason is ApertureReason.INVALID_INPUT
