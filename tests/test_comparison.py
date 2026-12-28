"""The science stages of a comparison job, on seeded fixtures."""

import hashlib
from pathlib import Path

import pytest
from astropy import units as u
from astropy.io import fits

from services.api.candidate_store import decode_quality_flags
from spherex_reduction import comparison
from spherex_reduction.comparison import (
    ComparisonRejected,
    Cutout,
    InputChanged,
    JobInput,
    check_suitability,
    compare,
    detect_epochs,
    summarize_inputs,
    verify_input,
)
from spherex_reduction.synthetic import inject_epoch
from spherex_reduction.track_quality import TrackQualityFlag, quality_mask
from spherex_reduction.wcs import celestial_wcs, pixel_to_sky

STARS = ((8, 8), (24, 9))
MOVER_START = (9, 20)
EAST_ARCSEC_PER_DAY = -36.0  # 1.5 arcsec per hour to the west, 6 pixels a day


def job_input(path, archive_id=None):
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return JobInput(archive_id or f"level2_{Path(path).stem}", Path(path), digest)


@pytest.fixture
def moving_field(science_frame):
    """Two fixed stars and one mover, on as many consecutive days as asked."""

    def build(days=(0, 1, 2), *, mover_missing=(), **frame):
        inputs = []
        for day in days:
            made = science_frame(
                f"field-{day}", seed=100 + day, midpoint=f"2025-08-{day + 1:02d}T06:28:00", **frame
            )
            wcs = celestial_wcs(fits.getheader(made.path, "IMAGE"))
            positions = [pixel_to_sky(wcs, *star) for star in STARS]
            if day not in mover_missing:
                start = pixel_to_sky(wcs, *MOVER_START)
                positions.append(
                    start.spherical_offsets_by(day * EAST_ARCSEC_PER_DAY * u.arcsec, 0 * u.arcsec)
                )
            with fits.open(made.path) as hdus:
                planes = fits.HDUList([hdu.copy() for hdu in hdus])
            for sky in positions:
                planes["IMAGE"].data = inject_epoch(made.path, sky, 120).science
                planes.writeto(made.path, overwrite=True)
            inputs.append(job_input(made.path))
        return inputs

    return build


def test_sources_are_measured_in_every_image(moving_field):
    epochs = detect_epochs(moving_field(), None)
    assert [len(epoch.detections) for epoch in epochs] == [3, 3, 3]
    first = sorted((d.x_pixel, d.y_pixel) for d in epochs[0].detections)
    for (x, y), truth in zip(first, sorted([*STARS, MOVER_START]), strict=True):
        assert (x, y) == pytest.approx(truth, abs=0.3)


def test_a_cutout_keeps_only_its_own_sources(moving_field):
    inputs = moving_field((0,))
    sky = pixel_to_sky(celestial_wcs(fits.getheader(inputs[0].path, "IMAGE")), *STARS[1])
    [epoch] = detect_epochs(inputs, Cutout(sky.ra.deg, sky.dec.deg, 0.5))
    [detection] = epoch.detections
    assert (detection.x_pixel, detection.y_pixel) == pytest.approx(STARS[1], abs=0.3)


def test_unsuitable_inputs_are_rejected_with_the_a1_reason(moving_field):
    with pytest.raises(ComparisonRejected) as refused:
        check_suitability(summarize_inputs(moving_field((0, 1), omit=("VARIANCE",))), None)
    assert refused.value.code == "NO_VARIANCE"


def test_a_small_cutout_is_not_mistaken_for_missing_overlap(moving_field):
    [decision] = check_suitability(summarize_inputs(moving_field((0, 1))), Cutout(120.0, 30.0, 0.2))
    assert decision.allowed(comparison.Capability.DIRECT_TRACKING)


def test_inputs_beyond_the_validated_time_span_are_rejected(moving_field):
    with pytest.raises(ComparisonRejected) as refused:
        check_suitability(summarize_inputs(moving_field((0, 6), mover_missing=(6,))), None)
    assert refused.value.code == "TIME_SPAN_TOO_LONG"


def test_a_crowded_job_is_refused_before_fitting(moving_field, monkeypatch):
    inputs = moving_field((0, 1))
    monkeypatch.setattr(comparison, "MAX_SOURCE_PAIRS", 8)  # the field has 3 x 3
    with pytest.raises(ComparisonRejected) as refused:
        detect_epochs(inputs, None)
    assert refused.value.code == "TOO_MANY_SOURCES"


def test_changed_and_unreadable_files_are_told_apart(moving_field, tmp_path):
    [item] = moving_field((0,))
    verify_input(item)
    item.path.write_bytes(b"not a FITS file")
    with pytest.raises(InputChanged):
        verify_input(item)
    with pytest.raises(ComparisonRejected) as refused:
        summarize_inputs([item])
    assert refused.value.code == "UNREADABLE_INPUT"


def test_the_mover_is_linked_and_the_stars_are_not(moving_field):
    result = compare(moving_field())
    [track] = result.tracks
    assert len(track.candidate.members) == 3
    assert track.motion.east_arcsec_per_hour == pytest.approx(EAST_ARCSEC_PER_DAY / 24, abs=0.05)
    assert track.motion.north_arcsec_per_hour == pytest.approx(0, abs=0.05)
    assert track.quality.flags == ()
    assert result.stationary_pairs == 6  # two stars, three pairs of days
    # The fixture has no detector or wavelength map, so A1 closes the difference path.
    assert {str(d.fallback) for d in result.suitability} == {"direct_tracking"}


def test_an_image_without_any_source_counts_as_a_missing_epoch(moving_field, science_frame):
    empty = job_input(science_frame("empty", seed=7, midpoint="2025-08-04T06:28:00").path)
    [track] = compare([*moving_field(), empty]).tracks
    assert track.candidate.missing_epochs == (empty.archive_id,)
    assert track.quality.flags == (TrackQualityFlag.MISSING_EPOCHS,)


def test_the_stored_flag_mask_is_the_one_the_api_reads():
    assert quality_mask([]) == 0
    for flag in TrackQualityFlag:
        assert decode_quality_flags(quality_mask([flag, flag])) == [flag]
    assert decode_quality_flags(quality_mask(TrackQualityFlag)) == list(TrackQualityFlag)
