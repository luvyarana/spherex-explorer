"""The deployed API wiring (services/api/production.py)."""

import asyncio
import hashlib
import os
from uuid import uuid4

import asyncpg
import pytest
from conftest import DSN, job_input
from fastapi.testclient import TestClient

from services.api.production import build_app, parse_ingest_tokens, parse_reviewers
from spherex_reduction import measurement_worker
from spherex_reduction.job_queue import WORKER_NAMES

UNREACHABLE = "postgresql://nobody@127.0.0.1:1/none"


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def test_configuration_errors_fail_at_startup(tmp_path):
    with pytest.raises(RuntimeError, match="SPHEREX_DATABASE_URL"):
        build_app({})
    with pytest.raises(ValueError):
        parse_ingest_tokens("not-hex")
    with pytest.raises(ValueError):
        parse_reviewers(f"{digest('t')}:")  # no identity
    with pytest.raises(RuntimeError, match="index.html"):
        build_app({"SPHEREX_DATABASE_URL": UNREACHABLE, "SPHEREX_WEB_DIST": str(tmp_path)})


def test_the_web_app_is_served_beside_the_api(tmp_path):
    (tmp_path / "index.html").write_text("<!doctype html><title>SPHEREx Explorer</title>")
    app = build_app({"SPHEREX_DATABASE_URL": UNREACHABLE, "SPHEREX_WEB_DIST": str(tmp_path)})
    with TestClient(app) as client:
        assert "SPHEREx Explorer" in client.get("/").text
        health = client.get("/v1/health")
        assert health.status_code == 503  # the database is unreachable
        assert health.json()["components"]["postgresql"] == "unavailable"


def test_writes_without_configured_tokens_are_refused():
    with TestClient(build_app({"SPHEREX_DATABASE_URL": UNREACHABLE})) as client:
        url = "https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_x.fits"
        headers = {"Authorization": "Bearer anything"}
        response = client.post(
            "/v1/observations/ingest", json={"archive_url": url}, headers=headers
        )
        assert response.status_code == 401
        inputs = [{"observation_id": str(uuid4()), "order": order} for order in (1, 2)]
        for route, body in (
            ("comparisons", {"algorithm_profile": "validated-v1"}),
            ("measurements", {"source_id": str(uuid4()), "aperture_radius_pix": 2.5}),
        ):
            response = client.post(f"/v1/{route}", json={"inputs": inputs, **body}, headers=headers)
            assert response.status_code == 401


def test_production_wiring_against_postgres():
    dsn = os.environ.get("SPHEREX_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("set SPHEREX_TEST_DATABASE_URL to a disposable PostgreSQL v2.2 database")
    ingest_token, review_token = uuid4().hex, uuid4().hex
    app = build_app(
        {
            "SPHEREX_DATABASE_URL": dsn,
            "SPHEREX_INGEST_TOKENS": digest(ingest_token),
            "SPHEREX_REVIEWERS": f"{digest(review_token)}:luvya",
        }
    )
    url = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_{uuid4().hex}.fits"

    async def make_track():
        db = await asyncpg.connect(dsn)
        try:
            return await db.fetchval(
                "INSERT INTO candidate_track (candidate_status) VALUES ('proposed') "
                "RETURNING public_id"
            )
        finally:
            await db.close()

    track = asyncio.run(make_track())  # reviewed tracks stay: reviews are append-only
    job = None
    with TestClient(app) as client:
        # anonymous reads
        assert client.get("/v1/observations").status_code == 200
        assert client.get("/v1/candidates").status_code == 200
        # ingest needs the configured token
        body = {"archive_url": url}
        assert client.post("/v1/observations/ingest", json=body).status_code == 401
        wrong = {"Authorization": f"Bearer {review_token}"}
        assert client.post("/v1/observations/ingest", json=body, headers=wrong).status_code == 401
        ok = client.post(
            "/v1/observations/ingest",
            json=body,
            headers={"Authorization": f"Bearer {ingest_token}"},
        )
        assert ok.status_code == 202
        job = ok.json()["job_id"]
        assert client.get(f"/v1/jobs/{job}").json()["state"] == "queued"
        # a reviewer may review any track
        review = {"decision": "inconclusive", "rationale": "Needs a third epoch"}
        target = f"/v1/candidates/{track}/reviews"
        assert client.post(target, json=review).status_code == 401
        done = client.post(target, json=review, headers={"Authorization": f"Bearer {review_token}"})
        assert done.status_code == 201 and done.json()["reviewer"] == "luvya"
        # ready only while every kind of worker is connected
        assert client.get("/v1/health").json()["components"]["worker"] == "unavailable"

        async def health_as_workers_connect():
            workers, codes = [], []
            try:
                for name in WORKER_NAMES.values():
                    workers.append(
                        await asyncpg.connect(dsn, server_settings={"application_name": name})
                    )
                    codes.append((await asyncio.to_thread(client.get, "/v1/health")).status_code)
            finally:
                for worker in workers:
                    await worker.close()
            return codes

        assert asyncio.run(health_as_workers_connect()) == [503, 503, 200]

    async def cleanup():
        db = await asyncpg.connect(dsn)
        try:
            await db.execute("DELETE FROM comparison_job WHERE public_id = $1::uuid", job)
        finally:
            await db.close()

    if job:
        asyncio.run(cleanup())


def test_a_submitted_measurement_reaches_the_spectrum_route(queue, science_frame, tmp_path):
    token = uuid4().hex
    app = build_app(
        {
            "SPHEREX_DATABASE_URL": os.environ.get(DSN, UNREACHABLE),
            "SPHEREX_INGEST_TOKENS": digest(token),
        }
    )
    headers = {"Authorization": f"Bearer {token}"}

    async def scenario(q):
        [stored] = await q.store([job_input(science_frame().path)])
        observation = await q.db.fetchval(
            "SELECT public_id FROM observation WHERE observation_id = $1", stored
        )
        one = {"observation_id": str(observation), "order": 1}
        other = {"observation_id": str(uuid4()), "order": 2}

        def submit(client, route, **body):
            return client.post(f"/v1/{route}", json=body, headers=headers)

        with TestClient(app) as client:
            refused = await asyncio.to_thread(
                submit, client, "comparisons", inputs=[one, other], algorithm_profile="validated-v1"
            )
            assert refused.status_code == 409
            assert refused.json()["detail"]["code"] == "INPUT_NOT_AVAILABLE"

            position = {"ra_deg": 120.0, "dec_deg": 30.0}
            accepted = await asyncio.to_thread(
                submit,
                client,
                "measurements",
                inputs=[one],
                position=position,
                aperture_radius_pix=2.5,
            )
            assert accepted.status_code == 202
            job = accepted.json()
            q.jobs.append(
                await q.db.fetchval(
                    "SELECT job_id FROM comparison_job WHERE public_id = $1::uuid", job["job_id"]
                )
            )
            assert await measurement_worker.run_once(q.db, tmp_path / "out")
            done = (await asyncio.to_thread(client.get, job["status_url"])).json()
            assert done["state"] == "succeeded"
            [source] = done["output_source_ids"]
            spectrum = await asyncio.to_thread(client.get, f"/v1/sources/{source}/spectrum")
            [sample] = spectrum.json()["samples"]
            assert sample["status"] == "measured"
            assert sample["flux_uncertainty_ujy"] > 0

    queue(scenario)
