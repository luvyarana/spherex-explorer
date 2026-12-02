import os
from pathlib import Path

import pytest
from astropy.coordinates import SkyCoord
from astropy.time import Time

from spherex_reduction.light_curves import LightCurvePoint, LightCurveStatus, assemble_light_curve


def test_light_curve_keeps_bands_separate_and_preserves_gaps_and_limits():
    early = Time("2025-08-01")
    later = Time("2025-08-03")
    measured = LightCurvePoint("A", "primary", early, "blue", LightCurveStatus.MEASURED, -2)
    gap = LightCurvePoint("B", "primary", later, "blue", LightCurveStatus.MASKED)
    limit = LightCurvePoint(
        "C",
        "primary",
        later,
        "red",
        LightCurveStatus.UPPER_LIMIT,
        flux_ujy=-1,
        flux_uncertainty_ujy=3,
        upper_limit_ujy=9,
        limit_sigma=3,
        flux_method="aperture",
    )
    unknown = LightCurvePoint("D", "primary", later, None, LightCurveStatus.NO_COVERAGE)

    curve = assemble_light_curve([gap, unknown, limit, measured])

    assert curve.passbands == {"blue": (measured, gap), "red": (limit,)}
    assert curve.unassigned == (unknown,)


def test_fits_light_curve_preserves_measured_flux_and_gap_statuses(science_frame):

    from spherex_reduction.fits_reader import read_observation
    from spherex_reduction.light_curves import measure_light_curve_point
    from spherex_reduction.photometry import ApertureError, ApertureReason
    from spherex_reduction.wcs import celestial_wcs, pixel_to_sky

    clean = science_frame("level2_clean")
    masked = science_frame("level2_masked", bad_pixels=((16, 16),))
    wcs = celestial_wcs(read_observation(clean.path).science_header)
    center = pixel_to_sky(wcs, 16, 16)
    off_image = pixel_to_sky(wcs, -10, 16)
    options = {"passband_key": "validated-D2", "radius": 2, "annulus": (4, 6)}

    measured = measure_light_curve_point(clean.path, center, **options)
    limit = measure_light_curve_point(clean.path, center, limit_sigma=3, **options)
    gap = measure_light_curve_point(masked.path, center, **options)
    uncovered = measure_light_curve_point(clean.path, off_image, **options)

    assert measured.archive_id == "level2_clean"
    stored = measure_light_curve_point(clean.path, center, archive_id="level2_stored", **options)
    assert stored.archive_id == "level2_stored" and stored.flux_ujy == measured.flux_ujy
    gap_stored = measure_light_curve_point(masked.path, center, archive_id="level2_m", **options)
    assert gap_stored.archive_id == "level2_m"  # gaps keep the stored ID too
    assert measured.observation_time == Time("2025-08-03T06:28:00")
    assert measured.status is LightCurveStatus.MEASURED
    assert limit.status is LightCurveStatus.UPPER_LIMIT
    assert limit.flux_ujy == measured.flux_ujy
    assert limit.flux_method == "aperture"
    assert limit.limit_sigma == 3
    assert limit.limit_confidence == pytest.approx(0.9986501)
    assert measured.limit_confidence is None
    assert limit.upper_limit_ujy == pytest.approx(
        max(0, measured.flux_ujy) + 3 * measured.flux_uncertainty_ujy
    )
    assert gap.status is LightCurveStatus.MASKED
    assert uncovered.status is LightCurveStatus.NO_COVERAGE
    assert gap.flux_ujy is uncovered.flux_ujy is None

    with pytest.raises(ApertureError) as error:
        measure_light_curve_point(clean.path, center, **(options | {"radius": 5}))
    assert error.value.reason is ApertureReason.INVALID_INPUT


def test_ophelia_epochs_keep_masked_gap_without_assuming_band_compatibility():
    from spherex_reduction.light_curves import measure_light_curve_point

    directory = os.environ.get("SPHEREX_OPHELIA_DR1_DIR")
    if not directory:
        pytest.skip("set SPHEREX_OPHELIA_DR1_DIR to the full-frame Ophelia pair")
    points = [
        measure_light_curve_point(
            Path(directory) / filename,
            SkyCoord(ra, dec, unit="deg"),
            passband_key=None,
            radius=2.5,
            annulus=(5, 9),
        )
        for filename, ra, dec in (
            ("level2_2025W31_1A_0538_4D2_spx_l2b-v27-2026-222.fits", 37.702383, 12.115169),
            ("level2_2025W31_2A_0552_1D2_spx_l2b-v27-2026-225.fits", 38.222978, 12.247950),
        )
    ]
    curve = assemble_light_curve(reversed(points))

    assert curve.passbands == {}
    masked, measured = curve.unassigned
    assert masked.status is LightCurveStatus.MASKED
    assert masked.flux_ujy is None
    assert measured.status is LightCurveStatus.MEASURED
    assert measured.flux_ujy == pytest.approx(6138.88, abs=0.05)
    assert measured.wavelength_um == pytest.approx(1.28217232, abs=1e-7)


def test_missing_variance_keeps_measured_flux_when_limit_is_requested(science_frame):
    from spherex_reduction.fits_reader import read_observation
    from spherex_reduction.light_curves import measure_light_curve_point
    from spherex_reduction.wcs import celestial_wcs, pixel_to_sky

    frame = science_frame(omit=("VARIANCE",))
    header = read_observation(frame.path).science_header
    position = pixel_to_sky(celestial_wcs(header), 16, 16)
    options = {"passband_key": None, "radius": 2, "annulus": (4, 6)}
    measured = measure_light_curve_point(frame.path, position, **options)
    point = measure_light_curve_point(frame.path, position, limit_sigma=3, **options)

    assert point == measured
    assert point.status is LightCurveStatus.MEASURED
    assert point.flux_ujy is not None
    assert point.flux_uncertainty_ujy is point.upper_limit_ujy is point.limit_sigma is None
    assert point.limit_confidence is None


def test_ophelia_corrected_flux_and_limit_share_provenance():
    from spherex_reduction.light_curves import measure_light_curve_point

    directory = os.environ.get("SPHEREX_OPHELIA_DR1_DIR")
    if not directory:
        pytest.skip("set SPHEREX_OPHELIA_DR1_DIR to the full-frame Ophelia pair")
    path = Path(directory) / "level2_2025W31_2A_0552_1D2_spx_l2b-v27-2026-225.fits"
    result = measure_light_curve_point(
        path,
        SkyCoord(38.222978, 12.247950, unit="deg"),
        passband_key=None,
        radius=2.5,
        annulus=(5, 9),
        correct_epsf=True,
        limit_sigma=3,
        data_release="dr1",
    )
    assert result.comparison_measurement.value_status == "measured"
    assert result.status is LightCurveStatus.UPPER_LIMIT
    assert result.flux_method == "epsf_corrected_aperture"
    assert result.flux_ujy == pytest.approx(6224.49, abs=0.1)
    assert result.flux_uncertainty_ujy == pytest.approx(129.58, abs=0.05)
    assert result.limit_sigma == 3
    assert result.limit_confidence == pytest.approx(0.9986501)
    expected_limit = result.flux_ujy + 3 * result.flux_uncertainty_ujy
    assert result.upper_limit_ujy == pytest.approx(expected_limit)
    assert result.wavelength_provenance == "IMAGE alternate WCS W / WCS-WAVE"


def test_automatic_groups_require_all_pairs_to_be_compatible():
    from dataclasses import replace

    from spherex_reduction.spectral_comparison import SpectralMeasurement

    sample = SpectralMeasurement(
        "A",
        2,
        "dr1/l2b-v27/1",
        "aperture",
        2.5,
        False,
        "uJy",
        "measured",
        "local_response",
        1.0,
        0.04,
        12,
        1,
    )
    first = LightCurvePoint(
        "A",
        "primary",
        Time("2025-08-01"),
        None,
        LightCurveStatus.MEASURED,
        comparison_measurement=sample,
    )

    def point(name, date, **changes):
        return replace(
            first,
            archive_id=name,
            observation_time=Time(date),
            comparison_measurement=replace(sample, archive_id=name, **changes),
        )

    second = point("B", "2025-08-02", wavelength_um=1.006)
    third = point("C", "2025-08-03", wavelength_um=1.012)
    other_release = point("D", "2025-08-04", calibration="qr3/l2b-v27/1")
    limit = replace(second, status=LightCurveStatus.UPPER_LIMIT)
    curve = assemble_light_curve([other_release, third, second, first, limit])
    assert tuple(curve.passbands.values()) == ((first, second, limit), (third,), (other_release,))
    assert curve.unassigned == ()
    assert list(curve.passbands) == ["auto:001", "auto:002", "auto:003"]

    # with ten or more groups the labels still sort in creation (time) order
    many = [point(f"R{k}", f"2025-08-{k + 1:02d}", calibration=f"rel{k}/l2b/1") for k in range(11)]
    labels = list(assemble_light_curve(many).passbands)
    assert labels == [f"auto:{k:03d}" for k in range(1, 12)]
    firsts = [members[0].archive_id for members in assemble_light_curve(many).passbands.values()]
    assert firsts == [f"R{k}" for k in range(11)]
