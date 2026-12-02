"""PostgreSQL integration tests for Task 30 FastAPI production adapters."""

import asyncio
import hashlib
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

fastapi = pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

from services.api.candidate_store import PostgresCandidateRead  # noqa: E402
from services.api.ingest_store import PostgresIngestSubmission  # noqa: E402
from services.api.job_status import PostgresJobStatus  # noqa: E402
from services.api.main import create_app  # noqa: E402
from services.api.observation_search import PostgresObservationSearch  # noqa: E402
from services.api.provenance import PostgresProvenance  # noqa: E402
from services.api.review_store import PostgresCandidateReview  # noqa: E402
from services.api.source_science import PostgresSourceScience  # noqa: E402
from services.api.source_search import PostgresSourceSearch  # noqa: E402


def _require_db_url() -> str:
    dsn = os.environ.get("SPHEREX_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("set SPHEREX_TEST_DATABASE_URL to a disposable PostgreSQL v2.2 database")
    return dsn


class _PoolAdapter:
    """Asyncpg connection-pool shim compatible with TestClient's event loop."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    @asynccontextmanager
    async def acquire(self):
        import asyncpg

        conn = await asyncpg.connect(self._dsn)
        try:
            yield conn
        finally:
            await conn.close()

    async def fetch(self, query: str, *args: object):
        async with self.acquire() as conn:
            return await conn.fetch(query, *args)

    async def fetchrow(self, query: str, *args: object):
        async with self.acquire() as conn:
            return await conn.fetchrow(query, *args)

    async def fetchval(self, query: str, *args: object):
        async with self.acquire() as conn:
            return await conn.fetchval(query, *args)


def test_api_adapters_end_to_end_against_postgres():
    dsn = _require_db_url()
    import asyncpg

    tag = uuid4().hex
    archive_id = f"level2_{tag}"
    sha = hashlib.sha256(tag.encode()).hexdigest()
    url = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/{archive_id}.fits"
    token = f"tok-{tag}"

    async def seed():
        db = await asyncpg.connect(dsn)
        try:
            band_id = await db.fetchval("SELECT band_id FROM spectral_band WHERE band_name = 'D2'")
            if band_id is None:
                band_id = await db.fetchval(
                    "INSERT INTO spectral_band (band_name, wavelength_min_um, wavelength_max_um) "
                    "VALUES ('D2', 1.0, 2.0) RETURNING band_id"
                )
            obs_row = await db.fetchrow(
                """
                INSERT INTO observation (
                    archive_id, band_id, observation_time, ra_center_deg, dec_center_deg,
                    data_product, fits_uri, data_release, sha256
                )
                VALUES ($1, $2, $3, 210.8, 54.3, 'spectral_image', $4, 'dr1', $5)
                RETURNING observation_id, public_id
                """,
                archive_id,
                band_id,
                datetime(2025, 5, 10, 17, 5, tzinfo=UTC),
                f"/tmp/{archive_id}.fits",
                sha,
            )
            obs_id, obs_uuid = obs_row["observation_id"], obs_row["public_id"]
            await db.execute(
                """
                INSERT INTO spatial_footprint (
                    observation_id, vertex_ra_deg, vertex_dec_deg,
                    centre_x, centre_y, centre_z, cap_radius_deg, samples_per_edge
                )
                VALUES (
                    $1,
                    ARRAY[210.7, 210.9, 210.9, 210.7]::double precision[],
                    ARRAY[54.2, 54.2, 54.4, 54.4]::double precision[],
                    cos(radians(54.3)) * cos(radians(210.8)),
                    cos(radians(54.3)) * sin(radians(210.8)),
                    sin(radians(54.3)),
                    0.5, 1
                )
                """,
                obs_id,
            )
            job_row = await db.fetchrow(
                "INSERT INTO comparison_job (job_type, status, parameters) "
                "VALUES ('comparison', 'succeeded', '{}'::jsonb) RETURNING job_id, public_id"
            )
            comp_job_id, comp_job_uuid = job_row["job_id"], job_row["public_id"]
            await db.execute(
                "INSERT INTO comparison_input "
                "(job_id, observation_id, plane_selector, input_order) "
                "VALUES ($1, $2, 'primary', 1)",
                comp_job_id,
                obs_id,
            )
            det_id = await db.fetchval(
                """
                INSERT INTO detection (
                    job_id, observation_id, plane_selector, x_pixel, y_pixel,
                    flux, flux_uncertainty, positional_uncertainty, ra_deg, dec_deg
                )
                VALUES ($1, $2, 'primary', 100.0, 200.0, 12.5, 1.2, 0.05, 210.81, 54.31)
                RETURNING detection_id
                """,
                comp_job_id,
                obs_id,
            )
            track_row = await db.fetchrow(
                """
                INSERT INTO candidate_track (
                    candidate_status, classification, estimated_motion_ra, estimated_motion_dec,
                    motion_sigma_ra, motion_sigma_dec, quality_flags
                )
                VALUES ('proposed', 'moving_object_candidate', 1.5, -0.4, 0.1, 0.2, 8)
                RETURNING track_id, public_id
                """
            )
            track_id, track_uuid = track_row["track_id"], track_row["public_id"]
            await db.execute(
                "INSERT INTO track_detection (track_id, detection_id, observation_id) "
                "VALUES ($1, $2, $3)",
                track_id,
                det_id,
                obs_id,
            )
            src_row = await db.fetchrow(
                "INSERT INTO source (ra_deg, dec_deg) VALUES (210.82, 54.32) "
                "RETURNING source_id, public_id"
            )
            src_id, src_uuid = src_row["source_id"], src_row["public_id"]
            await db.execute(
                """
                INSERT INTO source_measurement (
                    job_id, observation_id, plane_selector, source_id, method,
                    ra_deg, dec_deg, aperture_radius_pix, flux, flux_unit,
                    uncertainty_status, flux_uncertainty, is_upper_limit, limit_sigma,
                    wavelength_source, effective_wavelength_um, value_status
                )
                VALUES (
                    $1, $2, 'primary', $3, 'forced_fixed',
                    210.82, 54.32, 2.0, -3.5, 'uJy',
                    'measured', 1.5, true, 3.0,
                    'local_response', 1.51, 'measured'
                )
                """,
                comp_job_id,
                obs_id,
                src_id,
            )
            return (
                obs_id,
                obs_uuid,
                comp_job_id,
                comp_job_uuid,
                track_id,
                track_uuid,
                src_id,
                src_uuid,
            )
        finally:
            await db.close()

    async def cleanup(src_id, extra_job_uuids):
        db = await asyncpg.connect(dsn)
        try:
            if extra_job_uuids:
                await db.execute(
                    "DELETE FROM comparison_job WHERE public_id = ANY($1::uuid[])",
                    extra_job_uuids,
                )
            await db.execute("DELETE FROM source_measurement WHERE source_id = $1", src_id)
            await db.execute("DELETE FROM source WHERE source_id = $1", src_id)
        finally:
            await db.close()

    obs_id, obs_uuid, comp_job_id, comp_job_uuid, track_id, track_uuid, src_id, src_uuid = (
        asyncio.run(seed())
    )
    extra_jobs: list[UUID] = []
    pool = _PoolAdapter(dsn)

    async def allow_ingest(_req, auth):
        if auth != f"Bearer {token}":
            raise fastapi.HTTPException(401, detail={"code": "AUTHENTICATION_REQUIRED"})

        async def _grant(_db, _job_id):
            return None

        return _grant

    async def allow_job(_job_id, _auth):
        return None

    async def obs_scope(_auth):
        return {obs_uuid: ["direct_detection"]}

    async def src_scope(_obs_id, _auth):
        return [src_uuid]

    async def allow_prov(_run_id, _auth):
        return None

    async def cand_scope(_auth):
        return [track_uuid]

    async def allow_track(tid, _auth):
        return tid == track_uuid

    async def allow_source(sid, _auth):
        return sid == src_uuid

    async def review_auth(_db, tid: UUID, auth: str | None) -> str:
        if auth != f"Bearer {token}":
            raise fastapi.HTTPException(401, detail={"code": "AUTHENTICATION_REQUIRED"})
        if tid != track_uuid:
            raise fastapi.HTTPException(403, detail={"code": "REVIEW_ACCESS_DENIED"})
        return "sainy"

    app = create_app(
        probes={
            "postgresql": lambda: pool.fetchval("SELECT true"),
            "worker": lambda: asyncio.sleep(0, result=True),
        },
        submissions=PostgresIngestSubmission(pool.acquire, allow_ingest),
        job_status=PostgresJobStatus(pool, allow_job),
        observation_search=PostgresObservationSearch(pool, obs_scope),
        source_search=PostgresSourceSearch(pool, src_scope),
        provenance=PostgresProvenance(pool, allow_prov),
        candidates=PostgresCandidateRead(pool, cand_scope, allow_track),
        source_science=PostgresSourceScience(pool, allow_source),
        review_service=PostgresCandidateReview(pool.acquire, review_auth),
    )

    try:
        client = TestClient(app)

        # Readiness
        assert client.get("/v1/health").status_code == 200

        # Ingest submission + job status + unauthorized rejection
        assert client.post("/v1/observations/ingest", json={"archive_url": url}).status_code == 401
        r_sub = client.post(
            "/v1/observations/ingest",
            json={"archive_url": url},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r_sub.status_code == 202
        submitted_uuid = UUID(r_sub.json()["job_id"])
        extra_jobs.append(submitted_uuid)
        assert client.get(r_sub.json()["status_url"]).json()["state"] == "queued"

        # Comparison submission returns 503 when A25 comparison submission is not wired
        r_comp = client.post(
            "/v1/comparisons",
            json={
                "inputs": [
                    {"observation_id": str(obs_uuid), "order": 1},
                    {"observation_id": str(uuid4()), "order": 2},
                ],
                "algorithm_profile": "validated-v1",
            },
        )
        assert r_comp.status_code == 503

        # Observation search
        r_obs = client.get("/v1/observations", params={"band": "D2"})
        assert r_obs.status_code == 200
        assert any(o["observation_id"] == str(obs_uuid) for o in r_obs.json()["observations"])

        # Provenance
        r_prov = client.get(f"/v1/provenance/{comp_job_uuid}")
        assert r_prov.status_code == 200
        assert r_prov.json()["inputs"][0]["sha256"] == sha

        # Candidates & Track detail
        r_cand = client.get("/v1/candidates", params={"flag": "provisional"})
        assert r_cand.status_code == 200
        assert r_cand.json()["candidates"][0]["track_id"] == str(track_uuid)

        r_trk = client.get(f"/v1/tracks/{track_uuid}")
        assert r_trk.status_code == 200
        trk_data = r_trk.json()
        assert trk_data["east_rate_arcsec_per_hour"] == pytest.approx(1.5)
        assert trk_data["rate_covariance"] == [
            [pytest.approx(0.01), 0.0],
            [0.0, pytest.approx(0.04)],
        ]
        assert client.get(f"/v1/tracks/{uuid4()}").status_code == 404

        # Source search, spectrum & light curve (signed negative flux + upper limit preserved)
        r_src = client.get("/v1/sources")
        assert r_src.status_code == 200
        assert r_src.json()["sources"][0]["source_id"] == str(src_uuid)

        r_spec = client.get(f"/v1/sources/{src_uuid}/spectrum")
        assert r_spec.status_code == 200
        assert r_spec.json()["samples"][0]["flux_ujy"] == pytest.approx(-3.5)

        r_lc = client.get(f"/v1/sources/{src_uuid}/lightcurve")
        assert r_lc.status_code == 200
        pt = r_lc.json()["points"][0]
        assert pt["status"] == "upper_limit"
        assert pt["passband_key"] == "D2"
        assert pt["upper_limit_ujy"] == pytest.approx(4.5)

        # Candidate review auth & persistence
        assert (
            client.post(
                f"/v1/candidates/{track_uuid}/reviews",
                json={"decision": "confirm", "rationale": "Consistent motion"},
            ).status_code
            == 401
        )
        r_rev = client.post(
            f"/v1/candidates/{track_uuid}/reviews",
            json={"decision": "confirm", "rationale": "Consistent motion"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r_rev.status_code == 201
        assert r_rev.json()["reviewer"] == "sainy"
    finally:
        asyncio.run(cleanup(src_id, extra_jobs))


def test_http_to_worker_ingest_workflow(monkeypatch, tmp_path):
    """Verify 30.3 HTTP-to-worker ingest lifecycle against PostgreSQL 17."""
    dsn = _require_db_url()
    from io import BytesIO

    import asyncpg
    import numpy as np
    from astropy.io import fits
    from astropy.wcs import WCS

    from spherex_reduction import archive, ingest_worker

    tag = uuid4().hex
    archive_id = f"level2_{tag}"
    url = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/{archive_id}.fits"
    token = f"tok-{tag}"

    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [210.8, 54.3]
    wcs.wcs.crpix = [3.0, 2.0]
    wcs.wcs.cdelt = [-0.002, 0.002]
    header = wcs.to_header()
    header["DATE-AVG"] = "2025-05-10T17:05:35.300"
    header["TIMESYS"] = "UTC"
    header["DETECTOR"] = 2
    buf = BytesIO()
    fits.HDUList(
        [
            fits.PrimaryHDU(),
            fits.ImageHDU(np.ones((3, 5), dtype=np.float32), header=header, name="IMAGE"),
        ]
    ).writeto(buf)
    payload = buf.getvalue()
    expected_sha = hashlib.sha256(payload).hexdigest()

    def cached_download(u, destination, *, max_bytes, attempts=1):
        destination.write_bytes(payload)
        return archive.IngestManifest(
            archive_id=archive_id,
            data_release="dr1",
            local_path=destination,
            source_url=u,
            retrieved_at="2025-05-10T17:06:00+00:00",
            size_bytes=len(payload),
            sha256=expected_sha,
        )

    monkeypatch.setattr(ingest_worker, "download_product", cached_download)

    async def ensure_d2():
        db = await asyncpg.connect(dsn)
        try:
            if not await db.fetchval("SELECT band_id FROM spectral_band WHERE band_name = 'D2'"):
                await db.execute(
                    "INSERT INTO spectral_band (band_name, wavelength_min_um, wavelength_max_um) "
                    "VALUES ('D2', 1.0, 2.0)"
                )
        finally:
            await db.close()

    asyncio.run(ensure_d2())
    pool = _PoolAdapter(dsn)

    async def allow_ingest(_req, auth):
        if auth != f"Bearer {token}":
            raise fastapi.HTTPException(401, detail={"code": "AUTHENTICATION_REQUIRED"})

        async def _grant(_db, _job_id):
            return None

        return _grant

    async def allow_job(_job_id, _auth):
        return None

    async def obs_scope(_auth):
        rows = await pool.fetch(
            "SELECT public_id FROM observation WHERE archive_id = $1", archive_id
        )
        return {row["public_id"]: ["direct_detection"] for row in rows}

    async def allow_prov(_run_id, _auth):
        return None

    app = create_app(
        submissions=PostgresIngestSubmission(pool.acquire, allow_ingest),
        job_status=PostgresJobStatus(pool, allow_job),
        observation_search=PostgresObservationSearch(pool, obs_scope),
        provenance=PostgresProvenance(pool, allow_prov),
    )
    client = TestClient(app)
    created_jobs: list[UUID] = []

    try:
        # First ingest
        r1 = client.post(
            "/v1/observations/ingest",
            json={"archive_url": url},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r1.status_code == 202
        j1 = UUID(r1.json()["job_id"])
        created_jobs.append(j1)
        assert client.get(r1.json()["status_url"]).json()["state"] == "queued"

        async def run_worker_once():
            db = await asyncpg.connect(dsn)
            try:
                return await ingest_worker.run_once(db, tmp_path / "store", max_bytes=1_000_000)
            finally:
                await db.close()

        assert asyncio.run(run_worker_once()) is True
        st1 = client.get(f"/v1/jobs/{j1}").json()
        assert st1["state"] == "succeeded"
        assert len(st1["output_observation_ids"]) == 1
        obs_uuid = st1["output_observation_ids"][0]

        obs_page = client.get("/v1/observations", params={"band": "D2"}).json()
        matched = [o for o in obs_page["observations"] if o["observation_id"] == obs_uuid]
        assert len(matched) == 1
        assert matched[0]["archive_id"] == archive_id

        prov = client.get(f"/v1/provenance/{j1}").json()
        assert prov["inputs"][0]["sha256"] == expected_sha

        # Repeat ingest -> idempotent observation UUID
        r2 = client.post(
            "/v1/observations/ingest",
            json={"archive_url": url},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r2.status_code == 202
        j2 = UUID(r2.json()["job_id"])
        created_jobs.append(j2)
        assert asyncio.run(run_worker_once()) is True
        st2 = client.get(f"/v1/jobs/{j2}").json()
        assert st2["state"] == "succeeded"
        assert st2["output_observation_ids"] == [obs_uuid]
    finally:

        async def cleanup_wf():
            db = await asyncpg.connect(dsn)
            try:
                if created_jobs:
                    await db.execute(
                        "DELETE FROM comparison_job WHERE public_id = ANY($1::uuid[])",
                        created_jobs,
                    )
                await db.execute("DELETE FROM observation WHERE archive_id = $1", archive_id)
            finally:
                await db.close()

        asyncio.run(cleanup_wf())
