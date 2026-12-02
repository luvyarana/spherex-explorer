"""Submission routes acknowledge committed jobs and preserve access failures."""

from uuid import uuid4

import pytest

pytest.importorskip("fastapi")
from fastapi import HTTPException
from fastapi.testclient import TestClient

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
    assert calls[0][2] == "Bearer fixture"


@pytest.mark.parametrize("status", [401, 403, 409, 429])
def test_service_refusal_is_never_acknowledged_as_a_job(status):
    class Backend:
        async def submit(self, kind, payload, authorization):
            raise HTTPException(status, detail={"code": "FIXTURE_REFUSAL"})

    with TestClient(create_app(submissions=Backend())) as client:
        assert client.post("/v1/measurements", json=measurement()).status_code == status
