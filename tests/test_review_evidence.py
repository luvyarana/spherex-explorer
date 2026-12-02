"""Tests for candidate review evidence (task A14).

Scenes are Task 21 associations of noise-free A12 detections, so the fitted
track passes exactly through its members and the predicted positions can be
checked against the true motion.
"""

import json
import os
from dataclasses import replace

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.time import Time
from astropy.wcs import WCS

from spherex_reduction.association import GATE_CHI2, associate, chi_square
from spherex_reduction.epoch_detections import EpochDetection
from spherex_reduction.motion import MotionEstimate
from spherex_reduction.review_evidence import (
    FORMAT_VERSION,
    NEAR_MISS_CHI2,
    InputPlane,
    build_review_packet,
    input_plane,
    inspect,
)

T0 = Time("2025-08-03T00:00:00", scale="utc")
SIGMA = 0.5  # arcsec
HOURS = [0.0, 1.0, 2.0, 3.0]
CENTRE = SkyCoord(150.0, 30.0, unit="deg")


def det(epoch, coord, hours, x=0.0):
    return EpochDetection(
        archive_id=f"level2_a14_e{epoch}",
        plane_selector="IMAGE",
        x_pixel=100.0 + x,
        y_pixel=200.0 + 10 * hours,
        pixel_covariance=(0.0067, 0.0, 0.0067),
        observation_time=T0 + hours * u.hour,
        ra_deg=float(coord.ra.deg) % 360.0,
        dec_deg=float(coord.dec.deg),
        sigma_ra_arcsec=SIGMA,
        sigma_dec_arcsec=SIGMA,
        ra_dec_corr=0.0,
        flux_ujy=100.0 + epoch,
        flux_uncertainty_ujy=5.0,
    )


def position(start, rate, pa, hours):
    return start.directional_offset_by(pa * u.deg, rate * hours * u.arcsec)


def mover(start=CENTRE, rate=20.0, pa=60.0, hours=HOURS):
    return [det(e, position(start, rate, pa, h), h) for e, h in enumerate(hours)]


def separation(prediction, coord):
    return SkyCoord(prediction.ra_deg, prediction.dec_deg, unit="deg").separation(coord).arcsec


def test_members_are_traced_to_their_input_planes():
    detections = mover()
    (track,) = associate(detections).tracks
    packet = build_review_packet(track)
    assert packet.format_version == FORMAT_VERSION
    assert packet.track_keys == tuple(d.key for d in detections)
    for evidence, d in zip(packet.members, detections, strict=True):
        assert (evidence.archive_id, evidence.plane_selector) == (d.archive_id, "IMAGE")
        assert (evidence.x_pixel, evidence.y_pixel) == (d.x_pixel, d.y_pixel)
        assert (evidence.ra_deg, evidence.dec_deg) == (d.ra_deg, d.dec_deg)
        assert evidence.flux_ujy == d.flux_ujy
        assert evidence.observation_time_utc == d.observation_time.utc.isot + "Z"
    assert packet.rate_arcsec_per_hour == pytest.approx(20.0, rel=1e-3)


def test_member_predictions_and_residuals_match_the_fit():
    detections = mover()
    (track,) = associate(detections).tracks
    packet = build_review_packet(track)
    for evidence, member in zip(packet.members, track.members, strict=True):
        assert evidence.chi2 == member.match_score
        residual = np.array([evidence.residual_east_arcsec, evidence.residual_north_arcsec])
        assert np.hypot(*residual) < 1e-3  # noise-free: the line passes through every member
        sky = SkyCoord(evidence.ra_deg, evidence.dec_deg, unit="deg")
        assert separation(evidence.predicted, sky) < 1e-3
        assert chi_square(residual, member.detection.sky_covariance_arcsec2) == pytest.approx(
            member.match_score, abs=1e-6
        )


def test_a_noisy_member_shows_its_offset_from_the_prediction():
    detections = mover()
    kicked = position(CENTRE, 20.0, 60.0, 2.0).spherical_offsets_by(1.0 * u.arcsec, 0 * u.arcsec)
    detections[2] = det(2, kicked, 2.0)
    (track,) = associate(detections).tracks
    packet = build_review_packet(track)
    worst = max(packet.members, key=lambda e: e.chi2)
    assert worst.archive_id == "level2_a14_e2"
    assert worst.residual_east_arcsec > 0.3  # the kick was 1 arcsec east, shared by the fit
    assert worst.chi2 == pytest.approx(max(m.match_score for m in track.members))


def test_competing_detections_are_shown_against_the_prediction():
    detections = mover()
    truth = position(CENTRE, 20.0, 60.0, 2.0)
    neighbour = det(2, truth.directional_offset_by(0 * u.deg, 1.2 * u.arcsec), 2.0, x=5.0)
    track = associate([*detections, neighbour]).tracks[0]  # the best of the two
    assert track.keys == frozenset(d.key for d in detections)
    assert track.alternatives == {"level2_a14_e2": (neighbour.key,)}

    lookup = {d.key: d for d in [*detections, neighbour]}
    packet = build_review_packet(track, detections=lookup)
    ((epoch, (alt,)),) = packet.alternatives
    assert epoch == "level2_a14_e2" and alt.key == neighbour.key
    assert alt.x_pixel == neighbour.x_pixel
    member = next(e for e in packet.members if e.archive_id == epoch)
    assert member.chi2 < alt.chi2 <= GATE_CHI2  # the chosen one fits better
    assert separation(alt.predicted, truth) < 0.05
    assert "competing_detections" in packet.flags
    assert packet.unresolved_alternatives == ()

    # without the lookup the alternative is still listed, not dropped
    bare = build_review_packet(track)
    assert bare.alternatives == () and bare.unresolved_alternatives == (neighbour.key,)


def test_a_missing_epoch_carries_the_predicted_position():
    detections = mover()
    gone = detections.pop(2)
    (track,) = associate(detections + [det(2, SkyCoord(10, -60, unit="deg"), 2.0)]).tracks
    assert track.missing_epochs == ("level2_a14_e2",)

    packet = build_review_packet(track, epoch_times={"level2_a14_e2": gone.observation_time})
    (missing,) = packet.missing_epochs
    assert missing.observation_time_utc == gone.observation_time.utc.isot + "Z"
    truth = SkyCoord(gone.ra_deg, gone.dec_deg, unit="deg")
    assert separation(missing.predicted, truth) < 0.01
    (sxx, sxy), (_, syy) = missing.predicted.covariance_arcsec2
    assert 0 < sxx < SIGMA**2 and 0 < syy < SIGMA**2  # interpolation is better than one point
    assert "missing_epochs" in packet.flags

    unknown = build_review_packet(track)
    assert unknown.missing_epochs[0].predicted is None


@pytest.mark.parametrize(
    ("start", "pa"),
    [(SkyCoord(359.99, 10.0, unit="deg"), 90.0), (SkyCoord(45.0, 89.99, unit="deg"), 0.0)],
)
def test_predictions_cross_ra_zero_and_the_pole(start, pa):
    detections = mover(start=start, rate=20.0, pa=pa)
    (track,) = associate(detections).tracks
    packet = build_review_packet(track)
    for evidence, d in zip(packet.members, detections, strict=True):
        assert separation(evidence.predicted, SkyCoord(d.ra_deg, d.dec_deg, unit="deg")) < 1e-3
        assert 0 <= evidence.predicted.ra_deg < 360


def test_the_packet_is_json_ready_and_leaves_the_track_unchanged():
    detections = mover()
    (track,) = associate(detections).tracks
    before = replace(track)
    text = json.dumps(build_review_packet(track).to_dict())
    loaded = json.loads(text)
    assert loaded["track_keys"] == [d.key for d in detections]
    assert len(loaded["members"]) == 4 and loaded["members"][0]["predicted"]["ra_deg"]
    assert track == before


def test_a_two_epoch_track_is_provisional():
    detections = mover(hours=[0.0, 2.0])
    (track,) = associate(detections).tracks
    packet = build_review_packet(track)
    assert packet.dof == 0 and "provisional" in packet.flags


# --- masks, flags and review flags -------------------------------------------

BITS = {"MP_NONFUNC": 6, "MP_SOURCE": 21}  # NONFUNC rejects; SOURCE is informational
N = 300


def plane(archive_id, flags=None, with_flags=True, crval=CENTRE):
    w = WCS(naxis=2)
    w.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    w.wcs.crval = [crval.ra.deg, crval.dec.deg]
    w.wcs.crpix = [N / 2 + 1, N / 2 + 1]
    w.wcs.cdelt = [-6.15 / 3600, 6.15 / 3600]
    if with_flags and flags is None:
        flags = np.zeros((N, N), np.int32)
    return InputPlane(archive_id, w, (N, N), flags, BITS if with_flags else {},
                      f"/d/{archive_id}.fits", "a" * 64)  # fmt: skip


def planes_for(detections, **overrides):
    out = {d.archive_id: plane(d.archive_id) for d in detections}
    out.update(overrides)
    return out


def test_member_pixels_report_their_flags_and_rejection():
    detections = mover()
    (track,) = associate(detections).tracks
    flags = np.zeros((N, N), np.int32)
    flags[220, 100] = 1 << 6  # NONFUNC at epoch 2's centroid (x=100, y=220)
    flags[221, 101] = 1 << 21  # SOURCE next to it: listed, not rejecting
    planes = planes_for(detections, level2_a14_e2=plane("level2_a14_e2", flags))
    packet = build_review_packet(track, planes=planes)
    bad = packet.members[2].inspection
    assert bad.flags == ("MP_NONFUNC", "MP_SOURCE") and bad.rejected
    assert bad.fits_uri == "/d/level2_a14_e2.fits" and bad.sha256 == "a" * 64
    assert all(not m.inspection.rejected and m.inspection.flags == ()
               for i, m in enumerate(packet.members) if i != 2)  # fmt: skip
    assert "masked_member" in packet.flags


def test_informational_and_undocumented_bits():
    detections = mover()
    (track,) = associate(detections).tracks
    source_only = np.zeros((N, N), np.int32)
    source_only[200, 100] = 1 << 21
    packet = build_review_packet(track, planes={"level2_a14_e0": plane("level2_a14_e0",
                                                                       source_only)})  # fmt: skip
    assert packet.members[0].inspection.flags == ("MP_SOURCE",)
    assert not packet.members[0].inspection.rejected and "masked_member" not in packet.flags
    assert packet.members[1].inspection is None  # no plane supplied for that epoch

    unknown = np.zeros((N, N), np.int32)
    unknown[200, 100] = 1 << 30
    packet = build_review_packet(track, planes={"level2_a14_e0": plane("level2_a14_e0", unknown)})
    assert (
        packet.members[0].inspection.flags == ("bit30",) and packet.members[0].inspection.rejected
    )


def _missing_scene():
    detections = mover()
    gone = detections.pop(2)
    (track,) = associate(detections + [det(2, SkyCoord(10, -60, unit="deg"), 2.0)]).tracks
    return track, gone


def _predicted_pixel(track, gone, p):
    packet = build_review_packet(track, epoch_times={gone.archive_id: gone.observation_time})
    pred = packet.missing_epochs[0].predicted
    x, y = p.wcs.world_to_pixel(SkyCoord(pred.ra_deg, pred.dec_deg, unit="deg"))
    return int(round(float(x))), int(round(float(y)))


def test_missing_epochs_say_why_they_are_missing():
    track, gone = _missing_scene()
    times = {gone.archive_id: gone.observation_time}
    clean = plane(gone.archive_id)
    x, y = _predicted_pixel(track, gone, clean)

    (m,) = build_review_packet(
        track, epoch_times=times, planes={gone.archive_id: clean}
    ).missing_epochs
    assert m.reason == "not_detected" and m.inspection.on_image

    flags = np.zeros((N, N), np.int32)
    flags[y, x] = 1 << 6
    masked = plane(gone.archive_id, flags)
    (m,) = build_review_packet(track, epoch_times=times,
                               planes={gone.archive_id: masked}).missing_epochs  # fmt: skip
    assert m.reason == "masked" and m.inspection.flags == ("MP_NONFUNC",)

    elsewhere = plane(gone.archive_id, crval=SkyCoord(160.0, 30.0, unit="deg"))
    (m,) = build_review_packet(track, epoch_times=times,
                               planes={gone.archive_id: elsewhere}).missing_epochs  # fmt: skip
    assert m.reason == "off_image" and not m.inspection.on_image

    no_flags = plane(gone.archive_id, with_flags=False)
    (m,) = build_review_packet(track, epoch_times=times,
                               planes={gone.archive_id: no_flags}).missing_epochs  # fmt: skip
    assert m.reason is None and m.inspection.on_image  # cannot tell masked from undetected


def test_blended_members_are_flagged():
    detections = mover()
    (track,) = associate(detections).tracks
    packet = build_review_packet(track, blends={detections[1].key: 2, detections[0].key: 1})
    assert [m.blend_group_size for m in packet.members] == [1, 2, None, None]
    assert "blended_member" in packet.flags
    assert "blended_member" not in build_review_packet(track, blends={detections[0].key: 1}).flags


def test_possible_proper_motion_comes_from_task_22():
    (track,) = associate(mover()).tracks
    slow = MotionEstimate(1e-4, 0.0, np.eye(2) * 1e-6, np.zeros((4, 2)), 0.0, 4)
    fast = MotionEstimate(20.0, 0.0, np.eye(2) * 1e-6, np.zeros((4, 2)), 0.0, 4)
    assert "possible_proper_motion" in build_review_packet(track, motion=slow).flags
    assert "possible_proper_motion" not in build_review_packet(track, motion=fast).flags


@pytest.mark.parametrize(
    ("rate", "near"), [(0.52, True), (0.56, False), (20.0, False), (275.0, True), (299.0, True)]
)
def test_rates_near_either_end_of_the_window_are_flagged(rate, near):
    (track,) = associate(mover()).tracks
    packet = build_review_packet(replace(track, rate_arcsec_per_hour=rate))
    assert ("rate_near_window_edge" in packet.flags) is near


SAMPLE = os.environ.get("SPHEREX_SAMPLE_FITS")


@pytest.mark.skipif(not SAMPLE, reason="set SPHEREX_SAMPLE_FITS to a SPHEREx Level 2 file")
def test_real_flags_plane_is_read_and_inspected():
    real = input_plane(SAMPLE)
    assert real.shape == (2040, 2040) and real.flags.shape == real.shape
    assert {"MP_NONFUNC", "MP_SOURCE"} <= set(real.bits)
    word = real.flags.astype(np.int64) & 0xFFFFFFFF
    y, x = np.argwhere(word & (1 << real.bits["MP_NONFUNC"]))[0]
    found = inspect(real, float(x), float(y))
    assert "MP_NONFUNC" in found.flags and found.rejected
    assert not inspect(real, -5.0, -5.0).on_image
    renamed = input_plane(SAMPLE, archive_id="level2_stored_name")
    assert renamed.archive_id == "level2_stored_name"
    assert real.archive_id == os.path.basename(SAMPLE).removesuffix(".fits")


def test_member_limits_apply_only_when_supplied():
    detections = mover()
    kicked = position(CENTRE, 20.0, 60.0, 2.0).spherical_offsets_by(1.0 * u.arcsec, 0 * u.arcsec)
    detections[2] = det(2, kicked, 2.0)
    (track,) = associate(detections).tracks
    assert max(m.match_score for m in track.members) > 0.1
    assert "member_outliers" not in build_review_packet(track).flags
    assert "member_outliers" in build_review_packet(track, max_member_chi2=0.1).flags


def test_a_detection_just_outside_the_gate_is_shown_not_hidden():
    track, gone = _missing_scene()
    times = {gone.archive_id: gone.observation_time}
    truth = SkyCoord(gone.ra_deg, gone.dec_deg, unit="deg")
    # 3 arcsec off with 0.5 arcsec errors: outside the gate, but plainly the object
    miss = det(2, truth.directional_offset_by(0 * u.deg, 3 * u.arcsec), 2.0, x=7.0)
    far = det(2, SkyCoord(10, -60, unit="deg"), 2.0, x=9.0)
    clean = plane(gone.archive_id)

    supplied = {d.key: d for d in (miss, far)}
    packet = build_review_packet(
        track, detections=supplied, epoch_times=times, planes={gone.archive_id: clean}
    )
    (m,) = packet.missing_epochs
    assert m.reason == "outside_gate"
    assert m.nearest.key == miss.key and GATE_CHI2 < m.nearest.chi2 <= NEAR_MISS_CHI2

    (m,) = build_review_packet(track, detections={far.key: far}, epoch_times=times,
                               planes={gone.archive_id: clean}).missing_epochs  # fmt: skip
    assert m.reason == "not_detected" and m.nearest is None


def test_a_missing_epoch_prediction_uses_the_planes_spacecraft_position():
    from test_association import HOURS_TWO_VISITS, _orbit, _seen_from_orbit

    seen = _seen_from_orbit(HOURS_TWO_VISITS)
    gone = seen.pop(1)  # 4 minutes after the first exposure
    stray = replace(gone, ra_deg=10.0, dec_deg=-60.0)  # keeps the epoch, far from the track
    (track, *_) = associate(seen + [stray]).tracks
    assert track.missing_epochs == (gone.archive_id,)
    times = {gone.archive_id: gone.observation_time}
    truth = SkyCoord(gone.ra_deg, gone.dec_deg, unit="deg")

    with_observer = replace(plane(gone.archive_id), observer_km=_orbit(0.07))
    without = plane(gone.archive_id)
    near = build_review_packet(track, epoch_times=times, planes={gone.archive_id: with_observer})
    far = build_review_packet(track, epoch_times=times, planes={gone.archive_id: without})
    assert separation(near.missing_epochs[0].predicted, truth) < 0.3
    assert separation(far.missing_epochs[0].predicted, truth) > 0.5  # parallax left out
