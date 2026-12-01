from dataclasses import replace

import numpy as np
import pytest
from astropy.io import fits

from spherex_reduction.fits_reader import FitsObservation
from spherex_reduction.preprocessing import preprocess_image

# Proposed absolute tolerance for the noiseless Task 10 fixture, in MJy/sr.
BACKGROUND_TOLERANCE_MJY_SR = 1e-12


@pytest.fixture
def observation():
    science = np.array([[5, 5, 5, 100], [5, 5, 5, 1000], [np.nan, 40, 5, 5]])
    variance = np.ones(science.shape)
    variance[2, 1] = 0
    flags = np.zeros(science.shape, dtype=np.int32)
    flags[0, 3] = 1 << 21
    flags[1, 3] = 1 << 26
    flags_header = fits.Header(
        {"MSKN0021": "SOURCE", "MSKM0021": 1 << 21, "MSKN0026": "BLOOM", "MSKM0026": 1 << 26}
    )
    return FitsObservation(
        science=science,
        variance=variance,
        flags=flags,
        primary_header=fits.Header(),
        science_header=fits.Header({"BUNIT": "MJy / sr"}),
        variance_header=fits.Header({"BUNIT": "MJy2 / sr2"}),
        flags_header=flags_header,
    )


def test_recovers_known_background_with_quality_and_source_masks(observation):
    original = observation.science.copy()
    result = preprocess_image(observation)
    assert result.background == pytest.approx(5, abs=BACKGROUND_TOLERANCE_MJY_SR, rel=0)
    assert result.background_pixel_count == 8
    assert result.science[0, 3] == 95
    assert np.isnan(result.science[1, 3])
    assert np.isnan(result.science[2, :2]).all()
    assert (result.noise.weight[~result.noise.valid] == 0).all()
    np.testing.assert_array_equal(observation.science, original)


def test_missing_variance_reports_why_preprocessing_cannot_run(observation):
    with pytest.raises(ValueError, match="requires VARIANCE and FLAGS"):
        preprocess_image(replace(observation, variance=None))


def test_no_usable_background_reports_why_preprocessing_cannot_run(observation):
    flags = np.full_like(observation.flags, 1 << 21)
    with pytest.raises(ValueError, match="No usable source-free pixels"):
        preprocess_image(replace(observation, flags=flags))


def test_variance_is_converted_to_science_units_before_weighting(observation):
    variance_header = fits.Header({"BUNIT": "Jy2 / sr2"})
    result = preprocess_image(
        replace(observation, variance=observation.variance * 1e12, variance_header=variance_header)
    )

    np.testing.assert_allclose(result.noise.variance[result.noise.valid], 1)
    np.testing.assert_allclose(result.noise.weight[result.noise.valid], 1)
