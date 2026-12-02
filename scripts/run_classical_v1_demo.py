"""Execute a reproducible SPHEREx Explorer Classical V1 end-to-end demonstration."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import uvicorn
from fastapi import HTTPException

from services.api.ingest_store import PostgresIngestSubmission
from services.api.job_status import PostgresJobStatus
from services.api.main import create_app
from services.api.observation_search import PostgresObservationSearch
from services.api.provenance import PostgresProvenance
from spherex_reduction import archive, ingest_worker
from spherex_reduction.direct_detection import detect_sources
from spherex_reduction.fits_reader import read_observation
from spherex_reduction.preprocessing import preprocess_image
from spherex_reduction.suitability import Capability, assess_pair, summarize_exposure


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_manifest_files(manifest_path: Path, data_dir: Path) -> list[tuple[dict, Path]]:
    """Load the demonstration manifest and verify local cached FITS SHA-256 checksums."""
    manifest = json.loads(manifest_path.read_text())
    verified: list[tuple[dict, Path]] = []
    for item in manifest["exposures"]:
        local_file = data_dir / item["filename"]
        if not local_file.is_file():
            raise FileNotFoundError(f"Missing cached FITS file: {local_file}")
        actual_sha = _sha256_file(local_file)
        if actual_sha != item["sha256"]:
            raise ValueError(
                f"SHA-256 mismatch for {local_file.name}: {actual_sha} != {item['sha256']}"
            )
        verified.append((item, local_file))
    return verified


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


async def _run_demo(
    dsn: str,
    manifest_path: Path,
    data_dir: Path,
    *,
    cleanup: bool,
) -> dict:
    import asyncpg

    exposures = verify_manifest_files(manifest_path, data_dir)
    primary_meta, primary_file = exposures[0]
    secondary_meta, secondary_file = exposures[1]
    demo_token = f"demo-{uuid4().hex}"
    pool = _PoolAdapter(dsn)

    setup_db = await asyncpg.connect(dsn)
    pg_version = await setup_db.fetchval("SHOW server_version")
    if not await setup_db.fetchval("SELECT band_id FROM spectral_band WHERE band_name = 'D2'"):
        await setup_db.execute(
            "INSERT INTO spectral_band (band_name, wavelength_min_um, wavelength_max_um) "
            "VALUES ('D2', 1.0, 2.0)"
        )
    # the worker claims any queued ingest job: retire ones left by earlier runs
    await setup_db.execute(
        "UPDATE comparison_job SET status = 'failed', reason_code = 'DEMO_ISOLATION', "
        "lease_token = NULL, lease_expires_at = NULL "
        "WHERE job_type = 'ingest' AND status IN ('queued', 'retrying', 'running')"
    )
    await setup_db.close()

    async def allow_ingest(_req, auth):
        if auth != f"Bearer {demo_token}":
            raise HTTPException(401, detail={"code": "AUTHENTICATION_REQUIRED"})

        async def _grant(_db, _job_id):
            return None

        return _grant

    async def allow_all(*_args):
        return None

    async def obs_scope(_auth):
        rows = await pool.fetch("SELECT public_id FROM observation")
        return {row["public_id"]: ["direct_detection"] for row in rows}

    app = create_app(
        probes={
            "postgresql": lambda: pool.fetchval("SELECT true"),
            "worker": lambda: asyncio.sleep(0, result=True),
        },
        submissions=PostgresIngestSubmission(pool.acquire, allow_ingest),
        job_status=PostgresJobStatus(pool, allow_all),
        observation_search=PostgresObservationSearch(pool, obs_scope),
        provenance=PostgresProvenance(pool, allow_all),
    )

    port = _find_free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"

    for _ in range(50):
        try:
            with httpx.Client(timeout=1.0) as client:
                r = client.get(f"{base_url}/v1/health")
                if r.status_code == 200:
                    break
        except httpx.HTTPError:
            time.sleep(0.1)

    orig_dl = ingest_worker.download_product
    url_to_file = {item["archive_url"]: (item, path) for item, path in exposures}

    def cached_download(url, destination, *, max_bytes, attempts=1):
        item, src_path = url_to_file[url]
        release, aid = archive.archive_product_identity(url)
        shutil.copyfile(src_path, destination)
        return archive.IngestManifest(
            archive_id=aid,
            data_release=release,
            local_path=destination,
            source_url=url,
            retrieved_at="2025-08-03T06:30:00+00:00",
            size_bytes=item["file_size_bytes"],
            sha256=item["sha256"],
        )

    ingest_worker.download_product = cached_download
    created_job_uuids: list[UUID] = []
    created_product_ids: list[str] = [primary_meta["product_id"]]

    try:
        headers = {"Authorization": f"Bearer {demo_token}"}
        with httpx.Client(base_url=base_url, timeout=10.0) as client:
            health_resp = client.get("/v1/health")
            assert health_resp.status_code == 200

            # 1. Submit authorized ingest request -> 202 + queued
            sub1 = client.post(
                "/v1/observations/ingest",
                json={"archive_url": primary_meta["archive_url"]},
                headers=headers,
            )
            assert sub1.status_code == 202
            job1_id = sub1.json()["job_id"]
            created_job_uuids.append(UUID(job1_id))
            queued1 = client.get(sub1.json()["status_url"]).json()
            assert queued1["state"] == "queued"

            # 2. Run PostgreSQL worker once (using verified local cache)
            with tempfile.TemporaryDirectory() as tmpdir:
                wdb = await asyncpg.connect(dsn)
                try:
                    assert (
                        await ingest_worker.run_once(
                            wdb, Path(tmpdir) / "store1", max_bytes=100_000_000
                        )
                        is True
                    )
                finally:
                    await wdb.close()

            done1 = client.get(f"/v1/jobs/{job1_id}").json()
            assert done1["state"] == "succeeded"
            obs1_uuid = done1["output_observation_ids"][0]

            # 3. Verify observation search + provenance
            obs_list = client.get("/v1/observations", params={"band": "D2"}).json()
            obs_match = [o for o in obs_list["observations"] if o["observation_id"] == obs1_uuid]
            assert len(obs_match) == 1
            prov1 = client.get(f"/v1/provenance/{job1_id}").json()
            assert prov1["inputs"][0]["sha256"] == primary_meta["sha256"]

            # 4. Repeat ingestion -> idempotent observation UUID
            sub2 = client.post(
                "/v1/observations/ingest",
                json={"archive_url": primary_meta["archive_url"]},
                headers=headers,
            )
            assert sub2.status_code == 202
            job2_id = sub2.json()["job_id"]
            created_job_uuids.append(UUID(job2_id))
            with tempfile.TemporaryDirectory() as tmpdir:
                wdb = await asyncpg.connect(dsn)
                try:
                    assert (
                        await ingest_worker.run_once(
                            wdb, Path(tmpdir) / "store2", max_bytes=100_000_000
                        )
                        is True
                    )
                finally:
                    await wdb.close()
            done2 = client.get(f"/v1/jobs/{job2_id}").json()
            assert done2["state"] == "succeeded"
            assert done2["output_observation_ids"] == [obs1_uuid]

            # 5. Verify unsupported A25 routes explicitly return 503
            comp_resp = client.post(
                "/v1/comparisons",
                json={
                    "inputs": [
                        {"observation_id": obs1_uuid, "order": 1},
                        {"observation_id": str(uuid4()), "order": 2},
                    ],
                    "algorithm_profile": "validated-v1",
                },
            )
            assert comp_resp.status_code == 503

        # 6. Scientific demonstration on the verified Ophelia pair
        suitability = assess_pair(
            summarize_exposure(primary_file), summarize_exposure(secondary_file)
        )
        diff_decision = next(
            d for d in suitability.decisions if d.capability == Capability.DIFFERENCE
        )
        obs_a = read_observation(primary_file)
        obs_b = read_observation(secondary_file)
        peaks_a = detect_sources(preprocess_image(obs_a), threshold=5.0)
        peaks_b = detect_sources(preprocess_image(obs_b), threshold=5.0)

        return {
            "git_revision": subprocess.check_output(
                ["git", "rev-parse", "--short", "HEAD"], text=True
            ).strip(),
            "postgres_version": pg_version,
            "schema_revision": "v2.2",
            "fits_source": "verified_local_cache",
            "ingest_workflow": {
                "health": health_resp.json(),
                "first_job_id": job1_id,
                "first_job_initial_state": queued1["state"],
                "first_job_final_state": done1["state"],
                "observation_uuid": obs1_uuid,
                "observation_summary": obs_match[0],
                "provenance_sha256": prov1["inputs"][0]["sha256"],
                "repeat_job_id": job2_id,
                "repeat_job_final_state": done2["state"],
                "repeat_observation_uuid": done2["output_observation_ids"][0],
                "idempotent_observation_uuid_match": done2["output_observation_ids"] == [obs1_uuid],
                "comparison_submission_status_without_a25": comp_resp.status_code,
            },
            "scientific_workflow": {
                "a1_difference_allowed": diff_decision.allowed,
                "a1_fallback_capability": (
                    suitability.fallback.value if suitability.fallback else None
                ),
                "a1_reasons": [r.value for r in diff_decision.reasons],
                "difference_significance_enabled": False,
                "direct_detection_peaks": {
                    primary_meta["archive_id"]: len(peaks_a),
                    secondary_meta["archive_id"]: len(peaks_b),
                },
            },
        }
    finally:
        ingest_worker.download_product = orig_dl
        server.should_exit = True
        thread.join(timeout=5)
        if cleanup:
            cdb = await asyncpg.connect(dsn)
            if created_job_uuids:
                await cdb.execute(
                    "DELETE FROM comparison_job WHERE public_id = ANY($1::uuid[])",
                    created_job_uuids,
                )
            await cdb.execute(
                "DELETE FROM observation WHERE archive_id = ANY($1::text[])",
                created_product_ids,
            )
            await cdb.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("docs/research/data/task-40-demo-manifest.json"),
    )
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("docs/research/data/task-40-demo-execution.json"),
    )
    parser.add_argument("--keep-rows", action="store_true")
    args = parser.parse_args()

    dsn = os.environ.get("SPHEREX_TEST_DATABASE_URL")
    if not dsn:
        raise SystemExit("Set SPHEREX_TEST_DATABASE_URL to a disposable PostgreSQL v2.2 database.")

    result = asyncio.run(_run_demo(dsn, args.manifest, args.data_dir, cleanup=not args.keep_rows))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(f"Wrote demonstration log to {args.output}")


if __name__ == "__main__":
    main()
