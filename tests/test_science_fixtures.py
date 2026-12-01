import numpy as np

from spherex_reduction.fits_reader import read_observation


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
