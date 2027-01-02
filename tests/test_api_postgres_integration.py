"""PostgreSQL integration tests for Task 30 FastAPI production adapters.

One scene is seeded and removed again: an observation pair with footprints,
a two-epoch candidate track that moves, an unflagged track, a source with a
negative-flux and a positive-flux 3-sigma upper limit, and a bare track to
review. Reviews are append-only and a reviewed track cannot be deleted, so
that one track and its review stay behind by design.
"""

import asyncio
import hashlib
import json
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import asyncpg
import pytest
from conftest import DSN
from fastapi import HTTPException
from fastapi.testclient import TestClient
from scipy.stats import norm

from services.api.candidate_store import PostgresCandidateRead
from services.api.contracts import IngestRequest
from services.api.ingest_store import PostgresIngestSubmission, enqueue_ingest
from services.api.job_status import PostgresJobStatus
from services.api.job_submission import PostgresJobSubmission
from services.api.main import create_app
from services.api.observation_search import PostgresObservationSearch
from services.api.production import build_app
from services.api.provenance import PostgresProvenance
from services.api.review_auth import ReviewerGrant, create_review_app
from services.api.source_science import PostgresSourceScience
from services.api.source_search import PostgresSourceSearch
from spherex_reduction import comparison_worker, measurement_worker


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


async def _seed(db, tag: str) -> dict:
    """Two epochs of a moving track, an unflagged track, a source with two limits."""
    ids: dict = {}
    band_id = await db.fetchval("SELECT band_id FROM spectral_band WHERE band_name = 'D2'")
    if band_id is None:
        band_id = await db.fetchval(
            "INSERT INTO spectral_band (band_name, wavelength_min_um, wavelength_max_um) "
            "VALUES ('D2', 1.0, 2.0) RETURNING band_id"
        )
    ids["obs"] = []
    epochs = ((datetime(2025, 5, 10, 17, 5, tzinfo=UTC), 210.8),
              (datetime(2025, 5, 14, 17, 5, tzinfo=UTC), 211.3))  # fmt: skip
    for i, (when, ra) in enumerate(epochs):
        sha = hashlib.sha256(f"{tag}-{i}".encode()).hexdigest()
        row = await db.fetchrow(
            """
            INSERT INTO observation (
                archive_id, band_id, observation_time, ra_center_deg, dec_center_deg,
                data_product, fits_uri, data_release, sha256
            )
            VALUES ($1, $2, $3, $4, 54.3, 'spectral_image', $5, 'dr1', $6)
            RETURNING observation_id, public_id
            """,
            f"level2_{tag}_{i}", band_id, when, ra, f"/tmp/level2_{tag}_{i}.fits", sha,
        )  # fmt: skip
        await db.execute(
            """
            INSERT INTO spatial_footprint (
                observation_id, vertex_ra_deg, vertex_dec_deg,
                centre_x, centre_y, centre_z, cap_radius_deg, samples_per_edge
            )
            VALUES (
                $1, ARRAY[$2 - 0.1, $2 + 0.1, $2 + 0.1, $2 - 0.1]::double precision[],
                ARRAY[54.2, 54.2, 54.4, 54.4]::double precision[],
                cos(radians(54.3)) * cos(radians($2)), cos(radians(54.3)) * sin(radians($2)),
                sin(radians(54.3)), 0.15, 1
            )
            """,
            row["observation_id"], ra,
        )  # fmt: skip
        ids["obs"].append((row["observation_id"], row["public_id"], sha))
    job = await db.fetchrow(
        "INSERT INTO comparison_job (job_type, status, parameters) "
        "VALUES ('comparison', 'succeeded', '{}'::jsonb) RETURNING job_id, public_id"
    )
    ids["job"] = (job["job_id"], job["public_id"])
    detections = []
    for order, (obs_id, _, _) in enumerate(ids["obs"], start=1):
        await db.execute(
            "INSERT INTO comparison_input (job_id, observation_id, plane_selector, input_order) "
            "VALUES ($1, $2, 'primary', $3)",
            job["job_id"], obs_id, order,
        )  # fmt: skip
    for (obs_id, _, _), ra in zip(ids["obs"], (210.81, 211.31), strict=True):
        detections.append(
            await db.fetchval(
                """
                INSERT INTO detection (
                    job_id, observation_id, plane_selector, x_pixel, y_pixel,
                    flux, flux_uncertainty, positional_uncertainty, ra_deg, dec_deg
                )
                VALUES ($1, $2, 'primary', 100.0, 200.0, 12.5, 1.2, 0.05, $3, 54.31)
                RETURNING detection_id
                """,
                job["job_id"],
                obs_id,
                ra,
            )  # fmt: skip
        )
    tracks = []
    for flags, members in ((8, detections), (0, detections[:1])):  # 8 = provisional
        track = await db.fetchrow(
            """
            INSERT INTO candidate_track (
                candidate_status, classification, estimated_motion_ra, estimated_motion_dec,
                motion_sigma_ra, motion_sigma_dec, quality_flags
            )
            VALUES ('proposed', 'moving_object_candidate', 1.5, -0.4, 0.1, 0.2, $1)
            RETURNING track_id, public_id
            """,
            flags,
        )
        for det_id in members:
            obs_id = await db.fetchval(
                "SELECT observation_id FROM detection WHERE detection_id = $1", det_id
            )
            await db.execute(
                "INSERT INTO track_detection (track_id, detection_id, observation_id) "
                "VALUES ($1, $2, $3)",
                track["track_id"], det_id, obs_id,
            )  # fmt: skip
        tracks.append((track["track_id"], track["public_id"]))
    ids["moving"], ids["unflagged"] = tracks
    review = await db.fetchrow(
        "INSERT INTO candidate_track (candidate_status) VALUES ('proposed') "
        "RETURNING track_id, public_id"
    )
    ids["review"] = (review["track_id"], review["public_id"])
    src = await db.fetchrow(
        "INSERT INTO source (ra_deg, dec_deg) VALUES (210.82, 54.32) RETURNING source_id, public_id"
    )
    ids["source"] = (src["source_id"], src["public_id"])
    for (obs_id, _, _), flux in zip(ids["obs"], (-3.5, 2.0), strict=True):
        await db.execute(
            """
            INSERT INTO source_measurement (
                job_id, observation_id, plane_selector, source_id, method,
                ra_deg, dec_deg, aperture_radius_pix, flux, flux_unit,
                uncertainty_status, flux_uncertainty, is_upper_limit, limit_sigma,
                wavelength_source, effective_wavelength_um, value_status
            )
            VALUES (
                $1, $2, 'primary', $3, 'forced_fixed', 210.82, 54.32, 2.0, $4, 'uJy',
                'measured', 1.5, true, 3.0, 'local_response', 1.51, 'measured'
            )
            """,
            job["job_id"], obs_id, src["source_id"], flux,
        )  # fmt: skip
    return ids


async def _cleanup(db, ids: dict, extra_jobs: list) -> None:
    """Remove everything seeded except the reviewed track (reviews are append-only)."""
    if ids.get("source"):
        await db.execute("DELETE FROM source_measurement WHERE source_id = $1", ids["source"][0])
        await db.execute("DELETE FROM source WHERE source_id = $1", ids["source"][0])
    tracks = [ids[k][0] for k in ("moving", "unflagged") if ids.get(k)]
    if tracks:
        await db.execute("DELETE FROM track_detection WHERE track_id = ANY($1::bigint[])", tracks)
        await db.execute("DELETE FROM candidate_track WHERE track_id = ANY($1::bigint[])", tracks)
    if ids.get("job"):
        await db.execute("DELETE FROM detection WHERE job_id = $1", ids["job"][0])
        await db.execute("DELETE FROM comparison_job WHERE job_id = $1", ids["job"][0])
    if extra_jobs:
        await db.execute("DELETE FROM comparison_job WHERE public_id = ANY($1::uuid[])", extra_jobs)
    obs = [o[0] for o in ids.get("obs", [])]
    if obs:
        await db.execute("DELETE FROM observation WHERE observation_id = ANY($1::bigint[])", obs)


def test_api_adapters_end_to_end_against_postgres():
    dsn = _require_db_url()
    tag = uuid4().hex
    token = f"tok-{tag}"
    url = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_{tag}_new.fits"
    pool = _PoolAdapter(dsn)
    ids: dict = {}
    extra_jobs: list = []

    async def run(coro_fn, *args):
        db = await asyncpg.connect(dsn)
        try:
            return await coro_fn(db, *args)
        finally:
            await db.close()

    try:
        ids.update(asyncio.run(run(_seed, tag)))
        (_, obs_a, sha_a), (_, obs_b, _) = ids["obs"]
        moving, unflagged = ids["moving"][1], ids["unflagged"][1]
        source = ids["source"][1]

        async def allow_ingest(_req, auth):
            if auth != f"Bearer {token}":
                raise HTTPException(401, detail={"code": "AUTHENTICATION_REQUIRED"})

            async def _grant(_db, _job_id):
                return None

            return _grant

        async def allow(*_args):
            return None

        async def obs_scope(_auth):
            return {obs_a: ["direct_detection"], obs_b: ["direct_detection"]}

        async def src_scope(_obs_id, _auth):
            return [source]

        async def cand_scope(_auth):
            return [moving, unflagged]

        async def allow_track(tid, _auth):
            return tid in (moving, unflagged)

        async def allow_source(sid, _auth):
            return sid == source

        client = TestClient(
            create_app(
                probes={
                    "postgresql": lambda: pool.fetchval("SELECT true"),
                    "worker": lambda: asyncio.sleep(0, result=True),
                },
                submissions=PostgresIngestSubmission(pool.acquire, allow_ingest),
                job_status=PostgresJobStatus(pool, allow),
                observation_search=PostgresObservationSearch(pool, obs_scope),
                source_search=PostgresSourceSearch(pool, src_scope),
                provenance=PostgresProvenance(pool, allow),
                candidates=PostgresCandidateRead(pool, cand_scope, allow_track),
                source_science=PostgresSourceScience(pool, allow_source),
            )
        )
        assert client.get("/v1/health").status_code == 200

        # ingest: refused without credentials, queued with them
        assert client.post("/v1/observations/ingest", json={"archive_url": url}).status_code == 401
        r_sub = client.post(
            "/v1/observations/ingest",
            json={"archive_url": url},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r_sub.status_code == 202
        extra_jobs.append(r_sub.json()["job_id"])
        assert client.get(r_sub.json()["status_url"]).json()["state"] == "queued"

        # a finished comparison lists each of its tracks once
        done = client.get(f"/v1/jobs/{ids['job'][1]}").json()
        assert done["output_track_ids"] == [str(moving), str(unflagged)]
        assert done["output_observation_ids"] == []
        assert (
            client.post(
                "/v1/comparisons",
                json={
                    "inputs": [
                        {"observation_id": str(obs_a), "order": 1},
                        {"observation_id": str(obs_b), "order": 2},
                    ],
                    "algorithm_profile": "validated-v1",
                },
            ).status_code
            == 503
        )

        # observation cone: exact footprint check, not just the bounding cap
        def found(params):
            page = client.get("/v1/observations", params=params).json()["observations"]
            return {o["observation_id"] for o in page}

        assert found({"band": "D2"}) == {str(obs_a), str(obs_b)}
        inside = {"ra_deg": 210.8, "dec_deg": 54.3, "radius_deg": 0.001}
        assert found(inside) == {str(obs_a)}
        # 0.02 deg north of the box: inside its 0.15 deg cap, outside the footprint
        assert found({"ra_deg": 210.8, "dec_deg": 54.42, "radius_deg": 0.001}) == set()
        assert found({"ra_deg": 210.8, "dec_deg": 54.42, "radius_deg": 0.03}) == {str(obs_a)}

        # provenance
        r_prov = client.get(f"/v1/provenance/{ids['job'][1]}")
        assert r_prov.status_code == 200
        assert {i["sha256"] for i in r_prov.json()["inputs"]} >= {sha_a}

        # candidates: any member epoch matches a time range or cone
        def tracks(params):
            r = client.get("/v1/candidates", params=params)
            assert r.status_code == 200, r.text
            return {c["track_id"] for c in r.json()["candidates"]}

        assert tracks({}) == {str(moving), str(unflagged)}
        assert tracks({"flag": "provisional"}) == {str(moving)}
        assert client.get("/v1/candidates", params={"flag": "provisonal"}).status_code == 422
        assert tracks({"start": "2025-05-12T00:00:00Z"}) == {str(moving)}  # second epoch only
        second_epoch = {"ra_deg": 211.31, "dec_deg": 54.31, "radius_deg": 0.01}
        assert tracks(second_epoch) == {str(moving)}

        r_trk = client.get(f"/v1/tracks/{moving}")
        assert r_trk.status_code == 200
        trk = r_trk.json()
        assert len(trk["epochs"]) == 2
        assert trk["east_rate_arcsec_per_hour"] == pytest.approx(1.5)
        assert trk["rate_covariance"] == [[pytest.approx(0.01), None], [None, pytest.approx(0.04)]]
        assert client.get(f"/v1/tracks/{uuid4()}").status_code == 404
        lineage = f"/v1/provenance/{ids['job'][1]}"
        assert {epoch["provenance_url"] for epoch in trk["epochs"]} == {lineage}

        # sources, spectrum and light curve: limits are max(0, flux) + 3 sigma
        r_src = client.get("/v1/sources")
        assert [s["source_id"] for s in r_src.json()["sources"]] == [str(source)]
        spectrum = client.get(f"/v1/sources/{source}/spectrum").json()["samples"]
        points = client.get(f"/v1/sources/{source}/lightcurve").json()["points"]
        for rows in (spectrum, points):
            assert [r["status"] for r in rows] == ["upper_limit", "upper_limit"]
            assert [r["flux_ujy"] for r in rows] == [pytest.approx(-3.5), pytest.approx(2.0)]
            assert [r["upper_limit_ujy"] for r in rows] == [
                pytest.approx(4.5),
                pytest.approx(6.5),
            ]
            assert rows[0]["limit_confidence"] == pytest.approx(norm.cdf(3.0))
            assert {r["provenance_url"] for r in rows} == {lineage}
        assert all(p["passband_key"] is None for p in points)  # a detector is not a passband

        # reviews through the real bearer-token factory
        review_client = TestClient(
            create_review_app(
                pool.acquire,
                {
                    hashlib.sha256(token.encode()).digest(): ReviewerGrant(
                        "sainy", frozenset({ids["review"][1]})
                    )
                },
            )
        )
        body = {"decision": "confirm", "rationale": "Consistent motion"}
        target = f"/v1/candidates/{ids['review'][1]}/reviews"
        assert review_client.post(target, json=body).status_code == 401
        wrong = {"Authorization": "Bearer not-the-token"}
        assert review_client.post(target, json=body, headers=wrong).status_code == 401
        right = {"Authorization": f"Bearer {token}"}
        other = f"/v1/candidates/{moving}/reviews"
        assert review_client.post(other, json=body, headers=right).status_code == 403
        r_rev = review_client.post(target, json=body, headers=right)
        assert r_rev.status_code == 201
        assert r_rev.json()["reviewer"] == "sainy"
    finally:
        asyncio.run(run(_cleanup, ids, extra_jobs))


def test_a_failed_access_grant_rolls_back_the_queued_job():
    dsn = _require_db_url()
    url = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_{uuid4().hex}.fits"

    async def failing_grant(_db, _job_id):
        raise RuntimeError("grant table unavailable")

    async def scenario():
        db = await asyncpg.connect(dsn)
        try:
            with pytest.raises(RuntimeError, match="grant table unavailable"):
                await enqueue_ingest(db, IngestRequest(archive_url=url), failing_grant)
            return await db.fetchval(
                "SELECT count(*) FROM comparison_job WHERE parameters->>'archive_url' = $1", url
            )
        finally:
            await db.close()

    assert asyncio.run(scenario()) == 0


def test_http_to_worker_ingest_workflow(monkeypatch, tmp_path):
    """Verify 30.3 HTTP-to-worker ingest lifecycle against PostgreSQL 17."""
    dsn = _require_db_url()
    from io import BytesIO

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
            # the worker claims any queued ingest job: retire ones left by other tests
            await db.execute(
                "UPDATE comparison_job SET status = 'failed', reason_code = 'TEST_ISOLATION', "
                "lease_token = NULL, lease_expires_at = NULL "
                "WHERE job_type = 'ingest' AND status IN ('queued', 'retrying', 'running')"
            )
        finally:
            await db.close()

    asyncio.run(ensure_d2())
    pool = _PoolAdapter(dsn)

    async def allow_ingest(_req, auth):
        if auth != f"Bearer {token}":
            raise HTTPException(401, detail={"code": "AUTHENTICATION_REQUIRED"})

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


# A25: comparison and measurement submissions ---------------------------------

SUBMIT_TOKEN = "Bearer submit-fixture"
SUBMIT_T0 = datetime(2025, 7, 30, 21, 8, tzinfo=UTC)


def _with_db(dsn, work, *args, **kwargs):
    async def main():
        db = await asyncpg.connect(dsn)
        try:
            return await work(db, *args, **kwargs)
        finally:
            await db.close()

    return asyncio.run(main())


async def _submission_observation(db, when, ra, dec=54.3, *, footprint=True):
    """A D2 observation; its footprint is a 0.2-degree square inside a 0.15-degree cap."""
    band_id = await db.fetchval("SELECT band_id FROM spectral_band WHERE band_name = 'D2'")
    if band_id is None:
        band_id = await db.fetchval(
            "INSERT INTO spectral_band (band_name, wavelength_min_um, wavelength_max_um) "
            "VALUES ('D2', 1.0, 2.0) RETURNING band_id"
        )
    tag = uuid4().hex
    row = await db.fetchrow(
        """
        INSERT INTO observation (
            archive_id, band_id, observation_time, ra_center_deg, dec_center_deg,
            data_product, fits_uri, data_release, sha256
        )
        VALUES ($1, $2, $3, $4, $5, 'spectral_image', $6, 'dr1', $7)
        RETURNING observation_id, public_id
        """,
        f"level2_{tag}", band_id, when, ra, dec, f"/tmp/level2_{tag}.fits",
        hashlib.sha256(tag.encode()).hexdigest(),
    )  # fmt: skip
    if footprint:
        await db.execute(
            """
            INSERT INTO spatial_footprint (
                observation_id, vertex_ra_deg, vertex_dec_deg,
                centre_x, centre_y, centre_z, cap_radius_deg, samples_per_edge
            )
            VALUES (
                $1, ARRAY[$2 - 0.1, $2 + 0.1, $2 + 0.1, $2 - 0.1]::double precision[],
                ARRAY[$3 - 0.1, $3 - 0.1, $3 + 0.1, $3 + 0.1]::double precision[],
                cos(radians($3)) * cos(radians($2)), cos(radians($3)) * sin(radians($2)),
                sin(radians($3)), 0.15, 1
            )
            """,
            row["observation_id"], ra, dec,
        )  # fmt: skip
    return row


async def _cleanup_submissions(db, observations, jobs):
    await db.execute("DELETE FROM comparison_job WHERE public_id = ANY($1::uuid[])", jobs)
    await db.execute(
        "DELETE FROM observation WHERE observation_id = ANY($1::bigint[])",
        [row["observation_id"] for row in observations],
    )


def _submission_service(dsn, grants=None, **options):
    async def authorize(_request, authorization):
        if authorization != SUBMIT_TOKEN:
            raise HTTPException(401, detail={"code": "AUTHENTICATION_REQUIRED"})

        async def grant(_db, job_id):
            if grants is not None:
                grants.append(job_id)

        return grant

    return PostgresJobSubmission(_PoolAdapter(dsn).acquire, authorize, **options)


def _inputs(*observations):
    return [
        {"observation_id": str(row["public_id"]), "order": order}
        for order, row in enumerate(observations, start=1)
    ]


async def _queued_job(db, public_id):
    job = await db.fetchrow(
        "SELECT job_id, job_type, status, parameters::text AS parameters "
        "FROM comparison_job WHERE public_id = $1",
        public_id,
    )
    inputs = await db.fetch(
        "SELECT observation_id, plane_selector, input_order FROM comparison_input "
        "WHERE job_id = $1 ORDER BY input_order",
        job["job_id"],
    )
    return job, [tuple(row) for row in inputs]


def test_a_comparison_is_queued_with_its_inputs_in_request_order():
    dsn = _require_db_url()
    first = _with_db(dsn, _submission_observation, SUBMIT_T0, 210.80)
    second = _with_db(dsn, _submission_observation, SUBMIT_T0 + timedelta(hours=81), 210.85)
    grants, jobs = [], []
    try:
        body = {"inputs": _inputs(second, first), "algorithm_profile": "validated-v1"}
        with TestClient(create_app(submissions=_submission_service(dsn, grants))) as client:
            response = client.post(
                "/v1/comparisons", json=body, headers={"Authorization": SUBMIT_TOKEN}
            )
        assert response.status_code == 202
        job_id = response.json()["job_id"]
        jobs.append(job_id)
        job, inputs = _with_db(dsn, _queued_job, job_id)
        assert (job["job_type"], job["status"]) == ("comparison", "queued")
        assert '"algorithm_profile": "validated-v1"' in job["parameters"]
        assert inputs == [
            (second["observation_id"], "primary", 1),
            (first["observation_id"], "primary", 2),
        ]
        assert [str(grant) for grant in grants] == [job_id]
    finally:
        _with_db(dsn, _cleanup_submissions, [first, second], jobs)


def test_a_measurement_is_queued_with_its_target():
    dsn = _require_db_url()
    observation = _with_db(dsn, _submission_observation, SUBMIT_T0, 210.80)
    jobs = []
    try:
        body = {
            "inputs": _inputs(observation),
            "position": {"ra_deg": 210.81, "dec_deg": 54.31},
            "aperture_radius_pix": 2.0,
        }
        with TestClient(create_app(submissions=_submission_service(dsn))) as client:
            response = client.post(
                "/v1/measurements", json=body, headers={"Authorization": SUBMIT_TOKEN}
            )
        assert response.status_code == 202
        jobs.append(response.json()["job_id"])
        job, inputs = _with_db(dsn, _queued_job, jobs[0])
        assert (job["job_type"], job["status"]) == ("measurement", "queued")
        assert '"ra_deg": 210.81' in job["parameters"]
        assert inputs == [(observation["observation_id"], "primary", 1)]
    finally:
        _with_db(dsn, _cleanup_submissions, [observation], jobs)


def test_unknown_inputs_and_refused_callers_write_nothing():
    dsn = _require_db_url()
    observation = _with_db(dsn, _submission_observation, SUBMIT_T0, 210.80)
    missing = str(uuid4())
    count = "SELECT count(*) FROM comparison_job"
    try:
        before = _with_db(dsn, lambda db: db.fetchval(count))
        body = {
            "inputs": [*_inputs(observation), {"observation_id": missing, "order": 2}],
            "algorithm_profile": "validated-v1",
        }
        with TestClient(create_app(submissions=_submission_service(dsn))) as client:
            unknown = client.post(
                "/v1/comparisons", json=body, headers={"Authorization": SUBMIT_TOKEN}
            )
            anonymous = client.post("/v1/comparisons", json=body)
        assert unknown.status_code == 409
        assert unknown.json()["detail"] == {
            "code": "INPUT_NOT_AVAILABLE",
            "observation_ids": [missing],
        }
        assert anonymous.status_code == 401
        assert _with_db(dsn, lambda db: db.fetchval(count)) == before
    finally:
        _with_db(dsn, _cleanup_submissions, [observation], [])


def test_a_request_of_the_wrong_kind_is_a_programming_error():
    service = PostgresJobSubmission(lambda: None, None)
    with pytest.raises(TypeError, match="'ingest' job"):
        asyncio.run(service.submit("ingest", object(), SUBMIT_TOKEN))


def test_comparison_inputs_need_distinct_times_footprints_and_shared_sky():
    dsn = _require_db_url()
    hours = [0, 0, 81, 85, 90]  # the reference and its twin share a midpoint
    ras = [210.80, 210.85, 210.90, 215.0, 210.82]
    rows = [
        _with_db(dsn, _submission_observation, SUBMIT_T0 + timedelta(hours=h), ra, footprint=i != 4)
        for i, (h, ra) in enumerate(zip(hours, ras, strict=True))
    ]
    ref, twin, near, far, bare = rows
    cases = [
        ((ref, twin), "INPUTS_SAME_EPOCH", [ref, twin]),
        ((ref, bare), "FOOTPRINT_UNAVAILABLE", [bare]),
        ((ref, near, far), "INPUTS_NO_SHARED_SKY", [far]),  # 2.4 degrees from the reference
    ]
    count = "SELECT count(*) FROM comparison_job"
    try:
        before = _with_db(dsn, lambda db: db.fetchval(count))
        with TestClient(create_app(submissions=_submission_service(dsn))) as client:
            for inputs, code, named in cases:
                body = {"inputs": _inputs(*inputs), "algorithm_profile": "validated-v1"}
                response = client.post(
                    "/v1/comparisons", json=body, headers={"Authorization": SUBMIT_TOKEN}
                )
                assert response.status_code == 409, code
                assert response.json()["detail"] == {
                    "code": code,
                    "observation_ids": [str(row["public_id"]) for row in named],
                }
        assert _with_db(dsn, lambda db: db.fetchval(count)) == before
    finally:
        _with_db(dsn, _cleanup_submissions, rows, [])


async def _measurement_targets(db):
    source = await db.fetchrow(
        "INSERT INTO source (ra_deg, dec_deg) VALUES (210.81, 54.31) RETURNING source_id, public_id"
    )
    fitted = await db.fetchrow(
        "INSERT INTO candidate_track (estimated_motion_ra, estimated_motion_dec, "
        "motion_sigma_ra, motion_sigma_dec) VALUES (22.5, 5.9, 0.1, 0.1) "
        "RETURNING track_id, public_id"
    )
    unfitted = await db.fetchrow(
        "INSERT INTO candidate_track DEFAULT VALUES RETURNING track_id, public_id"
    )
    return source, fitted, unfitted


async def _drop_measurement_targets(db, source, tracks):
    await db.execute("DELETE FROM source WHERE source_id = $1", source["source_id"])
    await db.execute(
        "DELETE FROM candidate_track WHERE track_id = ANY($1::bigint[])",
        [track["track_id"] for track in tracks],
    )


def test_measurement_targets_must_exist_and_a_track_needs_a_motion_fit():
    dsn = _require_db_url()
    observation = _with_db(dsn, _submission_observation, SUBMIT_T0, 210.80)
    source, fitted, unfitted = _with_db(dsn, _measurement_targets)
    jobs = []
    try:
        with TestClient(create_app(submissions=_submission_service(dsn))) as client:

            def post(**target):
                body = {"inputs": _inputs(observation), "aperture_radius_pix": 2.0, **target}
                return client.post(
                    "/v1/measurements", json=body, headers={"Authorization": SUBMIT_TOKEN}
                )

            refused = [
                (post(source_id=str(uuid4())), "TARGET_NOT_AVAILABLE"),
                (post(track_id=str(uuid4())), "TARGET_NOT_AVAILABLE"),
                (post(track_id=str(unfitted["public_id"])), "TRACK_NOT_ELIGIBLE"),
            ]
            for response, code in refused:
                assert response.status_code == 409
                assert response.json()["detail"] == {"code": code}
            for target in (
                {"source_id": str(source["public_id"])},
                {"track_id": str(fitted["public_id"])},
            ):
                response = post(**target)
                assert response.status_code == 202
                jobs.append(response.json()["job_id"])
    finally:
        _with_db(dsn, _cleanup_submissions, [observation], jobs)
        _with_db(dsn, _drop_measurement_targets, source, [fitted, unfitted])


def test_the_same_work_is_queued_once_until_its_job_fails():
    dsn = _require_db_url()
    first = _with_db(dsn, _submission_observation, SUBMIT_T0, 210.80)
    second = _with_db(dsn, _submission_observation, SUBMIT_T0 + timedelta(hours=81), 210.85)
    body = {"inputs": _inputs(first, second), "algorithm_profile": "validated-v1"}
    cutout = {**body, "cutout": {"ra_deg": 210.82, "dec_deg": 54.3, "width_arcmin": 10}}
    jobs = []
    try:
        with TestClient(create_app(submissions=_submission_service(dsn))) as client:

            def post(json):
                response = client.post(
                    "/v1/comparisons", json=json, headers={"Authorization": SUBMIT_TOKEN}
                )
                assert response.status_code == 202
                jobs.append(response.json()["job_id"])
                return jobs[-1]

            queued = post(body)
            assert post(body) == queued
            assert post(cutout) != queued  # different work
            _with_db(
                dsn,
                lambda db: db.execute(
                    "UPDATE comparison_job SET status = 'failed', reason_code = 'TEST' "
                    "WHERE public_id = $1",
                    queued,
                ),
            )
            assert post(body) not in (queued, jobs[2])  # a failed job is retried as new work
        signatures = _with_db(
            dsn,
            lambda db: db.fetch(
                "SELECT DISTINCT execution_signature FROM comparison_job "
                "WHERE public_id = ANY($1::uuid[])",
                sorted(set(jobs)),
            ),
        )
        assert len(signatures) == 2  # the plain body (twice queued) and the cutout
    finally:
        _with_db(dsn, _cleanup_submissions, [first, second], sorted(set(jobs)))


def test_a_full_queue_refuses_new_work_with_429_but_returns_waiting_work():
    dsn = _require_db_url()
    first = _with_db(dsn, _submission_observation, SUBMIT_T0, 210.80)
    second = _with_db(dsn, _submission_observation, SUBMIT_T0 + timedelta(hours=81), 210.85)
    body = {"inputs": _inputs(first, second), "algorithm_profile": "validated-v1"}
    other = {**body, "cutout": {"ra_deg": 210.82, "dec_deg": 54.3, "width_arcmin": 10}}
    waiting = _with_db(
        dsn,
        lambda db: db.fetchval(
            "SELECT count(*) FROM comparison_job WHERE job_type <> 'ingest' "
            "AND status IN ('queued', 'running', 'retrying')"
        ),
    )
    service = _submission_service(dsn, max_waiting=waiting + 1)
    jobs = []
    try:
        with TestClient(create_app(submissions=service)) as client:
            headers = {"Authorization": SUBMIT_TOKEN}
            accepted = client.post("/v1/comparisons", json=body, headers=headers)
            assert accepted.status_code == 202
            jobs.append(accepted.json()["job_id"])
            full = client.post("/v1/comparisons", json=other, headers=headers)
            assert full.status_code == 429
            assert full.json()["detail"] == {"code": "QUEUE_FULL"}
            assert full.headers["Retry-After"] == "60"
            again = client.post("/v1/comparisons", json=body, headers=headers)
            assert (again.status_code, again.json()["job_id"]) == (202, jobs[0])
        with pytest.raises(ValueError, match="max_waiting"):
            _submission_service(dsn, max_waiting=0)
    finally:
        _with_db(dsn, _cleanup_submissions, [first, second], jobs)


# Task 35: the deployed app's own wiring ---------------------------------------


def _deployed(dsn, submit_token="", review_token=""):
    def digest(token):
        return hashlib.sha256(token.encode()).hexdigest()

    return build_app(
        {
            "SPHEREX_DATABASE_URL": dsn,
            "SPHEREX_INGEST_TOKENS": digest(submit_token) if submit_token else "",
            "SPHEREX_REVIEWERS": f"{digest(review_token)}:reviewer" if review_token else "",
        }
    )


async def _job_in_state(db, observation, state, reason):
    lease = "gen_random_uuid(), now() + interval '1 hour'" if state == "running" else "NULL, NULL"
    job = await db.fetchrow(
        "INSERT INTO comparison_job (job_type, status, reason_code, lease_token, "
        f"lease_expires_at) VALUES ('ingest', $1, $2, {lease}) RETURNING job_id, public_id",
        state,
        reason,
    )
    await db.execute(
        "INSERT INTO comparison_input (job_id, observation_id, input_order) VALUES ($1, $2, 1)",
        job["job_id"],
        observation["observation_id"],
    )
    return str(job["public_id"])


def test_every_job_state_is_readable_and_only_success_has_outputs():
    dsn = _require_db_url()
    observation = _with_db(dsn, _submission_observation, SUBMIT_T0, 210.80)
    states = {
        "queued": None,
        "running": None,
        "retrying": "ARCHIVE_UNAVAILABLE",
        "succeeded": None,
        "rejected": "NOT_A_FITS_PRODUCT",
        "failed": "ATTEMPT_LIMIT",
    }
    jobs = []
    try:
        with TestClient(_deployed(dsn)) as client:
            for state, reason in states.items():
                jobs.append(_with_db(dsn, _job_in_state, observation, state, reason))
                response = client.get(f"/v1/jobs/{jobs[-1]}")
                assert response.status_code == 200
                outputs = [str(observation["public_id"])] if state == "succeeded" else []
                assert response.json() == {
                    "job_id": jobs[-1],
                    "state": state,
                    "stage": None,
                    "reason_code": reason,
                    "retryable": state == "retrying",
                    "output_observation_ids": outputs,
                    "output_source_ids": [],
                    "output_track_ids": [],
                }
            missing = client.get(f"/v1/jobs/{uuid4()}")
            assert (missing.status_code, missing.json()["detail"]["code"]) == (404, "JOB_NOT_FOUND")
            assert client.get("/v1/jobs/not-a-uuid").status_code == 422
    finally:
        _with_db(dsn, _cleanup_submissions, [observation], jobs)


_WRITTEN = (
    "SELECT (SELECT count(*) FROM comparison_job) + (SELECT count(*) FROM candidate_review) "
    "+ (SELECT count(*) FROM observation)"
)


def _write_requests():
    """One well-formed request for each route that writes."""
    inputs = [{"observation_id": str(uuid4()), "order": order} for order in (1, 2)]
    url = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_{uuid4().hex}.fits"
    return {
        "/v1/observations/ingest": {"archive_url": url},
        "/v1/comparisons": {"inputs": inputs, "algorithm_profile": "validated-v1"},
        "/v1/measurements": {
            "inputs": inputs,
            "source_id": str(uuid4()),
            "aperture_radius_pix": 2.5,
        },
        f"/v1/candidates/{uuid4()}/reviews": {"decision": "reject", "rationale": "One pixel"},
    }


def test_no_write_route_accepts_missing_wrong_or_borrowed_credentials():
    dsn = _require_db_url()
    submit, review = uuid4().hex, uuid4().hex
    before = _with_db(dsn, lambda db: db.fetchval(_WRITTEN))
    with TestClient(_deployed(dsn, submit, review)) as client:
        for path, body in _write_requests().items():
            own, other = (review, submit) if path.endswith("/reviews") else (submit, review)
            for header in (
                None,
                "",
                own,  # no scheme
                f"Basic {own}",
                "Bearer ",
                f"Bearer {own} extra",
                f"Bearer {uuid4().hex}",
                f"Bearer {other}",  # a valid token for the other role
            ):
                headers = {} if header is None else {"Authorization": header}
                response = client.post(path, json=body, headers=headers)
                assert response.status_code == 401, (path, header)
                assert response.json()["detail"] == {"code": "AUTHENTICATION_REQUIRED"}
                assert response.headers["WWW-Authenticate"] == "Bearer"
    assert _with_db(dsn, lambda db: db.fetchval(_WRITTEN)) == before


def test_malformed_requests_get_422_and_write_nothing():
    dsn = _require_db_url()
    submit, review = uuid4().hex, uuid4().hex
    ingest, comparison, measurement, reviews = _write_requests().items()
    one, two = comparison[1]["inputs"]
    many = [{"observation_id": str(uuid4()), "order": order} for order in range(1, 102)]
    place = {"ra_deg": 10.0, "dec_deg": 5.0}
    cases = [
        (ingest, {"archive_url": "https://example.org/level2_x.fits"}),
        (ingest, {"max_bytes": 1}),  # unknown fields are refused, not ignored
        (comparison, {"inputs": [one]}),
        (comparison, {"inputs": [two, one]}),
        (comparison, {"inputs": [one, {**one, "order": 2}]}),
        (comparison, {"inputs": many}),
        (comparison, {"inputs": [one, {**two, "plane_selector": "secondary"}]}),
        (comparison, {"algorithm_profile": "experimental"}),
        (comparison, {"cutout": {**place, "width_arcmin": 61}}),
        (comparison, {"cutout": {**place, "ra_deg": 360, "width_arcmin": 5}}),
        (measurement, {"source_id": None}),
        (measurement, {"position": place}),  # two targets
        (measurement, {"aperture_radius_pix": 0}),
        (measurement, {"aperture_radius_pix": "wide"}),
        (reviews, {"decision": "maybe"}),
        (reviews, {"rationale": "  "}),
    ]
    before = _with_db(dsn, lambda db: db.fetchval(_WRITTEN))
    with TestClient(_deployed(dsn, submit, review)) as client:
        for (path, body), change in cases:
            token = review if path.endswith("/reviews") else submit
            response = client.post(
                path, json={**body, **change}, headers={"Authorization": f"Bearer {token}"}
            )
            assert response.status_code == 422, (path, change, response.text)
    assert _with_db(dsn, lambda db: db.fetchval(_WRITTEN)) == before


def test_the_deployed_queue_limit_holds_back_science_jobs_but_not_ingest():
    dsn = _require_db_url()
    token = uuid4().hex
    headers = {"Authorization": f"Bearer {token}"}
    first = _with_db(dsn, _submission_observation, SUBMIT_T0, 210.80)
    second = _with_db(dsn, _submission_observation, SUBMIT_T0 + timedelta(hours=81), 210.85)
    filler = _with_db(
        dsn,
        lambda db: db.fetch(
            "INSERT INTO comparison_job (job_type) "
            "SELECT 'measurement' FROM generate_series(1, 50) RETURNING public_id"
        ),
    )
    jobs = [str(row["public_id"]) for row in filler]
    try:
        with TestClient(_deployed(dsn, token)) as client:
            body = {"inputs": _inputs(first, second), "algorithm_profile": "validated-v1"}
            full = client.post("/v1/comparisons", json=body, headers=headers)
            assert (full.status_code, full.json()["detail"]["code"]) == (429, "QUEUE_FULL")
            assert full.headers["Retry-After"] == "60"
            path, ingest = next(iter(_write_requests().items()))
            accepted = client.post(path, json=ingest, headers=headers)
            assert accepted.status_code == 202
            jobs.append(accepted.json()["job_id"])
            _with_db(dsn, _cleanup_submissions, [], jobs[:50])  # the queue drains
            admitted = client.post("/v1/comparisons", json=body, headers=headers)
            assert admitted.status_code == 202
            jobs.append(admitted.json()["job_id"])
    finally:
        _with_db(dsn, _cleanup_submissions, [first, second], jobs)


def _read(*paths):
    """GET each path from the deployed app; every one must answer 200."""
    with TestClient(_deployed(os.environ[DSN])) as client:  # a pool belongs to one event loop
        responses = [client.get(path) for path in paths]
    assert [r.status_code for r in responses] == [200] * len(paths), [r.text for r in responses]
    return [r.json() for r in responses]


def test_provenance_names_the_result_files_of_a_run_by_hash(queue, moving_field, tmp_path):
    async def scenario(q):
        job = await q.submit(moving_field())
        run = (await q.job(job))["public_id"]
        [waiting] = await asyncio.to_thread(_read, f"/v1/provenance/{run}")
        assert (len(waiting["inputs"]), waiting["artifacts"]) == (3, [])

        assert await comparison_worker.run_once(q.db, tmp_path / "out")
        [manifest] = (tmp_path / "out").rglob("run_manifest.json")
        [done] = await asyncio.to_thread(_read, f"/v1/provenance/{run}")
        [artifact] = done["artifacts"]
        assert artifact["artifact_type"] == "run_manifest"
        assert artifact["sha256"] == hashlib.sha256(manifest.read_bytes()).hexdigest()
        assert str(tmp_path) not in json.dumps(done)  # the server's paths stay private

    queue(scenario)


def test_a_followed_track_carries_its_measurements_and_residual_evidence(
    queue, moving_field, tmp_path
):
    async def scenario(q):
        found = await q.submit(moving_field())
        assert await comparison_worker.run_once(q.db, tmp_path / "out")
        members = await q.db.fetch(
            "SELECT t.public_id, detection_id FROM candidate_track t "
            "JOIN track_detection USING (track_id) JOIN detection d USING (detection_id) "
            "JOIN observation o ON o.observation_id = d.observation_id "
            "WHERE d.job_id = $1 ORDER BY o.observation_time",
            found,
        )
        track = members[0]["public_id"]
        [bare] = await asyncio.to_thread(_read, f"/v1/tracks/{track}")
        assert (bare["spectrum"], bare["light_curve"], bare["residuals"]) == ([], [], [])

        # This field is too small for difference mode, so its evidence is stored here.
        artifact = await q.db.fetchrow(
            "INSERT INTO processing_artifact (job_id, artifact_type, storage_uri) "
            "VALUES ($1, 'difference_fits', $2) RETURNING artifact_id, public_id",
            found, f"{tmp_path}/difference_2.fits",
        )  # fmt: skip
        residual = await q.db.fetchval(
            "INSERT INTO difference_residual (artifact_id, job_id, artifact_type, x_pixel, "
            "y_pixel, ra_deg, dec_deg, peak_z, npix, quality_flags) "
            "VALUES ($1, $2, 'difference_fits', 3, 20, 120.0, 30.0, -7.5, 4, 9) "
            "RETURNING residual_id",
            artifact["artifact_id"], found,
        )  # fmt: skip
        await q.db.execute(
            "INSERT INTO residual_detection (residual_id, detection_id, job_id) "
            "VALUES ($1, $2, $3)",
            residual, members[1]["detection_id"], found,
        )  # fmt: skip
        followed = await q.submit_measurement(q.observations, track_id=str(track))
        assert await measurement_worker.run_once(q.db, tmp_path / "out")

        [detail] = await asyncio.to_thread(_read, f"/v1/tracks/{track}")
        run = f"/v1/provenance/{(await q.job(followed))['public_id']}"
        for samples in (detail["spectrum"], detail["light_curve"]):
            assert len(samples) == 3
            assert {sample["provenance_url"] for sample in samples} == {run}
        assert {p["flux_method"] for p in detail["light_curve"]} == {"forced_track"}
        comparison = f"/v1/provenance/{(await q.job(found))['public_id']}"
        assert detail["residuals"] == [
            {
                "observation_id": detail["epochs"][1]["observation_id"],
                "artifact_id": str(artifact["public_id"]),
                "provenance_url": comparison,
                "position": {"ra_deg": 120.0, "dec_deg": 30.0},
                "peak_z": -7.5,
                "npix": 4,
                "flags": ["edge", "dipole"],
            }
        ]
        assert len(detail["epochs"]) == 3  # a residual is evidence, not an epoch
        runs = await asyncio.to_thread(_read, run, comparison)
        assert [len(item["artifacts"]) for item in runs] == [1, 2]

    queue(scenario)
