"""PostgreSQL integration tests for Task 31 ingest worker lifecycle."""

import asyncio
import hashlib
import os
import threading
import time
from io import BytesIO
from urllib.error import HTTPError, URLError
from uuid import uuid4

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from spherex_reduction import archive, ingest_worker


def _require_db_url() -> str:
    dsn = os.environ.get("SPHEREX_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("set SPHEREX_TEST_DATABASE_URL to a disposable PostgreSQL v2.2 database")
    return dsn


def _build_fits_payload(*, detector: int | None = 2, valid_header: bool = True) -> bytes:
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [120.0, 30.0]
    wcs.wcs.crpix = [3.0, 2.0]
    wcs.wcs.cdelt = [-0.002, 0.002]
    header = wcs.to_header()
    if valid_header:
        header["DATE-AVG"] = "2025-08-03T06:28:00"
        header["TIMESYS"] = "UTC"
    if detector is not None:
        header["DETECTOR"] = detector
    buf = BytesIO()
    fits.HDUList(
        [
            fits.PrimaryHDU(),
            fits.ImageHDU(np.ones((3, 5), dtype=np.float32), header=header, name="IMAGE"),
        ]
    ).writeto(buf)
    return buf.getvalue()


def _fake_downloader(payload_by_url: dict[str, bytes | Exception]):
    def _download(url, destination, *, max_bytes, attempts=1):
        entry = payload_by_url[url]
        if isinstance(entry, Exception):
            raise entry
        destination.write_bytes(entry)
        _, archive_id = archive.archive_product_identity(url)
        return archive.IngestManifest(
            archive_id=archive_id,
            source_url=url,
            local_path=destination,
            sha256=hashlib.sha256(entry).hexdigest(),
            size_bytes=len(entry),
            retrieved_at="2025-08-03T06:30:00+00:00",
            data_release="dr1",
        )

    return _download


async def _ensure_band(db, band_name: str = "D2") -> int:
    band_id = await db.fetchval("SELECT band_id FROM spectral_band WHERE band_name = $1", band_name)
    if band_id is None:
        band_id = await db.fetchval(
            """
            INSERT INTO spectral_band (band_name, wavelength_min_um, wavelength_max_um)
            VALUES ($1, 1.0, 2.0)
            RETURNING band_id
            """,
            band_name,
        )
    return band_id


async def _insert_ingest_job(
    db, archive_url: str, *, status: str = "queued", attempt_count: int = 0
) -> int:
    return await db.fetchval(
        """
        INSERT INTO comparison_job (job_type, status, parameters, attempt_count)
        VALUES ('ingest', $1, jsonb_build_object('archive_url', $2::text), $3)
        RETURNING job_id
        """,
        status,
        archive_url,
        attempt_count,
    )


async def _isolate_queue(db) -> None:
    """Retire ingest jobs left by other runs: the worker claims any ingest job."""
    await db.execute(
        "UPDATE comparison_job SET status = 'failed', reason_code = 'TEST_ISOLATION', "
        "lease_token = NULL, lease_expires_at = NULL "
        "WHERE job_type = 'ingest' AND status IN ('queued', 'retrying', 'running')"
    )


def _downloads(root) -> list:
    return sorted(p.name for p in root.rglob("*.fits"))


async def _cleanup(db, job_ids: list[int], archive_ids: list[str]) -> None:
    if job_ids:
        await db.execute("DELETE FROM comparison_job WHERE job_id = ANY($1::bigint[])", job_ids)
    if archive_ids:
        await db.execute("DELETE FROM observation WHERE archive_id = ANY($1::text[])", archive_ids)


def test_concurrent_claims_and_empty_queue(monkeypatch, tmp_path):
    dsn = _require_db_url()
    import asyncpg

    tag = uuid4().hex
    url_a = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_{tag}_a.fits"
    url_b = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_{tag}_b.fits"
    aid_a = f"level2_{tag}_a"
    aid_b = f"level2_{tag}_b"
    payload = _build_fits_payload(detector=2)
    monkeypatch.setattr(
        ingest_worker,
        "download_product",
        _fake_downloader({url_a: payload, url_b: payload}),
    )

    async def scenario():
        setup_db = await asyncpg.connect(dsn)
        job_ids: list[int] = []
        try:
            await _ensure_band(setup_db, "D2")
            await _isolate_queue(setup_db)
            # Test 1: two workers compete for a single queued job.
            j1 = await _insert_ingest_job(setup_db, url_a)
            # Non-ingest job must never be claimed by ingest_worker.
            j_comp = await setup_db.fetchval(
                "INSERT INTO comparison_job (job_type, status, parameters) "
                "VALUES ('comparison', 'queued', '{}'::jsonb) RETURNING job_id"
            )
            job_ids.extend([j1, j_comp])

            w1 = await asyncpg.connect(dsn)
            w2 = await asyncpg.connect(dsn)
            try:
                r1, r2 = await asyncio.gather(
                    ingest_worker.run_once(w1, tmp_path / "w1", max_bytes=1_000_000),
                    ingest_worker.run_once(w2, tmp_path / "w2", max_bytes=1_000_000),
                )
                assert sorted([r1, r2]) == [False, True]
                row = await setup_db.fetchrow(
                    "SELECT status, attempt_count, lease_token "
                    "FROM comparison_job WHERE job_id = $1",
                    j1,
                )
                assert row["status"] == "succeeded"
                assert row["attempt_count"] == 1
                assert row["lease_token"] is None
                # Non-ingest job untouched.
                assert (
                    await setup_db.fetchval(
                        "SELECT status FROM comparison_job WHERE job_id = $1", j_comp
                    )
                    == "queued"
                )

                # Test 2: 3 workers claim 4 queued jobs (including duplicate url_a).
                j2 = await _insert_ingest_job(setup_db, url_a)
                j3 = await _insert_ingest_job(setup_db, url_b)
                j4 = await _insert_ingest_job(setup_db, url_b)
                j5 = await _insert_ingest_job(setup_db, url_a)
                job_ids.extend([j2, j3, j4, j5])

                w3 = await asyncpg.connect(dsn)
                try:
                    batch1 = await asyncio.gather(
                        ingest_worker.run_once(w1, tmp_path / "b1_1", max_bytes=1_000_000),
                        ingest_worker.run_once(w2, tmp_path / "b1_2", max_bytes=1_000_000),
                        ingest_worker.run_once(w3, tmp_path / "b1_3", max_bytes=1_000_000),
                    )
                    assert batch1 == [True, True, True]
                    batch2 = await asyncio.gather(
                        ingest_worker.run_once(w1, tmp_path / "b2_1", max_bytes=1_000_000),
                        ingest_worker.run_once(w2, tmp_path / "b2_2", max_bytes=1_000_000),
                        ingest_worker.run_once(w3, tmp_path / "b2_3", max_bytes=1_000_000),
                    )
                    assert sorted(batch2) == [False, False, True]
                    # Queue is now empty.
                    assert (
                        await ingest_worker.run_once(w1, tmp_path / "empty", max_bytes=1_000_000)
                        is False
                    )
                finally:
                    await w3.close()

                statuses = await setup_db.fetch(
                    "SELECT status FROM comparison_job WHERE job_id = ANY($1::bigint[])",
                    [j2, j3, j4, j5],
                )
                assert [r["status"] for r in statuses] == ["succeeded"] * 4
                obs_count_a = await setup_db.fetchval(
                    "SELECT count(*) FROM observation WHERE archive_id = $1", aid_a
                )
                obs_count_b = await setup_db.fetchval(
                    "SELECT count(*) FROM observation WHERE archive_id = $1", aid_b
                )
                assert obs_count_a == 1
                assert obs_count_b == 1
                # one kept file per stored observation; duplicates' downloads are removed
                assert _downloads(tmp_path) == [f"{aid_a}.fits", f"{aid_b}.fits"]
            finally:
                await w1.close()
                await w2.close()
        finally:
            await _cleanup(setup_db, job_ids, [aid_a, aid_b])
            await setup_db.close()

    asyncio.run(scenario())


def test_lease_expiration_reclaim_and_stale_worker_fencing(monkeypatch, tmp_path):
    dsn = _require_db_url()
    import asyncpg

    tag = uuid4().hex
    url = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_{tag}.fits"
    aid = f"level2_{tag}"
    payload = _build_fits_payload(detector=2)

    entered_download = threading.Event()
    release_stale_worker = threading.Event()

    def slow_or_fast_download(u, destination, *, max_bytes, attempts=1):
        destination.write_bytes(payload)
        if destination.parent.parent.name == "stale":
            entered_download.set()
            assert release_stale_worker.wait(timeout=10)
        _, archive_id = archive.archive_product_identity(u)
        return archive.IngestManifest(
            archive_id=archive_id,
            source_url=u,
            local_path=destination,
            sha256=hashlib.sha256(payload).hexdigest(),
            size_bytes=len(payload),
            retrieved_at="2025-08-03T06:30:00+00:00",
            data_release="dr1",
        )

    monkeypatch.setattr(ingest_worker, "download_product", slow_or_fast_download)

    async def scenario():
        setup_db = await asyncpg.connect(dsn)
        job_ids: list[int] = []
        try:
            await _ensure_band(setup_db, "D2")
            await _isolate_queue(setup_db)
            j1 = await _insert_ingest_job(setup_db, url)
            job_ids.append(j1)

            w_stale = await asyncpg.connect(dsn)
            w_fresh = await asyncpg.connect(dsn)
            try:
                stale_task = asyncio.create_task(
                    ingest_worker.run_once(
                        w_stale,
                        tmp_path / "stale",
                        max_bytes=1_000_000,
                        lease_seconds=0.15,
                        heartbeat_interval=10.0,
                    )
                )
                while not entered_download.is_set():
                    await asyncio.sleep(0.02)

                # While lease is active, another worker must NOT reclaim the job.
                assert (
                    await ingest_worker.run_once(
                        w_fresh, tmp_path / "fresh_early", max_bytes=1_000_000
                    )
                    is False
                )

                # Wait for stale worker's 0.15s lease to expire, then reclaim and succeed.
                await asyncio.sleep(0.25)
                assert (
                    await ingest_worker.run_once(
                        w_fresh, tmp_path / "fresh_reclaim", max_bytes=1_000_000
                    )
                    is True
                )
                row_after_reclaim = await setup_db.fetchrow(
                    "SELECT status, attempt_count, lease_token "
                    "FROM comparison_job WHERE job_id = $1",
                    j1,
                )
                assert row_after_reclaim["status"] == "succeeded"
                assert row_after_reclaim["attempt_count"] == 2
                assert row_after_reclaim["lease_token"] is None

                # Release the stale worker; its publication must be fenced (no duplicate input/obs).
                release_stale_worker.set()
                await stale_task

                inputs = await setup_db.fetchval(
                    "SELECT count(*) FROM comparison_input WHERE job_id = $1", j1
                )
                obs = await setup_db.fetchval(
                    "SELECT count(*) FROM observation WHERE archive_id = $1", aid
                )
                assert inputs == 1
                assert obs == 1
                row = await setup_db.fetchrow(
                    "SELECT status, lease_token FROM comparison_job WHERE job_id = $1", j1
                )
                assert (row["status"], row["lease_token"]) == ("succeeded", None)
                assert not any((tmp_path / "stale").rglob("*.fits"))  # fenced: removed
            finally:
                await w_stale.close()
                await w_fresh.close()
        finally:
            await _cleanup(setup_db, job_ids, [aid])
            await setup_db.close()

    asyncio.run(scenario())


def test_heartbeat_renews_active_lease_and_rejects_stale_owner(monkeypatch, tmp_path):
    dsn = _require_db_url()
    import asyncpg

    tag = uuid4().hex
    url = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_{tag}.fits"
    aid = f"level2_{tag}"
    payload = _build_fits_payload(detector=2)

    def slow_healthy_download(u, destination, *, max_bytes, attempts=1):
        time.sleep(0.35)
        destination.write_bytes(payload)
        _, archive_id = archive.archive_product_identity(u)
        return archive.IngestManifest(
            archive_id=archive_id,
            source_url=u,
            local_path=destination,
            sha256=hashlib.sha256(payload).hexdigest(),
            size_bytes=len(payload),
            retrieved_at="2025-08-03T06:30:00+00:00",
            data_release="dr1",
        )

    monkeypatch.setattr(ingest_worker, "download_product", slow_healthy_download)

    async def scenario():
        setup_db = await asyncpg.connect(dsn)
        job_ids: list[int] = []
        try:
            await _ensure_band(setup_db, "D2")
            await _isolate_queue(setup_db)
            # Direct renew_lease checks: active owner succeeds, wrong token fails, expired fails.
            j_direct = await _insert_ingest_job(setup_db, url)
            job_ids.append(j_direct)
            claimed = await setup_db.fetchrow(ingest_worker._CLAIM, 5.0)
            assert claimed["job_id"] == j_direct
            assert await ingest_worker.renew_lease(
                setup_db, j_direct, claimed["lease_token"], lease_seconds=5.0
            )
            assert not await ingest_worker.renew_lease(
                setup_db, j_direct, uuid4(), lease_seconds=5.0
            )
            await setup_db.execute(
                "UPDATE comparison_job "
                "SET lease_expires_at = clock_timestamp() - interval '1 second' "
                "WHERE job_id = $1",
                j_direct,
            )
            assert not await ingest_worker.renew_lease(
                setup_db, j_direct, claimed["lease_token"], lease_seconds=5.0
            )
            await setup_db.execute(
                "UPDATE comparison_job SET status = 'failed', reason_code = 'CLEANUP', "
                "lease_token = NULL, lease_expires_at = NULL WHERE job_id = $1",
                j_direct,
            )

            # Long-running download (0.35s) with 0.25s lease and 0.08s heartbeat must succeed.
            j_hb = await _insert_ingest_job(setup_db, url)
            job_ids.append(j_hb)
            worker_db = await asyncpg.connect(dsn)
            try:
                ok = await ingest_worker.run_once(
                    worker_db,
                    tmp_path / "hb",
                    max_bytes=1_000_000,
                    lease_seconds=0.25,
                    heartbeat_interval=0.08,
                )
                assert ok is True
                status = await setup_db.fetchval(
                    "SELECT status FROM comparison_job WHERE job_id = $1", j_hb
                )
                assert status == "succeeded"
            finally:
                await worker_db.close()
        finally:
            await _cleanup(setup_db, job_ids, [aid])
            await setup_db.close()

    asyncio.run(scenario())


def test_retry_error_classification_and_atomic_publication(monkeypatch, tmp_path):
    dsn = _require_db_url()
    import asyncpg

    tag = uuid4().hex
    url_ok = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_{tag}_ok.fits"
    url_404 = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_{tag}_404.fits"
    url_corrupt = (
        f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_{tag}_corrupt.fits"
    )
    url_noband = (
        f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_{tag}_noband.fits"
    )
    aid_ok = f"level2_{tag}_ok"
    aid_noband = f"level2_{tag}_noband"

    good_payload = _build_fits_payload(detector=2)
    missing_band_payload = _build_fits_payload(detector=99)

    responses: dict[str, bytes | Exception] = {
        url_ok: URLError("temporary network outage"),
        url_404: HTTPError(url_404, 404, "Not Found", {}, None),
        url_corrupt: b"not a fits file",
        url_noband: missing_band_payload,
    }
    monkeypatch.setattr(ingest_worker, "download_product", _fake_downloader(responses))

    async def scenario():
        setup_db = await asyncpg.connect(dsn)
        job_ids: list[int] = []
        try:
            await _ensure_band(setup_db, "D2")
            await _isolate_queue(setup_db)
            # 1. Retryable error -> retrying -> retrying -> failed (attempt 3).
            j_retry = await _insert_ingest_job(setup_db, url_ok)
            job_ids.append(j_retry)
            for expected_status in ("retrying", "retrying", "failed"):
                assert await ingest_worker.run_once(setup_db, tmp_path, max_bytes=1_000_000) is True
                row = await setup_db.fetchrow(
                    "SELECT status, reason_code FROM comparison_job WHERE job_id = $1", j_retry
                )
                assert row["status"] == expected_status
                assert row["reason_code"] == "ARCHIVE_UNAVAILABLE"

            # 2. Permanent 404 -> rejected.
            j_404 = await _insert_ingest_job(setup_db, url_404)
            job_ids.append(j_404)
            assert await ingest_worker.run_once(setup_db, tmp_path, max_bytes=1_000_000) is True
            row = await setup_db.fetchrow(
                "SELECT status, reason_code FROM comparison_job WHERE job_id = $1", j_404
            )
            assert (row["status"], row["reason_code"]) == ("rejected", "ARCHIVE_PRODUCT_NOT_FOUND")

            # 3. Corrupt FITS -> rejected.
            j_corrupt = await _insert_ingest_job(setup_db, url_corrupt)
            job_ids.append(j_corrupt)
            assert await ingest_worker.run_once(setup_db, tmp_path, max_bytes=1_000_000) is True
            row = await setup_db.fetchrow(
                "SELECT status, reason_code FROM comparison_job WHERE job_id = $1", j_corrupt
            )
            assert (row["status"], row["reason_code"]) == ("rejected", "NOT_A_FITS_PRODUCT")

            # 4. Missing spectral_band row -> failed (DETECTOR_BAND_NOT_CONFIGURED).
            j_noband = await _insert_ingest_job(setup_db, url_noband)
            job_ids.append(j_noband)
            assert await ingest_worker.run_once(setup_db, tmp_path, max_bytes=1_000_000) is True
            row = await setup_db.fetchrow(
                "SELECT status, reason_code FROM comparison_job WHERE job_id = $1", j_noband
            )
            assert (row["status"], row["reason_code"]) == ("failed", "DETECTOR_BAND_NOT_CONFIGURED")

            # 5. Atomic publication rollback: simulate failure during save_footprint.
            responses[url_ok] = good_payload
            j_atomic = await _insert_ingest_job(setup_db, url_ok)
            job_ids.append(j_atomic)
            with monkeypatch.context() as patch:
                patch.setattr(
                    "spherex_reduction.ingest.save_footprint",
                    lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")),
                )
                with pytest.raises(RuntimeError, match="boom"):
                    await ingest_worker.run_once(
                        setup_db, tmp_path, max_bytes=1_000_000, lease_seconds=0.05
                    )
            assert (
                await setup_db.fetchval(
                    "SELECT count(*) FROM observation WHERE archive_id = $1", aid_ok
                )
                == 0
            )
            assert (
                await setup_db.fetchval(
                    "SELECT count(*) FROM comparison_input WHERE job_id = $1", j_atomic
                )
                == 0
            )
            # Reclaim after lease expiry succeeds cleanly without orphaned rows.
            await asyncio.sleep(0.1)
            assert await ingest_worker.run_once(setup_db, tmp_path, max_bytes=1_000_000) is True
            assert (
                await setup_db.fetchval(
                    "SELECT status FROM comparison_job WHERE job_id = $1", j_atomic
                )
                == "succeeded"
            )
            assert (
                await setup_db.fetchval(
                    "SELECT count(*) FROM observation WHERE archive_id = $1", aid_ok
                )
                == 1
            )
        finally:
            await _cleanup(setup_db, job_ids, [aid_ok, aid_noband])
            await setup_db.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "code,expected",
    [
        (503, ("retrying", "ARCHIVE_UNAVAILABLE")),
        (429, ("retrying", "ARCHIVE_UNAVAILABLE")),
        (403, ("rejected", "ARCHIVE_REQUEST_REJECTED")),
    ],
)
def test_http_error_codes_are_classified(monkeypatch, tmp_path, code, expected):
    dsn = _require_db_url()
    import asyncpg

    url = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_{uuid4().hex}.fits"
    error = HTTPError(url, code, "fixture", {}, None)
    monkeypatch.setattr(ingest_worker, "download_product", _fake_downloader({url: error}))

    async def scenario():
        db = await asyncpg.connect(dsn)
        try:
            await _isolate_queue(db)
            job = await _insert_ingest_job(db, url)
            try:
                assert await ingest_worker.run_once(db, tmp_path, max_bytes=1_000_000)
                row = await db.fetchrow(
                    "SELECT status, reason_code FROM comparison_job WHERE job_id = $1", job
                )
                assert (row["status"], row["reason_code"]) == expected
                assert _downloads(tmp_path) == []
            finally:
                await _cleanup(db, [job], [])
        finally:
            await db.close()

    asyncio.run(scenario())


def test_a_job_whose_worker_keeps_dying_fails_with_the_attempt_limit(tmp_path):
    dsn = _require_db_url()
    import asyncpg

    url = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_{uuid4().hex}.fits"

    async def scenario():
        db = await asyncpg.connect(dsn)
        try:
            await _isolate_queue(db)
            # three earlier attempts, the last one's worker died holding the lease
            job = await db.fetchval(
                """
                INSERT INTO comparison_job (job_type, status, parameters, attempt_count,
                                            lease_token, lease_expires_at)
                VALUES ('ingest', 'running', jsonb_build_object('archive_url', $1::text), 3,
                        gen_random_uuid(), clock_timestamp() - interval '1 second')
                RETURNING job_id
                """,
                url,
            )
            try:
                assert await ingest_worker.run_once(db, tmp_path, max_bytes=1_000_000)
                row = await db.fetchrow(
                    "SELECT status, reason_code, lease_token FROM comparison_job WHERE job_id = $1",
                    job,
                )
                assert tuple(row) == ("failed", "ATTEMPT_LIMIT", None)
            finally:
                await _cleanup(db, [job], [])
        finally:
            await db.close()

    asyncio.run(scenario())


def test_the_poll_loop_survives_an_unexpected_error(monkeypatch, tmp_path):
    dsn = _require_db_url()
    import asyncpg

    url = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/level2_{uuid4().hex}.fits"

    def broken_download(*_args, **_kwargs):
        raise KeyError("an error the worker does not classify")

    monkeypatch.setattr(ingest_worker, "download_product", broken_download)

    async def scenario():
        db = await asyncpg.connect(dsn)
        try:
            await _isolate_queue(db)
            job = await _insert_ingest_job(db, url)
            try:
                await ingest_worker.poll(dsn, tmp_path, max_bytes=1_000_000, once=True)
                row = await db.fetchrow(
                    "SELECT status, attempt_count FROM comparison_job WHERE job_id = $1", job
                )
                # still leased: claimed again when the lease expires
                assert tuple(row) == ("running", 1)
                assert _downloads(tmp_path) == []
            finally:
                await _cleanup(db, [job], [])
        finally:
            await db.close()

    asyncio.run(scenario())


def test_the_api_can_see_a_connected_worker():
    dsn = _require_db_url()
    import asyncpg

    async def scenario():
        observer = await asyncpg.connect(dsn)
        try:
            before = await ingest_worker.worker_connected(observer)
            worker = await asyncpg.connect(
                dsn, server_settings={"application_name": ingest_worker.WORKER_APPLICATION_NAME}
            )
            try:
                during = await ingest_worker.worker_connected(observer)
            finally:
                await worker.close()
            return before, during
        finally:
            await observer.close()

    before, during = asyncio.run(scenario())
    assert during is True
    assert before is False  # no worker connected in the test database beforehand
