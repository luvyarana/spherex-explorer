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
