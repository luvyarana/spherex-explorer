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
    import pytest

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
    assert measured.observation_time == Time("2025-08-03T06:28:00")
    assert measured.status is LightCurveStatus.MEASURED
    assert limit.status is LightCurveStatus.UPPER_LIMIT
    assert limit.flux_ujy == measured.flux_ujy
    assert limit.flux_method == "aperture"
    assert limit.limit_sigma == 3
    assert limit.upper_limit_ujy == pytest.approx(
        max(0, measured.flux_ujy) + 3 * measured.flux_uncertainty_ujy
    )
    assert gap.status is LightCurveStatus.MASKED
    assert uncovered.status is LightCurveStatus.NO_COVERAGE
    assert gap.flux_ujy is uncovered.flux_ujy is None

    with pytest.raises(ApertureError) as error:
        measure_light_curve_point(clean.path, center, **(options | {"radius": 5}))
    assert error.value.reason is ApertureReason.INVALID_INPUT
