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

    with pytest.raises(ValueError, match="distinct observations"):
        assess_light_curve(curve)


def test_ophelia_pair_has_too_few_usable_epochs_for_variability():
    import os
    from pathlib import Path

    from astropy.coordinates import SkyCoord

    from spherex_reduction.light_curves import measure_light_curve_point

    directory = os.environ.get("SPHEREX_OPHELIA_DR1_DIR")
    if not directory:
        pytest.skip("set SPHEREX_OPHELIA_DR1_DIR to the full-frame Ophelia pair")

    points = [
        measure_light_curve_point(
            Path(directory) / filename,
            SkyCoord(ra, dec, unit="deg"),
            passband_key="diagnostic-only",
            radius=2.5,
            annulus=(5, 9),
        )
        for filename, ra, dec in (
            ("level2_2025W31_1A_0538_4D2_spx_l2b-v27-2026-222.fits", 37.702383, 12.115169),
            ("level2_2025W31_2A_0552_1D2_spx_l2b-v27-2026-225.fits", 38.222978, 12.247950),
        )
    ]
    assert [point.status for point in points] == [
        LightCurveStatus.MASKED,
        LightCurveStatus.MEASURED,
    ]
    # The diagnostic key exercises the sample-size gate without asserting compatibility.
    assert assess_light_curve(assemble_light_curve(points), min_epochs=2) == {
        "diagnostic-only": None
    }
