"""Validate API inputs without requiring a running HTTP service."""

import runpy
from pathlib import Path
from uuid import uuid4

import pytest

pydantic = pytest.importorskip("pydantic", reason="API contract tests require Pydantic")
ValidationError = pydantic.ValidationError

models = runpy.run_path(str(Path(__file__).resolve().parents[1] / "services/api/contracts.py"))


def test_comparison_preserves_reference_order_and_refuses_duplicate_ids():
    request = models["ComparisonRequest"]
    first, second = uuid4(), uuid4()
    inputs = [{"observation_id": first, "order": 1}, {"observation_id": second, "order": 2}]
    assert (
        request(inputs=inputs, algorithm_profile="validated-v1").inputs[0].observation_id == first
    )
    for bad in ([inputs[1], inputs[0]], [inputs[0], {**inputs[1], "observation_id": first}]):
        with pytest.raises(ValidationError):
            request(inputs=bad, algorithm_profile="validated-v1")


def test_measurement_requires_exactly_one_target():
    request = models["MeasurementRequest"]
    fields = {"inputs": [{"observation_id": uuid4(), "order": 1}], "aperture_radius_pix": 3}
    assert request(**fields, position={"ra_deg": 0, "dec_deg": -90}).position.ra_deg == 0
    with pytest.raises(ValidationError):
        request(**fields)
    with pytest.raises(ValidationError):
        request(**fields, source_id=uuid4(), track_id=uuid4())


@pytest.mark.parametrize("ra,dec", [(360, 0), (-1, 0), (0, 91), (float("nan"), 0)])
def test_invalid_coordinates_are_refused(ra, dec):
    with pytest.raises(ValidationError):
        models["SkyPosition"](ra_deg=ra, dec_deg=dec)
