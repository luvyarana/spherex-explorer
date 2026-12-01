from dataclasses import replace

import numpy as np
import pytest
from astropy import units as u

from spherex_reduction.fits_reader import read_observation
from spherex_reduction.photometry import measure_aperture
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
    with pytest.raises(ValueError, match="aperture has missing or unusable pixels"):
        measure_aperture(observation, position, radius=2, annulus=(4, 6))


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
        expected = scale * np.sqrt(0.25 * (n + n**2 / m))
        assert result.independent_pixel_uncertainty_ujy == pytest.approx(expected, rel=1e-6)
