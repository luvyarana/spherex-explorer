from dataclasses import replace

import numpy as np

from spherex_reduction.direct_detection import detect_sources
from spherex_reduction.fits_reader import read_observation
from spherex_reduction.preprocessing import preprocess_image


def test_direct_detection_groups_positive_pixels_and_excludes_masked_peaks(science_frame):
    frame = science_frame(bad_pixels=((16, 18),))
    original = read_observation(frame.path)
    science = np.full_like(original.science, 5)
    science[16, 16:19] = [9, 8, 200]
    science[17, 15] = 8
    science[8, 8] = 0
    science[23, 24] = 8
    processed = preprocess_image(replace(original, science=science))

    first, second = detect_sources(processed, threshold=5)
    assert (first.peak_x, first.peak_y, first.peak_snr, first.pixel_count) == (16, 16, 8, 3)
    assert (second.peak_x, second.peak_y, second.pixel_count) == (24, 23, 1)
    assert first.touches_unusable_pixel
    assert not first.touches_edge
    assert not second.touches_unusable_pixel
    assert first.highest_neighbor_snr is None
    assert second.highest_neighbor_snr == 0
    assert detect_sources(processed, threshold=5, min_pixels=2) == (first,)


def test_edge_flag_checks_the_entire_group_not_only_the_peak(science_frame):
    original = read_observation(science_frame().path)
    science = np.full_like(original.science, 5)
    science[0, 10] = 8
    science[1, 10] = 10
    science[15, 15] = 9

    edge, interior = detect_sources(
        preprocess_image(replace(original, science=science)), threshold=5
    )
    assert (edge.peak_x, edge.peak_y) == (10, 1)
    assert edge.touches_edge
    assert not edge.touches_unusable_pixel
    assert not interior.touches_edge


def test_overflow_is_reported_separately_from_other_masked_neighbors(science_frame):
    original = read_observation(science_frame(bad_pixels=((20, 21),)).path)
    science = np.full_like(original.science, 5)
    science[10, 10:12] = [10, 200]
    science[20, 20] = 10
    flags = original.flags.copy()
    header = original.flags_header.copy()
    header["MSKN0001"] = "OVERFLOW"
    header["MSKM0001"] = 2
    flags[10, 11] = 2

    overflow, other = detect_sources(
        preprocess_image(replace(original, science=science, flags=flags, flags_header=header)),
        threshold=5,
    )
    assert (overflow.peak_x, overflow.peak_y) == (10, 10)
    assert overflow.touches_overflow and overflow.touches_unusable_pixel
    assert other.touches_unusable_pixel and not other.touches_overflow


def test_possible_spike_requires_a_single_pixel_with_usable_neighbors(science_frame):
    original = read_observation(science_frame(bad_pixels=((20, 21),)).path)
    science = np.full_like(original.science, 5)
    science[0, 8] = 10
    science[10, 10] = 10
    science[15, 14:16] = 10
    science[20, 20] = 10

    candidates = detect_sources(preprocess_image(replace(original, science=science)), threshold=5)
    assert [candidate.possible_spike for candidate in candidates] == [False, True, False, False]


def test_isolated_detection_reports_highest_neighbor_snr(science_frame):
    original = read_observation(science_frame().path)
    science = np.full_like(original.science, 5)
    science[10, 10] = 10
    science[9, 9] = 4
    science[10, 9] = 6

    (candidate,) = detect_sources(preprocess_image(replace(original, science=science)), threshold=5)
    assert candidate.possible_spike
    assert candidate.highest_neighbor_snr == 2
