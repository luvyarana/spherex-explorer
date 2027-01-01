"""The demo script drives the deployed API and all three real workers."""

import asyncio
import hashlib
import os
import shutil
from pathlib import Path
from uuid import uuid4

import asyncpg
import httpx
import pytest
from astropy.io import fits
from conftest import DSN
from fastapi.testclient import TestClient

from scripts import run_pipeline_demo
from scripts.run_pipeline_demo import DemoFailed, run_demo, summary
from services.api.production import build_app
from spherex_reduction import archive, comparison_worker, ingest_worker, measurement_worker
from spherex_reduction.job_queue import WORKER_NAMES

ARCHIVE = "https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2"
CENTRE = {"ra_deg": 120.0, "dec_deg": 30.0}


@pytest.fixture
def deployment(queue, moving_field, tmp_path, monkeypatch):
    """Three images on a stand-in archive, the production API and a step that runs the workers."""
    dsn = os.environ[DSN]
    files, exposures = {}, []
    for item in moving_field():
        fits.setval(item.path, "DETECTOR", value=2, extname="IMAGE")
        product = f"level2_{uuid4().hex}"
        url = f"{ARCHIVE}/{product}.fits"
        digest = hashlib.sha256(item.path.read_bytes()).hexdigest()
        files[url] = item.path
        exposures.append({"archive_url": url, "product_id": product, "sha256": digest})

    def from_disk(url, destination, *, max_bytes):
        shutil.copyfile(files[url], destination)
        release, archive_id = archive.archive_product_identity(url)
        content = Path(destination).read_bytes()
        return archive.IngestManifest(
            archive_id, release, destination, url, "2025-08-05T00:00:00+00:00",
            len(content), hashlib.sha256(content).hexdigest(),
        )  # fmt: skip

    monkeypatch.setattr(ingest_worker, "download_product", from_disk)
    token = uuid4().hex
    app = build_app(
        {
            "SPHEREX_DATABASE_URL": dsn,
            "SPHEREX_INGEST_TOKENS": hashlib.sha256(token.encode()).hexdigest(),
        }
    )

    def run(use):
        async def scenario(q):
            await q.db.execute(
                "UPDATE comparison_job SET status = 'failed', reason_code = 'TEST_ISOLATION', "
                "lease_token = NULL, lease_expires_at = NULL WHERE job_type = 'ingest' "
                "AND status IN ('queued', 'retrying', 'running')"
            )
            before = await q.db.fetchval("SELECT coalesce(max(job_id), 0) FROM comparison_job")
            loop = asyncio.get_running_loop()

            async def work():
                await ingest_worker.run_once(q.db, tmp_path / "fits", max_bytes=10_000_000)
                await comparison_worker.run_once(q.db, tmp_path / "runs")
                await measurement_worker.run_once(q.db, tmp_path / "runs")

            def pause(_seconds):  # the script waits; the workers get a turn
                asyncio.run_coroutine_threadsafe(work(), loop).result(120)

            connected = [
                await asyncpg.connect(dsn, server_settings={"application_name": name})
                for name in WORKER_NAMES.values()
            ]
            try:
                with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as client:
                    await asyncio.to_thread(use, client, exposures, pause)
            finally:
                for worker in connected:
                    await worker.close()
                rows = await q.db.fetch(
                    "SELECT job_id FROM comparison_job WHERE job_id > $1", before
                )
                q.jobs += [row["job_id"] for row in rows]
                rows = await q.db.fetch(
                    "SELECT observation_id FROM observation WHERE archive_id = ANY($1::text[])",
                    [item["product_id"] for item in exposures],
                )
                q.observations += [row["observation_id"] for row in rows]

        queue(scenario)

    return run


def test_the_demo_goes_from_archive_urls_to_a_track_and_a_light_curve(deployment):
    def use(client, exposures, pause):
        result = run_demo(client, exposures, CENTRE, width_arcmin=3.0, pause=pause)
        assert [i["sha256"] for i in result["ingests"]] == [e["sha256"] for e in exposures]
        [track] = result["comparison"]["tracks"]
        assert len(track["epochs"]) == 3
        assert track["east_rate_arcsec_per_hour"] == pytest.approx(-1.5, abs=0.1)
        points = result["measurement"]["light_curve"]
        assert [point["status"] for point in points] == ["measured"] * 3
        assert "1 candidate track(s)" in summary(result)

    deployment(use)


def test_the_demo_stops_with_the_reason_when_a_step_fails(deployment):
    def use(client, exposures, pause):
        wrong = [{**exposures[0], "sha256": "0" * 64}, *exposures[1:]]
        with pytest.raises(DemoFailed, match="not the file named in the manifest"):
            run_demo(client, wrong, CENTRE, pause=pause)
        outside = {"ra_deg": 200.0, "dec_deg": -30.0}
        with pytest.raises(DemoFailed, match="comparison was rejected: [A-Z_]+"):
            run_demo(client, exposures, outside, pause=pause)

    deployment(use)


def test_an_api_error_ends_the_command_without_a_traceback(monkeypatch):
    def fails(client, *_args, **_options):
        httpx.Response(500, request=httpx.Request("GET", "http://api/v1/jobs")).raise_for_status()

    monkeypatch.setattr(run_pipeline_demo, "run_demo", fails)
    monkeypatch.setenv("SPHEREX_TOKEN", "fixture")
    monkeypatch.setattr("sys.argv", ["run_pipeline_demo"])
    with pytest.raises(SystemExit, match="Demonstration stopped: .*500"):
        run_pipeline_demo.main()
