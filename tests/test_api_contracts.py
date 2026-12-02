"""Validate API inputs without requiring a running HTTP service."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from services.api.contracts import (
    CandidateQuery,
    CandidateReviewRequest,
    ComparisonRequest,
    Cutout,
    IngestRequest,
    MeasurementRequest,
    ObservationQuery,
    SkyPosition,
)


def test_comparison_preserves_reference_order_and_refuses_duplicate_ids():
    first, second = uuid4(), uuid4()
    inputs = [{"observation_id": first, "order": 1}, {"observation_id": second, "order": 2}]
    request = ComparisonRequest(inputs=inputs, algorithm_profile="validated-v1")
    assert request.inputs[0].observation_id == first
    for bad in ([inputs[1], inputs[0]], [inputs[0], {**inputs[1], "observation_id": first}]):
        with pytest.raises(ValidationError):
            ComparisonRequest(inputs=bad, algorithm_profile="validated-v1")


def test_measurement_requires_exactly_one_target():
    fields = {"inputs": [{"observation_id": uuid4(), "order": 1}], "aperture_radius_pix": 3}
    assert MeasurementRequest(**fields, position={"ra_deg": 0, "dec_deg": -90}).position.ra_deg == 0
    with pytest.raises(ValidationError):
        MeasurementRequest(**fields)
    with pytest.raises(ValidationError):
        MeasurementRequest(**fields, source_id=uuid4(), track_id=uuid4())


@pytest.mark.parametrize("ra,dec", [(360, 0), (-1, 0), (0, 91), (float("nan"), 0)])
def test_invalid_coordinates_are_refused(ra, dec):
    with pytest.raises(ValidationError):
        SkyPosition(ra_deg=ra, dec_deg=dec)


@pytest.mark.parametrize(
    "query",
    [
        {"ra_deg": 10, "dec_deg": 5},  # a cone needs all three values
        {"radius_deg": 1},
        {"start": "2025-05-02T00:00:00Z", "end": "2025-05-01T00:00:00Z"},  # start after end
        {"start": "2025-05-01T00:00:00"},  # no time zone
    ],
)
def test_search_queries_refuse_partial_cones_and_bad_time_ranges(query):
    with pytest.raises(ValidationError):
        ObservationQuery(**query)


def test_candidate_flags_are_the_known_names_only():
    assert CandidateQuery(flag="provisional").flag == "provisional"
    with pytest.raises(ValidationError):
        CandidateQuery(flag="provisonal")


@pytest.mark.parametrize("width", [0, 61, float("inf")])
def test_cutout_width_is_bounded(width):
    with pytest.raises(ValidationError):
        Cutout(ra_deg=1, dec_deg=1, width_arcmin=width)


def test_a_blank_rationale_is_refused_after_stripping():
    with pytest.raises(ValidationError):
        CandidateReviewRequest(decision="confirm", rationale="   ")


@pytest.mark.parametrize(
    "url",
    [
        "http://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_x.fits",
        "https://irsa.ipac.caltech.edu.evil.example/ibe/data/spherex/dr1/level2/level2_x.fits",
        "https://user@irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_x.fits",
        "https://irsa.ipac.caltech.edu:8443/ibe/data/spherex/dr1/level2/level2_x.fits",
        "https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/../../x/level2_x.fits",
        "https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_x.fits?a=1",
    ],
)
def test_ingest_urls_outside_the_irsa_level2_archive_are_refused(url):
    with pytest.raises(ValidationError):
        IngestRequest(archive_url=url)
