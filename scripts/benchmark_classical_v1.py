"""Reproducible bounded benchmark for SPHEREx Explorer Classical V1."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import platform
import resource
import statistics
import subprocess
import tempfile
import time
import tracemalloc
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from fastapi import HTTPException
from fastapi.testclient import TestClient

from services.api.candidate_store import PostgresCandidateRead
from services.api.ingest_store import PostgresIngestSubmission
from services.api.job_status import PostgresJobStatus
from services.api.main import create_app
from services.api.observation_search import PostgresObservationSearch
from services.api.provenance import PostgresProvenance
from services.api.source_science import PostgresSourceScience
from services.api.source_search import PostgresSourceSearch
from spherex_reduction import archive, ingest_worker
from spherex_reduction.direct_detection import detect_sources
from spherex_reduction.fits_reader import read_observation
from spherex_reduction.preprocessing import preprocess_image


def percentile(values: list[float], pct: float) -> float:
    """Compute nearest-rank percentile in [0, 100] for a non-empty list."""
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return ordered[idx]


def summarize_durations(values_ms: list[float]) -> dict[str, float | int]:
    """Summarize duration samples in milliseconds."""
    if not values_ms:
        return {"count": 0, "min_ms": 0.0, "median_ms": 0.0, "p95_ms": 0.0, "max_ms": 0.0}
    return {
        "count": len(values_ms),
        "min_ms": round(min(values_ms), 3),
        "median_ms": round(statistics.median(values_ms), 3),
        "p95_ms": round(percentile(values_ms, 95), 3),
        "max_ms": round(max(values_ms), 3),
    }


def summarize_api_endpoint(
    latencies_ms: list[float],
    failed: int,
    elapsed_s: float,
    req_bytes: list[int],
    resp_bytes: list[int],
) -> dict:
    """Summarize API endpoint latency, error rate, throughput, and payload sizes."""
    total = len(latencies_ms) + failed
    return {
        "requests": total,
        "succeeded": len(latencies_ms),
        "failed": failed,
        "error_rate": round(failed / total, 6) if total else 0.0,
        "min_ms": round(min(latencies_ms), 3) if latencies_ms else 0.0,
        "median_ms": round(statistics.median(latencies_ms), 3) if latencies_ms else 0.0,
        "p95_ms": round(percentile(latencies_ms, 95), 3),
        "p99_ms": round(percentile(latencies_ms, 99), 3),
        "throughput_rps": round(total / elapsed_s, 2) if elapsed_s > 0 else 0.0,
        "request_bytes_avg": round(statistics.mean(req_bytes), 1) if req_bytes else 0.0,
        "response_bytes_avg": round(statistics.mean(resp_bytes), 1) if resp_bytes else 0.0,
    }


def ru_maxrss_to_mb(raw_ru_maxrss: int, system_name: str) -> float:
    """Convert resource.getrusage().ru_maxrss to MiB (bytes on macOS, KiB on Linux)."""
    divisor = 1024**2 if system_name == "Darwin" else 1024
    return round(raw_ru_maxrss / divisor, 2)


def _peak_rss_mb() -> float:
    return ru_maxrss_to_mb(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, platform.system())


def _host_memory_gb() -> float | None:
    if platform.system() == "Darwin":
        out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip()
        return round(int(out) / (1024**3), 2)
    return None


def _git_revision() -> str:
    return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class _PoolAdapter:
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


def _synthetic_fits_payload() -> bytes:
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
    return buf.getvalue()


async def _run_worker_batch(
    dsn: str,
    *,
    n_workers: int,
    urls: list[str],
    payload: bytes,
    payload_sha: str,
) -> tuple[dict, list[int]]:
    import asyncpg

    setup = await asyncpg.connect(dsn)
    batch_ids: list[int] = []
    submit_ts_by_url: dict[str, list[float]] = {}
    for u in urls:
        jid = await setup.fetchval(
            "INSERT INTO comparison_job (job_type, status, parameters) "
            "VALUES ('ingest', 'queued', jsonb_build_object('archive_url', $1::text)) "
            "RETURNING job_id",
            u,
        )
        submit_ts = time.perf_counter()
        batch_ids.append(jid)
        submit_ts_by_url.setdefault(u, []).append(submit_ts)
    await setup.close()

    queue_lags_ms: list[float] = []
    proc_runtimes_ms: list[float] = []
    e2e_times_ms: list[float] = []
    orig_dl = ingest_worker.download_product
    claim_ts_by_dest: dict[Path, tuple[str, float]] = {}

    def dl_wrapper(u, destination, *, max_bytes, attempts=1):
        claim_ts = time.perf_counter()
        destination.write_bytes(payload)
        _, aid = archive.archive_product_identity(u)
        claim_ts_by_dest[destination] = (u, claim_ts)
        return archive.IngestManifest(
            archive_id=aid,
            data_release="dr1",
            local_path=destination,
            source_url=u,
            retrieved_at="2025-05-10T17:06:00+00:00",
            size_bytes=len(payload),
            sha256=payload_sha,
        )

    ingest_worker.download_product = dl_wrapper
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            conns = [await asyncpg.connect(dsn) for _ in range(n_workers)]

            async def drain(worker_idx: int, conn, root: Path = tmp_root):
                done = 0
                worker_dir = root / f"w{worker_idx}"
                while await ingest_worker.run_once(conn, worker_dir, max_bytes=1_000_000):
                    finish_ts = time.perf_counter()
                    matched = [p for p in list(claim_ts_by_dest) if worker_dir in p.parents]
                    for p in matched:
                        u, claim_ts = claim_ts_by_dest.pop(p)
                        sub_ts = submit_ts_by_url[u].pop(0)
                        queue_lags_ms.append((claim_ts - sub_ts) * 1000.0)
                        proc_runtimes_ms.append((finish_ts - claim_ts) * 1000.0)
                        e2e_times_ms.append((finish_ts - sub_ts) * 1000.0)
                    done += 1
                return done

            t_start = time.perf_counter()
            counts = await asyncio.gather(*(drain(i, c) for i, c in enumerate(conns)))
            elapsed = time.perf_counter() - t_start
            for c in conns:
                await c.close()
    finally:
        ingest_worker.download_product = orig_dl

    check = await asyncpg.connect(dsn)
    succeeded = await check.fetchval(
        "SELECT count(*) FROM comparison_job "
        "WHERE job_id = ANY($1::bigint[]) AND status = 'succeeded'",
        batch_ids,
    )
    await check.close()

    return (
        {
            "workers": n_workers,
            "jobs_queued": len(urls),
            "jobs_succeeded": succeeded,
            "jobs_failed": len(urls) - succeeded,
            "claims_per_worker": counts,
            "total_elapsed_s": round(elapsed, 4),
            "throughput_jobs_per_s": round(succeeded / elapsed, 2) if elapsed > 0 else 0.0,
            "queue_lag_ms": summarize_durations(queue_lags_ms),
            "processing_runtime_ms": summarize_durations(proc_runtimes_ms),
            "end_to_end_completion_ms": summarize_durations(e2e_times_ms),
        },
        batch_ids,
    )


async def _benchmark_api_and_workers(dsn: str, api_requests: int, worker_jobs: int) -> dict:
    import asyncpg

    tag = uuid4().hex
    archive_id = f"level2_{tag}"
    sha = hashlib.sha256(tag.encode()).hexdigest()
    url = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/{archive_id}.fits"
    token = f"bench-{tag}"

    db = await asyncpg.connect(dsn)
    pg_version = await db.fetchval("SHOW server_version")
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
        "INSERT INTO comparison_input (job_id, observation_id, plane_selector, input_order) "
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
        "INSERT INTO candidate_track (candidate_status, estimated_motion_ra, estimated_motion_dec) "
        "VALUES ('proposed', 1.5, -0.4) RETURNING track_id, public_id"
    )
    track_id, track_uuid = track_row["track_id"], track_row["public_id"]
    await db.execute(
        "INSERT INTO track_detection (track_id, detection_id, observation_id) VALUES ($1, $2, $3)",
        track_id,
        det_id,
        obs_id,
    )
    src_row = await db.fetchrow(
        "INSERT INTO source (ra_deg, dec_deg) VALUES (210.82, 54.32) RETURNING source_id, public_id"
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
    await db.close()

    payload = _synthetic_fits_payload()
    payload_sha = hashlib.sha256(payload).hexdigest()
    worker_job_ids: list[int] = []
    worker_archive_ids: list[str] = []
    worker_results: dict[str, dict] = {}

    api_heap_peak_bytes = worker_heap_peak_bytes = 0
    created_jobs: list[UUID] = []
    try:
        pool = _PoolAdapter(dsn)

        async def allow_ingest(_req, auth):
            if auth != f"Bearer {token}":
                raise HTTPException(401, detail={"code": "AUTHENTICATION_REQUIRED"})

            async def _grant(_db, _job_id):
                return None

            return _grant

        async def allow_true(*_args):
            return True

        async def obs_scope(_auth):
            return {obs_uuid: ["direct_detection"]}

        async def src_scope(_obs_id, _auth):
            return [src_uuid]

        async def cand_scope(_auth):
            return [track_uuid]

        app = create_app(
            probes={
                "postgresql": lambda: pool.fetchval("SELECT true"),
                "worker": lambda: asyncio.sleep(0, result=True),
            },
            submissions=PostgresIngestSubmission(pool.acquire, allow_ingest),
            job_status=PostgresJobStatus(pool, allow_true),
            observation_search=PostgresObservationSearch(pool, obs_scope),
            source_search=PostgresSourceSearch(pool, src_scope),
            provenance=PostgresProvenance(pool, allow_true),
            candidates=PostgresCandidateRead(pool, cand_scope, allow_true),
            source_science=PostgresSourceScience(pool, allow_true),
        )

        api_results: dict[str, dict] = {}
        client = TestClient(app)

        tracemalloc.start()
        tracemalloc.reset_peak()

        def bench_get(name: str, path: str, params: dict | None = None):
            latencies: list[float] = []
            resp_sizes: list[int] = []
            failed = 0
            t0 = time.perf_counter()
            for _ in range(api_requests):
                s = time.perf_counter()
                resp = client.get(path, params=params)
                dt = (time.perf_counter() - s) * 1000.0
                if resp.status_code == 200:
                    latencies.append(dt)
                    resp_sizes.append(len(resp.content))
                else:
                    failed += 1
            api_results[name] = summarize_api_endpoint(
                latencies, failed, time.perf_counter() - t0, [0] * len(latencies), resp_sizes
            )

        bench_get("GET /v1/health", "/v1/health")
        bench_get("GET /v1/observations", "/v1/observations", {"band": "D2"})
        bench_get("GET /v1/sources", "/v1/sources")
        bench_get("GET /v1/jobs/{job_id}", f"/v1/jobs/{comp_job_uuid}")
        bench_get("GET /v1/candidates", "/v1/candidates")
        bench_get("GET /v1/tracks/{track_id}", f"/v1/tracks/{track_uuid}")
        bench_get("GET /v1/sources/{id}/spectrum", f"/v1/sources/{src_uuid}/spectrum")
        bench_get("GET /v1/sources/{id}/lightcurve", f"/v1/sources/{src_uuid}/lightcurve")
        bench_get("GET /v1/provenance/{run_id}", f"/v1/provenance/{comp_job_uuid}")

        latencies_post: list[float] = []
        req_sizes_post: list[int] = []
        resp_sizes_post: list[int] = []
        failed_post = 0
        post_body = json.dumps({"archive_url": url}).encode()
        t0_post = time.perf_counter()
        for _ in range(api_requests):
            s = time.perf_counter()
            resp = client.post(
                "/v1/observations/ingest",
                json={"archive_url": url},
                headers={"Authorization": f"Bearer {token}"},
            )
            dt = (time.perf_counter() - s) * 1000.0
            if resp.status_code == 202:
                latencies_post.append(dt)
                req_sizes_post.append(len(post_body))
                resp_sizes_post.append(len(resp.content))
                created_jobs.append(UUID(resp.json()["job_id"]))
            else:
                failed_post += 1
        api_results["POST /v1/observations/ingest"] = summarize_api_endpoint(
            latencies_post,
            failed_post,
            time.perf_counter() - t0_post,
            req_sizes_post,
            resp_sizes_post,
        )
        _, api_heap_peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        if created_jobs:
            cleanup_api = await asyncpg.connect(dsn)
            await cleanup_api.execute(
                "DELETE FROM comparison_job WHERE public_id = ANY($1::uuid[])", created_jobs
            )
            await cleanup_api.close()
            created_jobs.clear()

        tracemalloc.start()
        tracemalloc.reset_peak()
        for n_workers in (1, 3):
            urls = []
            for idx in range(worker_jobs):
                aid = f"level2_{tag}_u{n_workers}_{idx}"
                worker_archive_ids.append(aid)
                urls.append(f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/{aid}.fits")
            res, jids = await _run_worker_batch(
                dsn, n_workers=n_workers, urls=urls, payload=payload, payload_sha=payload_sha
            )
            worker_job_ids.extend(jids)
            worker_results[f"unique_cached_workers_{n_workers}"] = res

        shared_aid = f"level2_{tag}_shared"
        worker_archive_ids.append(shared_aid)
        shared_url = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/{shared_aid}.fits"
        res_rep, jids_rep = await _run_worker_batch(
            dsn,
            n_workers=3,
            urls=[shared_url] * worker_jobs,
            payload=payload,
            payload_sha=payload_sha,
        )
        worker_job_ids.extend(jids_rep)
        worker_results["repeated_idempotent_workers_3"] = res_rep
    finally:
        # every seeded or created row goes, whichever stage failed
        if tracemalloc.is_tracing():
            _, worker_heap_peak_bytes = tracemalloc.get_traced_memory()
            tracemalloc.stop()
        clean = await asyncpg.connect(dsn)
        if worker_job_ids:
            await clean.execute(
                "DELETE FROM comparison_job WHERE job_id = ANY($1::bigint[])", worker_job_ids
            )
        if worker_archive_ids:
            await clean.execute(
                "DELETE FROM observation WHERE archive_id = ANY($1::text[])", worker_archive_ids
            )
        if created_jobs:
            await clean.execute(
                "DELETE FROM comparison_job WHERE public_id = ANY($1::uuid[])", created_jobs
            )
        await clean.execute("DELETE FROM source_measurement WHERE source_id = $1", src_id)
        await clean.execute("DELETE FROM source WHERE source_id = $1", src_id)
        await clean.execute("DELETE FROM candidate_track WHERE track_id = $1", track_id)
        await clean.execute("DELETE FROM comparison_job WHERE job_id = $1", comp_job_id)
        await clean.execute("DELETE FROM observation WHERE observation_id = $1", obs_id)
        await clean.close()

    return {
        "postgres_version": pg_version,
        "cached_payload_bytes": len(payload),
        "cached_payload_sha256": payload_sha,
        "api": api_results,
        "workers": worker_results,
        "memory_heap_peaks_mb": {
            "api_python_heap_peak_mb": round(api_heap_peak_bytes / (1024**2), 2),
            "worker_python_heap_peak_mb": round(worker_heap_peak_bytes / (1024**2), 2),
        },
    }


def _benchmark_science(fits_path: Path) -> dict:
    tracemalloc.start()
    tracemalloc.reset_peak()

    t0 = time.perf_counter()
    obs = read_observation(fits_path)
    t_load = time.perf_counter() - t0

    t1 = time.perf_counter()
    pre = preprocess_image(obs)
    t_pre = time.perf_counter() - t1

    t2 = time.perf_counter()
    peaks = detect_sources(pre, threshold=5.0)
    t_det = time.perf_counter() - t2

    _, science_heap_peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    return {
        "fits_file": fits_path.name,
        "archive_id": str(obs.science_header.get("OBSID", "")),
        "sha256": _sha256_file(fits_path),
        "file_size_bytes": fits_path.stat().st_size,
        "shape": list(obs.science.shape),
        "load_s": round(t_load, 4),
        "preprocess_s": round(t_pre, 4),
        "detect_sources_s": round(t_det, 4),
        "detected_peaks": len(peaks),
        "science_python_heap_peak_mb": round(science_heap_peak_bytes / (1024**2), 2),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-requests", type=int, default=50)
    parser.add_argument("--worker-jobs", type=int, default=12)
    parser.add_argument("--fits", type=Path, default=None)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    dsn = os.environ.get("SPHEREX_TEST_DATABASE_URL")
    if not dsn:
        raise SystemExit("Set SPHEREX_TEST_DATABASE_URL to a disposable PostgreSQL v2.2 database.")

    db_bench = asyncio.run(_benchmark_api_and_workers(dsn, args.api_requests, args.worker_jobs))
    science_bench = _benchmark_science(args.fits) if args.fits else None

    heap_peaks = dict(db_bench["memory_heap_peaks_mb"])
    if science_bench is not None:
        heap_peaks["science_python_heap_peak_mb"] = science_bench["science_python_heap_peak_mb"]

    report = {
        "environment": {
            "os": platform.platform(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
            "memory_gb": _host_memory_gb(),
            "python": platform.python_version(),
            "postgres_version": db_bench["postgres_version"],
            "schema_revision": "v2.2",
            "git_revision": _git_revision(),
            "benchmark_process_peak_rss_mb": _peak_rss_mb(),
            "rss_measurement_scope": (
                "Single combined benchmark Python process ru_maxrss "
                "(macOS bytes converted to MiB); excludes separate PostgreSQL server process."
            ),
        },
        "methodology": {
            "api_transport": "in_process_asgi_testclient",
            "api_concurrency": 1,
            "api_db_connection_mode": "per_query_asyncpg_connect",
            "worker_concurrency_mode": "asyncio_coroutines_with_separate_connections",
            "worker_network_download_excluded": True,
            "cached_payload_bytes": db_bench["cached_payload_bytes"],
            "cached_payload_sha256": db_bench["cached_payload_sha256"],
        },
        "workload": {
            "api_requests_per_endpoint": args.api_requests,
            "worker_jobs_per_run": args.worker_jobs,
            "repetitions": 1,
        },
        "memory_python_heap_peaks_mb": heap_peaks,
        "api": db_bench["api"],
        "workers": db_bench["workers"],
        "science": science_bench,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Wrote benchmark report to {args.output}")


if __name__ == "__main__":
    main()
