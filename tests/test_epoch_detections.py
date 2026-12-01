"""Tests for epoch detection records (task A12).

At a TAN tangent point the sky covariance has a closed form: the pixel
covariance rotated by the WCS and scaled by the pixel size. RA-wrap and pole
cases compare the same pixel geometry placed elsewhere on the sky.
"""

import numpy as np
import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.time import Time
from astropy.wcs import WCS

from spherex_reduction.epoch_detections import (
    ASTROMETRIC_FLOOR_ARCSEC,
    EpochDetection,
    JobDetection,
    ResidualEvidence,
    epoch_detection,
    link_residual,
    sky_separation_arcsec,
    track_membership,
)

SCALE = 6.15 / 3600.0
N = 101  # odd, so the tangent point is the centre pixel (50, 50)
T0 = Time("2025-08-03T06:28:00.796", scale="utc")


def tan_wcs(ra, dec, rotation_deg=0.0):
    w = WCS(naxis=2)
    w.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    w.wcs.crval = [ra, dec]
    w.wcs.crpix = [(N + 1) / 2, (N + 1) / 2]
    w.wcs.cdelt = [-SCALE, SCALE]
    c, s = np.cos(np.radians(rotation_deg)), np.sin(np.radians(rotation_deg))
    w.wcs.pc = [[c, -s], [s, c]]
    w.wcs.radesys = "ICRS"
    return w


def detect(wcs, x=50.0, y=50.0, cov=(0.04, 0.0, 0.04), name="level2_a12_obs", time=T0, floor=0.0):
    return epoch_detection(
        wcs,
        archive_id=name,
        plane_selector="IMAGE",
        x_pixel=x,
        y_pixel=y,
        pixel_covariance=cov,
        observation_time=time,
        flux_ujy=120.0,
        flux_uncertainty_ujy=8.0,
        floor_arcsec=floor,
    )


# --- sky covariance ------------------------------------------------------------------


def test_round_error_maps_to_a_round_sky_error():
    d = detect(tan_wcs(150.0, 30.0, rotation_deg=25.0), cov=(0.04, 0.0, 0.04))
    expected = 0.2 * SCALE * 3600  # 0.2 px times 6.15 arcsec
    assert d.sigma_ra_arcsec == pytest.approx(expected, rel=1e-5)
    assert d.sigma_dec_arcsec == pytest.approx(expected, rel=1e-5)
    assert d.ra_dec_corr == pytest.approx(0.0, abs=1e-5)


def test_astrometric_floor_adds_in_quadrature_on_each_axis():
    wcs = tan_wcs(150.0, 30.0, rotation_deg=25.0)
    plain = detect(wcs, cov=(0.09, 0.02, 0.04))
    floored = detect(wcs, cov=(0.09, 0.02, 0.04), floor=0.17)
    assert floored.sky_covariance_arcsec2 == pytest.approx(
        plain.sky_covariance_arcsec2 + 0.17**2 * np.eye(2), rel=1e-9
    )
    assert floored.pixel_covariance == plain.pixel_covariance
    assert detect(wcs).sigma_ra_arcsec < detect(wcs, floor=ASTROMETRIC_FLOOR_ARCSEC).sigma_ra_arcsec
    with pytest.raises(ValueError):
        detect(wcs, floor=-0.1)


@pytest.mark.parametrize("rotation", [0.0, 30.0, 90.0, 137.0])
def test_elongated_error_rotates_with_the_image(rotation):
    d = detect(tan_wcs(150.0, 30.0, rotation_deg=rotation), cov=(0.09, 0.0, 0.01))
    cov = d.sky_covariance_arcsec2
    scale2 = (SCALE * 3600) ** 2
    assert sorted(np.linalg.eigvalsh(cov)) == pytest.approx(
        [0.01 * scale2, 0.09 * scale2], rel=1e-5
    )
    # the long axis (pixel x) lies along the image's x axis on the sky; take
    # that direction independently from astropy's position angle
    wcs = tan_wcs(150.0, 30.0, rotation_deg=rotation)
    start = SkyCoord(*wcs.all_pix2world([50.0], [50.0], 0), unit="deg")
    step = SkyCoord(*wcs.all_pix2world([51.0], [50.0], 0), unit="deg")
    expected = (90.0 - start.position_angle(step).deg[0]) % 180  # from east towards north
    vals, vecs = np.linalg.eigh(cov)
    major = vecs[:, np.argmax(vals)]
    angle = np.degrees(np.arctan2(major[1], major[0])) % 180
    assert min(abs(angle - expected), 180 - abs(angle - expected)) < 1e-3


def test_covariance_is_the_same_across_ra_zero():
    near_zero = detect(tan_wcs(0.0, 10.0, rotation_deg=40.0), x=53.0, cov=(0.05, 0.01, 0.02))
    elsewhere = detect(tan_wcs(180.0, 10.0, rotation_deg=40.0), x=53.0, cov=(0.05, 0.01, 0.02))
    assert near_zero.ra_deg > 359.0  # x > centre is west of RA 0, i.e. just below 360
    for attr in ("sigma_ra_arcsec", "sigma_dec_arcsec", "ra_dec_corr", "dec_deg"):
        assert getattr(near_zero, attr) == pytest.approx(
            getattr(elsewhere, attr), rel=1e-9, abs=1e-12
        )


@pytest.mark.parametrize("dec", [89.0, 89.99, 89.9999, 90.0, -90.0])
def test_covariance_stays_well_defined_at_the_poles(dec):
    d = detect(tan_wcs(123.0, dec), cov=(0.09, 0.02, 0.04))
    cov = d.sky_covariance_arcsec2
    scale2 = (SCALE * 3600) ** 2
    pixel_eig = np.linalg.eigvalsh(np.array([[0.09, 0.02], [0.02, 0.04]]))
    assert np.all(np.isfinite(cov))
    assert -1.0 <= d.ra_dec_corr <= 1.0
    assert sorted(np.linalg.eigvalsh(cov)) == pytest.approx(sorted(pixel_eig * scale2), rel=1e-5)


def test_separation_across_ra_zero_is_small():
    wcs = tan_wcs(0.0, 0.0)
    a = detect(wcs, x=49.8, name="level2_a12_a")
    b = detect(wcs, x=50.2, name="level2_a12_b")
    assert a.ra_deg < 1.0 and b.ra_deg > 359.0
    assert sky_separation_arcsec(a, b) == pytest.approx(0.4 * 6.15, rel=1e-4)


# --- identity and rows ---------------------------------------------------------------


def test_identity_ignores_where_the_sky_is():
    a = detect(tan_wcs(0.0, 0.0), x=52.25, y=47.5)
    b = detect(tan_wcs(200.0, -89.9), x=52.25, y=47.5)
    assert a.ra_deg != b.ra_deg
    assert a.key == b.key  # same product, plane and centroid
    assert detect(tan_wcs(0.0, 0.0), x=52.26, y=47.5).key != a.key
    assert detect(tan_wcs(0.0, 0.0), x=52.25, y=47.5, name="level2_a12_other").key != a.key


def test_detection_row_matches_the_schema_columns():
    d = detect(tan_wcs(359.999, 45.0, rotation_deg=10.0), x=60.0, cov=(0.09, 0.0, 0.01))
    row = d.detection_row()
    assert set(row) == {
        "plane_selector", "x_pixel", "y_pixel", "flux", "flux_uncertainty",
        "positional_uncertainty", "ra_deg", "dec_deg", "sigma_ra_arcsec",
        "sigma_dec_arcsec", "ra_dec_corr",
    }  # fmt: skip
    assert 0.0 <= row["ra_deg"] < 360.0 and -90 <= row["dec_deg"] <= 90
    assert row["positional_uncertainty"] == pytest.approx(0.3)  # sqrt of the largest eigenvalue
    assert row["flux_uncertainty"] > 0 and -1 <= row["ra_dec_corr"] <= 1


@pytest.mark.parametrize(
    "cov, flux_unc, message",
    [
        ((0.04, 0.1, 0.04), 8.0, "positive semi-definite"),
        ((-0.01, 0.0, 0.04), 8.0, "positive semi-definite"),
        ((np.nan, 0.0, 0.04), 8.0, "finite"),
        ((0.04, 0.0, 0.04), 0.0, "flux uncertainty"),
    ],
)
def test_bad_inputs_are_refused(cov, flux_unc, message):
    with pytest.raises(ValueError, match=message):
        epoch_detection(
            tan_wcs(10.0, 10.0),
            archive_id="level2_a12_bad",
            plane_selector="IMAGE",
            x_pixel=50.0,
            y_pixel=50.0,
            pixel_covariance=cov,
            observation_time=T0,
            flux_ujy=1.0,
            flux_uncertainty_ujy=flux_unc,
        )


# --- residual evidence ---------------------------------------------------------------


def test_residual_links_only_to_detections_of_its_job():
    wcs = tan_wcs(10.0, 10.0)
    residual = ResidualEvidence(
        artifact_id=7, job_id=3, artifact_type="difference_fits", x_pixel=50, y_pixel=50, peak_z=6.2
    )
    same = JobDetection(3, detect(wcs))
    other = JobDetection(4, detect(wcs, x=51.0))
    assert link_residual(residual, [same]) == [(same.detection.key, 3)]
    with pytest.raises(ValueError, match="job 4"):
        link_residual(residual, [same, other])


def test_residual_must_sit_on_a_difference_or_significance_artifact():
    with pytest.raises(ValueError, match="difference_fits"):
        ResidualEvidence(
            artifact_id=7, job_id=3, artifact_type="variance_fits", x_pixel=0, y_pixel=0, peak_z=5
        )


# --- track membership ---------------------------------------------------------------


def test_track_members_are_ordered_epoch_detections_one_per_observation():
    wcs = tan_wcs(10.0, 10.0)
    late = detect(wcs, name="level2_a12_late", time=T0 + 2 * u.day)
    early = detect(wcs, name="level2_a12_early", time=T0)
    track = track_membership("t1", [late, early])
    assert [m.archive_id for m in track.members] == ["level2_a12_early", "level2_a12_late"]


def test_two_detections_of_one_observation_are_refused():
    wcs = tan_wcs(10.0, 10.0)
    with pytest.raises(ValueError, match="two detections of observation"):
        track_membership("t1", [detect(wcs), detect(wcs, x=55.0)])


def test_residuals_cannot_be_track_members():
    wcs = tan_wcs(10.0, 10.0)
    residual = ResidualEvidence(
        artifact_id=7, job_id=3, artifact_type="difference_fits", x_pixel=50, y_pixel=50, peak_z=6.2
    )
    with pytest.raises(TypeError, match="epoch detections"):
        track_membership("t1", [detect(wcs), residual])


def test_a_track_needs_two_detections():
    with pytest.raises(ValueError, match="at least two"):
        track_membership("t1", [detect(tan_wcs(10.0, 10.0))])


def test_records_are_immutable():
    d = detect(tan_wcs(10.0, 10.0))
    with pytest.raises(AttributeError):
        d.ra_deg = 0.0  # type: ignore[misc]
    assert isinstance(d, EpochDetection)
