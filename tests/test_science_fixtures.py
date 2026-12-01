import numpy as np

from spherex_reduction.fits_reader import read_observation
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
