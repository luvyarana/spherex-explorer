"""The published OpenAPI document against Implementation Plan v1.3, Appendix A (Task 35).

A client is generated from this document, so a route, status code or field that
disappears from it is a breaking change.
"""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from services.api.main import create_app

# Each Appendix A route: its success code and every refusal a client must handle.
ROUTES = {
    ("get", "/v1/observations"): (200, {422, 503}),
    ("post", "/v1/observations/ingest"): (202, {401, 403, 422, 503}),
    ("post", "/v1/comparisons"): (202, {401, 403, 409, 422, 429, 503}),
    ("get", "/v1/jobs/{job_id}"): (200, {401, 403, 404, 422, 503}),
    ("get", "/v1/candidates"): (200, {422, 503}),
    ("get", "/v1/tracks/{track_id}"): (200, {404, 422, 503}),
    ("get", "/v1/sources/{source_id}/spectrum"): (200, {404, 422, 503}),
    ("get", "/v1/sources/{source_id}/lightcurve"): (200, {404, 422, 503}),
    ("post", "/v1/candidates/{track_id}/reviews"): (201, {401, 403, 404, 422, 503}),
    ("get", "/v1/provenance/{run_id}"): (200, {401, 403, 404, 409, 422, 503}),
    ("get", "/v1/health"): (200, {503}),
    ("get", "/v1/sources"): (200, {422, 503}),
    ("post", "/v1/measurements"): (202, {401, 403, 409, 422, 429, 503}),
}

# Fields Appendix A names, by response model.
FIELDS = {
    "AcceptedJob": {"job_id", "state", "status_url"},
    "JobStatus": {
        "state", "stage", "reason_code", "retryable", "output_source_ids", "output_track_ids",
    },
    "ObservationPage": {"observations", "next_offset"},
    "ObservationSummary": {"observation_id", "band", "product", "capabilities"},
    "CandidateSummary": {"track_id", "flags", "review_state"},
    "TrackDetail": {
        "track_id", "epochs", "rate_covariance", "flags", "spectrum", "light_curve", "residuals",
    },
    "TrackEpoch": {"position", "alternatives", "provenance_url"},
    "TrackResidual": {"peak_z", "position", "provenance_url"},
    "SpectrumSample": {
        "wavelength_um", "flux_ujy", "flux_uncertainty_ujy", "status", "provenance_url",
    },
    "LightCurveSample": {
        "passband_key", "flux_ujy", "upper_limit_ujy", "status", "provenance_url",
    },
    "CandidateReviewResult": {"decision", "rationale", "reviewer"},
    "RunProvenance": {"run_id", "inputs", "artifacts"},
    "ProvenanceInput": {"archive_id", "sha256"},
    "ProvenanceArtifact": {"artifact_id", "artifact_type", "sha256"},
}  # fmt: skip


@pytest.fixture(scope="module")
def document():
    return create_app().openapi()


def test_the_versioned_routes_are_exactly_appendix_a(document):
    published = {
        (method, path)
        for path, operations in document["paths"].items()
        if path.startswith("/v1/")
        for method in operations
    }
    assert published == set(ROUTES)


@pytest.mark.parametrize("route", ROUTES, ids=lambda route: " ".join(route))
def test_each_route_documents_its_success_and_its_refusals(document, route):
    method, path = route
    success, refusals = ROUTES[route]
    documented = {int(code) for code in document["paths"][path][method]["responses"]}
    assert documented == {success} | refusals


@pytest.mark.parametrize("model", FIELDS)
def test_responses_keep_the_fields_appendix_a_names(document, model):
    properties = document["components"]["schemas"][model]["properties"]
    assert FIELDS[model] <= set(properties)


def test_job_states_and_review_decisions_are_the_planned_ones(document):
    schemas = document["components"]["schemas"]
    assert set(schemas["JobStatus"]["properties"]["state"]["enum"]) == {
        "queued", "running", "retrying", "succeeded", "rejected", "failed",
    }  # fmt: skip
    decisions = schemas["CandidateReviewRequest"]["properties"]["decision"]["enum"]
    assert set(decisions) == {"confirm", "reject", "inconclusive"}


def test_a_route_without_its_service_answers_the_documented_503():
    one = {"observation_id": str(uuid4()), "order": 1}
    two = {"observation_id": str(uuid4()), "order": 2}
    url = "https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_x.fits"
    bodies = {
        "/v1/observations/ingest": {"archive_url": url},
        "/v1/comparisons": {"inputs": [one, two], "algorithm_profile": "validated-v1"},
        "/v1/measurements": {
            "inputs": [one],
            "source_id": str(uuid4()),
            "aperture_radius_pix": 2.5,
        },
        "/v1/candidates/{track_id}/reviews": {"decision": "confirm", "rationale": "Seen twice"},
    }
    with TestClient(create_app()) as client:
        for method, path in ROUTES:
            target = path
            for name in ("job_id", "track_id", "source_id", "run_id"):
                target = target.replace(f"{{{name}}}", str(uuid4()))
            response = client.request(method, target, json=bodies.get(path))
            assert response.status_code == 503, (method, path, response.text)
