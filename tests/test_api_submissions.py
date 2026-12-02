"""Submission routes acknowledge committed jobs and preserve access failures."""

from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from services.api.contracts import IngestRequest, MeasurementRequest
from services.api.ingest_store import PostgresIngestSubmission
from services.api.main import create_app


def measurement():
    return {
        "inputs": [{"observation_id": str(uuid4()), "order": 1}],
        "position": {"ra_deg": 120, "dec_deg": 30},
        "aperture_radius_pix": 3,
    }


def test_unconfigured_submission_is_unavailable_and_invalid_fields_are_refused():
    with TestClient(create_app()) as client:
        assert client.post("/v1/measurements", json=measurement()).status_code == 503
        bad = measurement()
        bad["track_id"] = str(uuid4())
        assert client.post("/v1/measurements", json=bad).status_code == 422


def test_committed_job_returns_202_and_status_url():
    job_id = uuid4()
    calls = []

    class Backend:
        async def submit(self, kind, payload, authorization):
            calls.append((kind, payload, authorization))
            return job_id

    with TestClient(create_app(submissions=Backend())) as client:
        response = client.post(
            "/v1/measurements", json=measurement(), headers={"Authorization": "Bearer fixture"}
        )
        assert response.status_code == 202
        assert response.json() == {
            "job_id": str(job_id),
            "state": "queued",
            "status_url": f"/v1/jobs/{job_id}",
        }
    assert calls[0][0] == "measurement"
    assert isinstance(calls[0][1], MeasurementRequest)
    assert calls[0][2] == "Bearer fixture"


@pytest.mark.parametrize("status", [401, 403, 409, 429])
def test_service_refusal_is_never_acknowledged_as_a_job(status):
    class Backend:
        async def submit(self, kind, payload, authorization):
            raise HTTPException(status, detail={"code": "FIXTURE_REFUSAL"})

    with TestClient(create_app(submissions=Backend())) as client:
        assert client.post("/v1/measurements", json=measurement()).status_code == status


def test_ingest_goes_to_the_queue_and_other_kinds_to_their_own_service():
    delegated, authorized = [], []

    class Other:
        async def submit(self, kind, payload, authorization):
            delegated.append(kind)
            return uuid4()

    async def authorize(request, authorization):
        authorized.append(request)
        raise HTTPException(401, detail={"code": "AUTHENTICATION_REQUIRED"})

    def no_database():
        raise AssertionError("refused requests must not reach the database")

    service = PostgresIngestSubmission(no_database, authorize, other_submissions=Other())
    with TestClient(create_app(submissions=service)) as client:
        assert client.post("/v1/measurements", json=measurement()).status_code == 202
        url = "https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_x.fits"
        assert client.post("/v1/observations/ingest", json={"archive_url": url}).status_code == 401
    assert delegated == ["measurement"]
    assert [type(r) for r in authorized] == [IngestRequest]


def test_without_another_service_comparisons_are_unavailable():
    async def authorize(request, authorization):
        raise AssertionError("not an ingest request")

    service = PostgresIngestSubmission(lambda: None, authorize)
    with TestClient(create_app(submissions=service)) as client:
        body = {
            "inputs": [
                {"observation_id": str(uuid4()), "order": 1},
                {"observation_id": str(uuid4()), "order": 2},
            ],
            "algorithm_profile": "validated-v1",
        }
        assert client.post("/v1/comparisons", json=body).status_code == 503


@pytest.mark.parametrize(
    "url",
    [
        "http://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_x.fits",
        "https://irsa.ipac.caltech.edu.evil.example/ibe/data/spherex/dr1/level2/level2_x.fits",
        "https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/../../x/level2_x.fits",
    ],
)
def test_a_bad_ingest_url_never_reaches_the_service(url):
    calls = []

    class Backend:
        async def submit(self, kind, payload, authorization):
            calls.append(kind)
            return uuid4()

    with TestClient(create_app(submissions=Backend())) as client:
        assert client.post("/v1/observations/ingest", json={"archive_url": url}).status_code == 422
    assert calls == []
