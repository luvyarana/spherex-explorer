from dataclasses import replace

import pytest
from astropy.time import Time

from spherex_reduction.light_curves import LightCurvePoint, LightCurveStatus, assemble_light_curve
from spherex_reduction.variability import assess_light_curve


def test_variability_uses_only_measured_epochs_in_each_passband():
    first = LightCurvePoint(
        "level2_a", "primary", Time("2025-08-01"), "blue", LightCurveStatus.MEASURED, -2, 1
    )
    points = [
        first,
        replace(first, archive_id="level2_b"),
        replace(first, archive_id="level2_c"),
        replace(first, archive_id="level2_d", status=LightCurveStatus.UPPER_LIMIT, flux_ujy=100),
        replace(first, archive_id="level2_e", status=LightCurveStatus.MASKED),
        replace(first, archive_id="level2_f", flux_uncertainty_ujy=None),
        replace(first, archive_id="level2_g", passband_key=None, flux_ujy=100),
        replace(first, archive_id="level2_h", passband_key="red"),
    ]

    results = assess_light_curve(assemble_light_curve(points))

    assert results["blue"].sample_count == 3
    assert results["blue"].mean_flux_ujy == pytest.approx(-2)
    assert results["blue"].p_value == pytest.approx(1)
    assert results["red"] is None


def test_variability_refuses_to_count_multiple_planes_as_independent_epochs():
    point = LightCurvePoint(
        "level2_a", "primary", Time("2025-08-01"), "blue", LightCurveStatus.MEASURED, 2, 1
    )
    curve = assemble_light_curve([point, replace(point, plane_selector="IMAGE[1]")])

    with pytest.raises(ValueError, match="Repeated observation"):
        assess_light_curve(curve)
