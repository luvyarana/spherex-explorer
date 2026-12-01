"""Tests for candidate review evidence (task A14).

Scenes are Task 21 associations of noise-free A12 detections, so the fitted
track passes exactly through its members and the predicted positions can be
checked against the true motion.
"""

import json
from dataclasses import replace

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.time import Time

from spherex_reduction.association import GATE_CHI2, associate, chi_square
from spherex_reduction.epoch_detections import EpochDetection
from spherex_reduction.review_evidence import FORMAT_VERSION, build_review_packet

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
