import numpy as np
import pytest
from astropy import units as u

from spherex_reduction.fits_reader import read_observation
from spherex_reduction.preprocessing import preprocess_image
from spherex_reduction.quality import flag_bits, noise_arrays


def test_seeded_fits_reproduces_science_and_ancillary_arrays(science_frame):
    first = science_frame("first")
    second = science_frame("second")
    different = science_frame("different", seed=43)
    read_first = read_observation(first.path)
    read_second = read_observation(second.path)
    np.testing.assert_array_equal(read_first.science, first.science)
    np.testing.assert_array_equal(read_first.science, read_second.science)
    assert not np.array_equal(first.science, different.science)
    np.testing.assert_array_equal(read_first.variance, 0.25)
    np.testing.assert_array_equal(read_first.flags, 0)


def test_missing_ancillary_planes_remain_missing(science_frame):
    frame = science_frame(omit=("VARIANCE", "FLAGS"))
    observation = read_observation(frame.path)
    np.testing.assert_array_equal(observation.science, frame.science)
    assert observation.variance is None
    assert observation.flags is None
    assert observation.variance_header is None
    assert observation.flags_header is None


def test_seeded_fixture_can_mask_known_pixels(science_frame):
    frame = science_frame(bad_pixels=((7, 11), (10, 12)))
    obs = read_observation(frame.path)
    noise = noise_arrays(obs.science, obs.variance, obs.flags, flag_bits(obs.flags_header))
    np.testing.assert_array_equal(np.argwhere(~noise.valid), [[7, 11], [10, 12]])
    np.testing.assert_array_equal(noise.weight[~noise.valid], 0)


def test_low_signal_truth_is_known_below_per_pixel_noise(low_signal_frame):
    frame, truth = low_signal_frame
    added = truth.science - frame.science
    np.testing.assert_allclose(added.sum(), truth.signal_sum)
    assert 0 < added.max() < np.sqrt(truth.observation.variance[16, 15])
    np.testing.assert_allclose([truth.x, truth.y], [15.3, 16.7])


def test_blend_preserves_both_source_truth_records(blended_sources_frame):
    frame, blended, (first, second) = blended_sources_frame
    np.testing.assert_allclose((blended - frame.science).sum(), 27)
    np.testing.assert_allclose([first.signal_sum, second.signal_sum], [18, 9])
    np.testing.assert_allclose(second.x - first.x, 2)
    assert first.science[16, 16] > frame.science[16, 16]
    assert second.science[16, 16] > frame.science[16, 16]


def test_irregular_motion_fixture_has_expected_times_and_offsets(irregular_motion_frames):
    _, first = irregular_motion_frames[0]
    for day, (frame, truth) in zip((0, 1, 4), irregular_motion_frames, strict=True):
        np.testing.assert_allclose((truth.midpoint - first.midpoint).to_value(u.day), day)
        east, north = first.sky.spherical_offsets_to(truth.sky)
        np.testing.assert_allclose([east.arcsec, north.arcsec], [day, -2 * day], atol=1e-8)
        np.testing.assert_allclose((truth.science - frame.science).sum(), 18)


@pytest.mark.parametrize("missing", ["VARIANCE", "FLAGS"])
def test_preprocessing_refuses_missing_quality_plane(science_frame, missing):
    frame = science_frame(omit=(missing,))
    with pytest.raises(ValueError, match="requires VARIANCE and FLAGS"):
        preprocess_image(read_observation(frame.path))


def test_preprocessing_excludes_bad_pixels_from_sky_estimate(science_frame):
    frame = science_frame(bad_pixels=((7, 11), (10, 12)))
    observation = read_observation(frame.path)
    result = preprocess_image(observation)
    expected_sky = frame.science.copy()
    expected_sky[7, 11] = np.nan
    expected_sky[10, 12] = np.nan
    assert result.background_pixel_count == frame.science.size - 2
    assert result.background == np.nanmedian(expected_sky)
    np.testing.assert_array_equal(np.isnan(result.science), np.isnan(expected_sky))
    np.testing.assert_array_equal(result.noise.weight[np.isnan(expected_sky)], 0)
    np.testing.assert_array_equal(observation.science, frame.science)
