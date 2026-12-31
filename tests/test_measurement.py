"""The science of a measurement job, on seeded fixtures."""

import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from conftest import EAST_ARCSEC_PER_DAY, MOVER_START, job_input

from spherex_reduction.comparison import InputChanged, JobRejected, compare
from spherex_reduction.measurement import TrackMember, measure, sky_annulus
from spherex_reduction.synthetic import inject_epoch
from spherex_reduction.wcs import celestial_wcs, pixel_to_sky

STORED = ("plane_selector", "x_pixel", "y_pixel", "pixel_covariance", "ra_deg", "dec_deg",
          "sigma_ra_arcsec", "sigma_dec_arcsec", "ra_dec_corr", "flux_ujy",
          "flux_uncertainty_ujy")  # fmt: skip


def members_of(track, inputs):
    files = {item.archive_id: item for item in inputs}
    return [
        TrackMember(
            files[member.detection.archive_id],
            {name: getattr(member.detection, name) for name in STORED},
        )
        for member in track.candidate.members
    ]


def mover_on(item, day):
    start = pixel_to_sky(celestial_wcs(fits.getheader(item.path, "IMAGE")), *MOVER_START)
    return start.spherical_offsets_by(day * EAST_ARCSEC_PER_DAY * u.arcsec, 0 * u.arcsec)


def test_the_annulus_is_the_validated_one_and_grows_with_the_aperture():
    assert sky_annulus(2.5) == (5.0, 9.0)
    assert sky_annulus(50) == (52.5, 56.5)


def test_a_fixed_position_keeps_gaps_and_signed_flux(science_frame):
    bright, masked = science_frame("bright"), science_frame("masked", bad_pixels=[(16, 17)])
    sky = pixel_to_sky(celestial_wcs(fits.getheader(bright.path, "IMAGE")), 16, 16)
    truth = inject_epoch(bright.path, sky, 120)
    with fits.open(bright.path, mode="update") as hdus:
        hdus["IMAGE"].data = truth.science
    inputs = [job_input(bright.path), job_input(masked.path)]

    seen = measure(inputs, (sky.ra.deg, sky.dec.deg), 4)
    first, second = seen.epochs
    area = (6 * u.arcsec).to_value(u.rad) ** 2 * u.sr
    expected = ((truth.science - bright.science).sum() * u.MJy / u.sr * area).to_value(u.uJy)
    assert first.status == "measured"
    assert first.aperture.flux_ujy == pytest.approx(
        expected, abs=4 * first.aperture.independent_pixel_uncertainty_ujy
    )
    assert (first.pixel_flags, second.pixel_flags) == (0, 1 << 6)
    assert (second.status, second.aperture) == ("masked", None)

    corner = pixel_to_sky(celestial_wcs(fits.getheader(bright.path, "IMAGE")), 2, 2)
    for position in ((corner.ra.deg, corner.dec.deg), (300.0, -30.0)):  # edge, opposite sky
        assert [e.status for e in measure(inputs, position, 2.5).epochs] == ["no_coverage"] * 2


def test_a_track_is_followed_to_an_image_it_was_not_detected_in(moving_field):
    inputs = moving_field(mover_missing=(1,))
    [track] = compare([inputs[0], inputs[2]]).tracks
    result = measure([inputs[1], inputs[2]], members_of(track, inputs), 2.5)
    for day, epoch in zip((1, 2), result.epochs, strict=True):
        truth = mover_on(inputs[0], day)
        followed = SkyCoord(epoch.ra_deg, epoch.dec_deg, unit="deg")
        assert truth.separation(followed).arcsec < 1
    gone, present = result.epochs
    assert abs(gone.aperture.flux_ujy) < 4 * gone.aperture.independent_pixel_uncertainty_ujy
    assert present.aperture.flux_ujy > 20 * present.aperture.independent_pixel_uncertainty_ujy


def test_a_track_is_not_followed_beyond_what_its_fit_supports(moving_field, science_frame):
    inputs = moving_field()
    members = members_of(compare(inputs).tracks[0], inputs)
    late = job_input(science_frame("late", midpoint="2025-08-09T06:28:00").path)
    with pytest.raises(JobRejected) as refused:
        measure([late], members, 2.5)
    assert refused.value.code == "TIME_SPAN_TOO_LONG"

    vague = [
        TrackMember(m.file, m.detection | {"sigma_ra_arcsec": 9.0, "sigma_dec_arcsec": 9.0})
        for m in members[:2]
    ]
    with pytest.raises(JobRejected) as refused:
        measure([inputs[2]], vague, 2.5)
    assert refused.value.code == "TRACK_POSITION_UNCERTAIN"


def test_unusable_files_are_told_apart(science_frame, tmp_path):
    centre = (120.0, 30.0)
    with pytest.raises(JobRejected) as refused:
        measure([job_input(science_frame("bare", omit=("FLAGS",)).path)], centre, 2.5)
    assert refused.value.code == "NOT_MEASURABLE"
    (tmp_path / "text.fits").write_text("not a FITS file")
    with pytest.raises(JobRejected) as refused:
        measure([job_input(tmp_path / "text.fits")], centre, 2.5)
    assert refused.value.code == "UNREADABLE_INPUT"
    changed = job_input(science_frame("changed").path)
    changed.path.write_bytes(changed.path.read_bytes() + b"\0")
    with pytest.raises(InputChanged):
        measure([changed], centre, 2.5)
