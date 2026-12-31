"""Tests for cross-epoch association (task 21).

Fixture scenes are built from A12 epoch detections with 0.5 arcsec position
errors: a mover among stationary stars, a competing neighbour, a missing epoch,
movers too fast or too slow for the allowed window, and tracks crossing RA 0
and the north pole.
"""

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.time import Time

from spherex_reduction.association import RateWindow, TangentPlane, associate
from spherex_reduction.epoch_detections import EpochDetection
from spherex_reduction.track_quality import MemberDiagnostic, TrackQualityFlag, assess_track

T0 = Time("2025-08-03T00:00:00", scale="utc")
SIGMA = 0.5  # arcsec


def det(epoch, ra, dec, hours, x=0.0):
    """An epoch detection on image ``epoch``; x only makes the key unique."""
    return EpochDetection(
        archive_id=f"level2_t21_e{epoch}",
        plane_selector="IMAGE",
        x_pixel=float(x),
        y_pixel=float(hours),
        pixel_covariance=(0.0067, 0.0, 0.0067),
        observation_time=T0 + hours * u.hour,
        ra_deg=float(ra) % 360.0,
        dec_deg=float(dec),
        sigma_ra_arcsec=SIGMA,
        sigma_dec_arcsec=SIGMA,
        ra_dec_corr=0.0,
        flux_ujy=100.0,
        flux_uncertainty_ujy=5.0,
    )


def mover(start, rate, pa_deg, hours, x=0):
    """Detections of a source moving at ``rate`` arcsec/hour towards ``pa_deg``."""
    out = []
    for epoch, h in enumerate(hours):
        p = start.directional_offset_by(pa_deg * u.deg, rate * h * u.arcsec)
        out.append(det(epoch, p.ra.deg, p.dec.deg, h, x=x))
    return out


def stars(centre, hours, count=4):
    """Stationary stars around ``centre`` in every epoch (the controls)."""
    out = []
    for k in range(count):
        # off the movers' paths (which run along 0, 60, 90 and 270 degrees)
        p = centre.directional_offset_by((30 + k * 90) * u.deg, (90 + 20 * k) * u.arcsec)
        out += [det(epoch, p.ra.deg, p.dec.deg, h, x=100 + k) for epoch, h in enumerate(hours)]
    return out


HOURS = [0.0, 1.0, 2.0, 3.0]
CENTRE = SkyCoord(150.0, 30.0, unit="deg")


def keys(detections):
    return frozenset(d.key for d in detections)


def test_a_mover_among_stars_is_found_and_stars_are_controls():
    track = mover(CENTRE, 20.0, 60.0, HOURS)
    result = associate(track + stars(CENTRE, HOURS))
    best = result.tracks[0]
    assert best.keys == keys(track)
    assert best.rate_arcsec_per_hour == pytest.approx(20.0, rel=1e-3)
    assert best.position_angle_deg == pytest.approx(60.0, abs=0.1)
    assert best.missing_epochs == ()
    assert best.dof == 4 and best.chi2 < 1e-6  # noiseless fixture
    assert all(m.match_score < 1e-6 for m in best.members)
    assert len(result.stationary_pairs) == 4 * 6  # 4 stars x 6 epoch pairs
    assert all(t.keys != keys(track) or t is best for t in result.tracks)
    star_keys = {k for pair in result.stationary_pairs for k in pair}
    assert not any(star_keys & t.keys for t in result.tracks)  # stars never in a track


def test_a_competing_neighbour_is_kept_as_an_alternative():
    track = mover(CENTRE, 20.0, 60.0, HOURS)
    true_epoch2 = track[2]
    p = SkyCoord(true_epoch2.ra_deg, true_epoch2.dec_deg, unit="deg")
    near = p.directional_offset_by(0 * u.deg, 1.0 * u.arcsec)  # 1 arcsec north: inside the gate
    neighbour = det(2, near.ra.deg, near.dec.deg, 2.0, x=7)
    result = associate(track + [neighbour])
    best = result.tracks[0]
    assert best.keys == keys(track)  # the better match wins
    assert best.ambiguous
    assert best.alternatives == {"level2_t21_e2": (neighbour.key,)}
    review = assess_track(best)
    assert review.flags == (TrackQualityFlag.COMPETING_DETECTIONS,)
    assert review.alternatives == ((true_epoch2.archive_id, (neighbour.key,)),)


def test_a_missing_epoch_is_recorded_not_filled():
    track = mover(CENTRE, 20.0, 60.0, HOURS)
    result = associate([d for d in track if d.archive_id != "level2_t21_e2"] + stars(CENTRE, HOURS))
    best = result.tracks[0]
    assert len(best.members) == 3
    assert best.missing_epochs == ("level2_t21_e2",)
    review = assess_track(best)
    assert TrackQualityFlag.MISSING_EPOCHS in review.flags
    assert review.missing_epochs == ("level2_t21_e2",)
    assert best.keys == keys([d for d in track if d.archive_id != "level2_t21_e2"])


@pytest.mark.parametrize("rate", [1000.0, 1.0])
def test_disallowed_rates_are_excluded(rate):
    # 1000 arcsec/h is above the window; 1 arcsec/h over 10 hours moves 10 arcsec
    # (clearly not stationary) but is below a window starting at 2 arcsec/h
    hours = [0.0, 10.0, 20.0]
    result = associate(mover(CENTRE, rate, 45.0, hours), RateWindow(2.0, 300.0))
    assert result.tracks == ()
    assert result.rejected_rate_pairs == 3


def test_an_allowed_slow_mover_is_found_with_a_wider_window():
    hours = [0.0, 10.0, 20.0]
    result = associate(mover(CENTRE, 1.0, 45.0, hours), RateWindow(0.5, 300.0))
    assert result.tracks[0].rate_arcsec_per_hour == pytest.approx(1.0, rel=1e-3)


def test_two_movers_crossing_paths_stay_separate():
    a = mover(CENTRE, 20.0, 90.0, HOURS, x=1)
    start_b = CENTRE.directional_offset_by(90 * u.deg, 60 * u.arcsec)
    b = mover(start_b, 20.0, 270.0, HOURS, x=2)  # head-on, meeting halfway
    result = associate(a + b)
    found = {t.keys for t in result.tracks if len(t.members) == 4}
    assert keys(a) in found and keys(b) in found
    assert len(result.stationary_pairs) == 4  # their crossings, recorded as controls only


def test_association_across_ra_zero():
    start = SkyCoord(359.995, 5.0, unit="deg")
    track = mover(start, 20.0, 90.0, HOURS)  # moving east, through RA 0
    assert track[0].ra_deg > 359.0 and track[-1].ra_deg < 1.0
    result = associate(track + stars(start, HOURS))
    assert result.tracks[0].keys == keys(track)
    assert result.tracks[0].rate_arcsec_per_hour == pytest.approx(20.0, rel=1e-3)


def test_association_across_the_north_pole():
    start = SkyCoord(0.0, 89.99, unit="deg")
    track = mover(start, 20.0, 0.0, HOURS)  # moving north, over the pole
    assert track[0].ra_deg == pytest.approx(0.0, abs=1e-6)
    assert track[-1].ra_deg == pytest.approx(180.0, abs=1e-6)
    result = associate(track + stars(start, HOURS))
    assert result.tracks[0].keys == keys(track)
    assert result.tracks[0].rate_arcsec_per_hour == pytest.approx(20.0, rel=1e-3)


def test_noisy_positions_give_a_sensible_chi_square():
    rng = np.random.default_rng(5)
    track = []
    for d in mover(CENTRE, 20.0, 60.0, [0, 1, 2, 3, 4, 5]):
        p = SkyCoord(d.ra_deg, d.dec_deg, unit="deg").spherical_offsets_by(
            rng.normal(0, SIGMA) * u.arcsec, rng.normal(0, SIGMA) * u.arcsec
        )
        track.append(det(int(d.archive_id[-1]), p.ra.deg, p.dec.deg, d.y_pixel))
    best = associate(track).tracks[0]
    assert best.keys == keys(track)
    assert best.dof == 8
    assert best.chi2 < 30  # chi-square with 8 dof: 99.97th percentile is ~29


def test_result_is_deterministic():
    scene = mover(CENTRE, 20.0, 60.0, HOURS) + stars(CENTRE, HOURS)
    assert associate(scene) == associate(list(reversed(scene)))


@pytest.mark.parametrize("hours", [[0.0, 2.0], [0.0, 2.0, 5.0]])
def test_motion_estimate_reports_rate_covariance_and_residuals(hours):
    from spherex_reduction.motion import estimate_motion

    detections = mover(SkyCoord(359.999, 30, unit="deg"), 7, 90, hours)
    track = associate(detections).tracks[0]
    estimate = estimate_motion(track, max_span_hours=6)

    assert estimate.east_arcsec_per_hour == pytest.approx(7, abs=1e-5)
    assert estimate.north_arcsec_per_hour == pytest.approx(0, abs=1e-5)
    expected = SIGMA**2 / np.sum((hours - np.mean(hours)) ** 2)
    np.testing.assert_allclose(estimate.rate_covariance, np.eye(2) * expected)
    np.testing.assert_allclose(estimate.residuals_arcsec, 0, atol=1e-5)
    assert estimate.provisional == (len(hours) == 2)


def test_motion_rejects_arcs_outside_validated_span():
    from spherex_reduction.motion import estimate_motion

    track = associate(mover(CENTRE, 7, 90, [0, 2, 5])).tracks[0]
    with pytest.raises(ValueError, match="outside the validated"):
        estimate_motion(track, max_span_hours=4)


def test_track_review_preserves_alternatives_and_missing_epochs():
    from dataclasses import replace

    [track] = associate(mover(CENTRE, 7, 90, [0, 2])).tracks
    candidate = replace(
        track, missing_epochs=("missing",), alternatives={"later": ("alternative-key",)}
    )

    review = assess_track(candidate)

    assert review.flags == (
        TrackQualityFlag.PROVISIONAL,
        TrackQualityFlag.MISSING_EPOCHS,
        TrackQualityFlag.COMPETING_DETECTIONS,
    )
    assert review.missing_epochs == ("missing",)
    assert review.alternatives == (("later", ("alternative-key",)),)
    assert candidate.keys == track.keys


def test_track_review_flags_out_of_window_motion_and_poor_fit():
    from dataclasses import replace

    [track] = associate(mover(CENTRE, 7, 90, [0, 2, 5])).tracks
    candidate = replace(track, chi2=12)
    window = RateWindow(max_arcsec_per_hour=6)

    assert assess_track(candidate, rate_window=window, max_reduced_chi2=4).flags == (
        TrackQualityFlag.OUTSIDE_RATE_WINDOW,
        TrackQualityFlag.POOR_FIT,
    )
    assert assess_track(track, max_reduced_chi2=4).flags == ()
    with pytest.raises(ValueError, match="finite and positive"):
        assess_track(track, max_reduced_chi2=float("nan"))


def test_track_review_identifies_member_outliers_without_removing_links():
    from dataclasses import replace

    [track] = associate(mover(CENTRE, 7, 90, [0, 2, 5])).tracks
    first, middle, last = track.members
    candidate = replace(track, members=(first, replace(middle, match_score=15), last))

    review = assess_track(candidate, max_member_chi2=10)

    assert review.flags == (TrackQualityFlag.MEMBER_OUTLIERS,)
    assert review.member_outliers == (
        MemberDiagnostic(middle.detection.key, middle.detection.archive_id, 15),
    )
    assert candidate.keys == track.keys


def test_member_outlier_threshold_does_not_interpret_two_epoch_fit():
    [track] = associate(mover(CENTRE, 7, 90, [0, 2])).tracks

    review = assess_track(track, max_member_chi2=1e-20)
    assert review.flags == (TrackQualityFlag.PROVISIONAL,)
    assert review.member_outliers == ()


def test_stellar_rate_requires_an_explicit_lower_association_gate():
    from dataclasses import replace

    from spherex_reduction.motion import MotionRegime, estimate_motion

    rate = 0.001
    detections = [
        replace(detection, sigma_ra_arcsec=1e-5, sigma_dec_arcsec=1e-5)
        for detection in mover(CENTRE, rate, 90, [0, 2, 5])
    ]
    assert not associate(detections).tracks
    result = associate(detections, rates=RateWindow(min_arcsec_per_hour=0))
    estimate = estimate_motion(result.tracks[0], max_span_hours=6)
    regime = estimate.motion_regime(stellar_ceiling_arcsec_per_hour=10 / (365.25 * 24))
    assert regime is MotionRegime.POSSIBLE_PROPER_MOTION


def test_pair_prefilter_changes_no_result(monkeypatch):
    """The KD-tree prefilter gives exactly what trying every pair gives."""
    from itertools import combinations

    import spherex_reduction.association as association

    rng = np.random.default_rng(7)
    scene = stars(CENTRE, HOURS, count=4)
    for k in range(6):  # movers of many rates, some outside the window
        start = CENTRE.directional_offset_by(rng.uniform(0, 360) * u.deg, 200 * u.arcsec)
        rate = [0.3, 2.0, 20.0, 120.0, 290.0, 400.0][k]
        scene += mover(start, rate, rng.uniform(0, 360), HOURS, x=10 + k)
    for epoch, h in enumerate(HOURS):  # unrelated detections across a wide field
        for n in range(30):
            p = CENTRE.directional_offset_by(rng.uniform(0, 360) * u.deg,
                                             rng.uniform(0, 3600) * u.arcsec)  # fmt: skip
            scene.append(det(epoch, p.ra.deg, p.dec.deg, h, x=1000 + n))

    def every_pair(epochs, order, rates):
        return [
            (a, b)
            for i, j in combinations(range(len(order)), 2)
            for a in epochs[order[i]]
            for b in epochs[order[j]]
        ]

    for window in (RateWindow(), RateWindow(1.0, 50.0)):
        fast = associate(scene, window)
        monkeypatch.setattr(association, "_candidate_pairs", every_pair)
        slow = associate(scene, window)
        monkeypatch.undo()
        assert fast == slow
        assert len(fast.tracks) >= 3


# --- spacecraft parallax ---------------------------------------------------------------

ORBIT_KM = 7000.0  # radius of a low circular orbit
ORBIT_HOURS = 98.0 / 60.0


def _orbit(hours: float) -> tuple[float, float, float]:
    """A polar circular orbit, geocentric km."""
    phase = 2 * np.pi * hours / ORBIT_HOURS
    return (ORBIT_KM * np.cos(phase), 0.0, ORBIT_KM * np.sin(phase))


def _seen_from_orbit(hours_list, distance_au=2.5, rate=23.0, pa=75.0, sigma=0.05):
    """A mover's apparent positions, shifted by parallax as seen from the orbit."""
    from spherex_reduction.association import TangentPlane, parallax_shift

    plane = TangentPlane(CENTRE.ra.deg, CENTRE.dec.deg)
    rng = np.random.default_rng(3)
    out = []
    for i, h in enumerate(hours_list):
        geocentric = CENTRE.directional_offset_by(pa * u.deg, rate * h * u.arcsec)
        east, north = parallax_shift(plane, _orbit(h)) / distance_au + rng.normal(0, sigma, 2)
        seen = geocentric.spherical_offsets_by(east * u.arcsec, north * u.arcsec)
        out.append(
            EpochDetection(
                archive_id=f"level2_par_e{i}", plane_selector="IMAGE", x_pixel=float(i),
                y_pixel=0.0, pixel_covariance=(0.01, 0.0, 0.01),
                observation_time=T0 + h * u.hour, ra_deg=float(seen.ra.deg),
                dec_deg=float(seen.dec.deg), sigma_ra_arcsec=sigma, sigma_dec_arcsec=sigma,
                ra_dec_corr=0.0, flux_ujy=100.0, flux_uncertainty_ujy=5.0,
                observer_km=_orbit(h),
            )
        )  # fmt: skip
    return out


HOURS_TWO_VISITS = [0.0, 0.07, 48.0, 48.07]  # two exposures 4 minutes apart, twice


def test_parallax_from_the_orbit_links_all_epochs_and_recovers_the_distance():
    from spherex_reduction.association import TangentPlane, fit_track

    detections = _seen_from_orbit(HOURS_TWO_VISITS)
    (track, *_) = associate(detections).tracks
    assert len(track.members) == 4
    assert track.dof == 4 and track.chi2 / track.dof < 3
    plane = TangentPlane(detections[0].ra_deg, detections[0].dec_deg)
    fit = fit_track(plane, detections, detections[0])
    assert 1 / fit.inverse_distance_au == pytest.approx(2.5, rel=0.1)
    assert float(np.hypot(*fit.v)) == pytest.approx(23.0, rel=0.001)


def test_without_observer_positions_the_same_mover_does_not_fit_a_line():
    from dataclasses import replace

    from spherex_reduction.association import TangentPlane, fit_track

    detections = [replace(d, observer_km=None) for d in _seen_from_orbit(HOURS_TWO_VISITS)]
    plane = TangentPlane(detections[0].ra_deg, detections[0].dec_deg)
    fit = fit_track(plane, detections, detections[0])
    assert fit.inverse_distance_au is None
    chi2 = sum(
        float(fit.residual(d) @ np.linalg.solve(d.sky_covariance_arcsec2, fit.residual(d)))
        for d in detections
    )
    assert chi2 / 4 > 20  # parallax of ~1 arcsec against 0.05 arcsec errors


def test_a_distant_object_gets_no_parallax():
    from spherex_reduction.association import TangentPlane, fit_track

    far = _seen_from_orbit(HOURS_TWO_VISITS, distance_au=1e9, rate=5.0)
    plane = TangentPlane(far[0].ra_deg, far[0].dec_deg)
    fit = fit_track(plane, far, far[0])
    assert abs(fit.inverse_distance_au) < 3 * np.sqrt(fit.cov[4, 4])


# --- seed significance (4 sigma confidence tier) ----------------------------------------


def test_a_pair_clears_the_rate_floor_only_when_its_motion_is_well_beyond_noise():
    from spherex_reduction.association import clears_rate_floor

    start = det(0, 150.0, 30.0, 0.0)
    noise = CENTRE.directional_offset_by(90 * u.deg, 2.4 * u.arcsec)
    clear = CENTRE.directional_offset_by(90 * u.deg, 10.0 * u.arcsec)
    window = RateWindow()
    # 2.4 arcsec in 2 h with 0.5 arcsec errors: 1.2 arcsec/h, sigma 0.35: under 4 sigma
    assert not clears_rate_floor(start, det(1, noise.ra.deg, noise.dec.deg, 2.0), window)
    assert clears_rate_floor(start, det(1, clear.ra.deg, clear.dec.deg, 2.0), window)
    assert not clears_rate_floor(start, det(1, 150.0, 30.0, 0.0, x=1), window)  # same time


def test_a_slow_mover_is_kept_but_flagged_for_review():
    # 1.6 arcsec/h over 2 h: 3.2 arcsec apart, so not stationary (limit 2.4 arcsec),
    # but 1.6 - 4 x 0.35 = 0.19 arcsec/h is under the 0.5 arcsec/h floor
    slow = mover(CENTRE, 1.6, 90.0, [0.0, 2.0])
    fast = mover(CENTRE.directional_offset_by(0 * u.deg, 600 * u.arcsec), 20.0, 60.0,
                 [0.0, 2.0], x=50)  # fmt: skip
    tracks = associate(slow + fast).tracks
    by_rate = {round(t.rate_arcsec_per_hour, 1): t for t in tracks}
    assert set(by_rate) == {1.6, 20.0}
    assert not by_rate[1.6].high_confidence and by_rate[20.0].high_confidence
    assert TrackQualityFlag.LOW_SEED_SIGNIFICANCE in assess_track(by_rate[1.6]).flags
    assert TrackQualityFlag.LOW_SEED_SIGNIFICANCE not in assess_track(by_rate[20.0]).flags


def test_four_sigma_removes_almost_all_false_tracks_in_stationary_controls():
    # Sainy's A15 control: 4 stationary sources, 3 epochs over 2 h, SNR 10 errors
    rng = np.random.default_rng(15)
    sigma = 0.744
    false_fields = confident_fields = 0
    for _ in range(600):
        detections = []
        for k in range(4):
            truth = CENTRE.directional_offset_by((45 + 90 * k) * u.deg, (5000 + 100 * k) * u.arcsec)
            for epoch, h in enumerate((0.0, 1.0, 2.0)):
                p = truth.spherical_offsets_by(*(rng.normal(0, sigma, 2) * u.arcsec))
                d = det(epoch, p.ra.deg, p.dec.deg, h, x=10 * k)
                detections.append(
                    EpochDetection(**{**d.__dict__, "sigma_ra_arcsec": sigma,
                                      "sigma_dec_arcsec": sigma})
                )  # fmt: skip
        tracks = associate(detections).tracks
        false_fields += bool(tracks)
        confident_fields += any(t.high_confidence for t in tracks)
    assert false_fields >= 8  # about 3% of fields, as in A15
    assert confident_fields <= max(1, false_fields // 8)


@pytest.mark.parametrize("centre", [(38.2, 12.2), (359.9999, 5.0), (10.0, 89.9999)])
def test_a_tangent_plane_offset_maps_back_to_its_sky_position(centre):
    plane = TangentPlane(*centre)
    for offset in ([0.0, 0.0], [600.0, -300.0]):
        ra, dec = plane.sky(np.array(offset))
        assert 0 <= ra < 360
        assert plane.xy(det(0, ra, dec, 0)) == pytest.approx(offset, abs=1e-4)
