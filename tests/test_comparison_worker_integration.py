"""PostgreSQL integration tests for the A25 comparison worker."""

import asyncio
import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from conftest import EAST_ARCSEC_PER_DAY, job_input

from spherex_reduction import comparison_worker, job_queue
from spherex_reduction.persistence import (
    ComparisonInput,
    ObservationRow,
    insert_comparison,
    insert_observation,
)

DSN = "SPHEREX_TEST_DATABASE_URL"


@pytest.fixture
def queue():
    """Run a scenario against the test database, then remove what it stored."""
    dsn = os.environ.get(DSN)
    if not dsn:
        pytest.skip("set SPHEREX_TEST_DATABASE_URL to a disposable PostgreSQL v2.2 database")
    import asyncpg

    class Queue:
        def __init__(self, db):
            self.db, self.jobs, self.observations = db, [], []

        async def submit(self, inputs, request=None):
            """Store the inputs under fresh archive IDs and queue one comparison."""
            band = await self.db.fetchval("SELECT band_id FROM spectral_band LIMIT 1")
            ids = []
            for order, item in enumerate(inputs):
                row = ObservationRow(
                    f"{item.archive_id}_{uuid4().hex}",
                    band,
                    datetime(2025, 8, 1, tzinfo=UTC) + timedelta(days=order),
                    120.0,
                    30.0,
                    "spectral_image",
                    str(item.path),
                    "dr1",
                    item.sha256,
                )
                ids.append(await insert_observation(self.db, row))
            self.observations += ids
            job = await insert_comparison(self.db, [ComparisonInput(i) for i in ids], request or {})
            self.jobs.append(job)
            return job

        async def job(self, job_id):
            return await self.db.fetchrow(
                "SELECT status, reason_code, error_message, attempt_count, lease_token, public_id "
                "FROM comparison_job WHERE job_id = $1",
                job_id,
            )

        async def count(self, table, job_id):
            return await self.db.fetchval(f"SELECT count(*) FROM {table} WHERE job_id = $1", job_id)

    def run(scenario):
        async def main():
            db = await asyncpg.connect(dsn)
            queue = Queue(db)
            try:
                await db.execute(
                    "UPDATE comparison_job SET status = 'failed', reason_code = 'TEST_ISOLATION', "
                    "lease_token = NULL, lease_expires_at = NULL WHERE job_type = 'comparison' "
                    "AND status IN ('queued', 'retrying', 'running')"
                )
                return await scenario(queue)
            finally:
                await db.execute(
                    "DELETE FROM candidate_track WHERE track_id IN (SELECT track_id "
                    "FROM track_detection JOIN detection USING (detection_id) "
                    "WHERE job_id = ANY($1::bigint[]))",
                    queue.jobs,
                )
                await db.execute(
                    "DELETE FROM comparison_job WHERE job_id = ANY($1::bigint[])", queue.jobs
                )
                await db.execute(
                    "DELETE FROM observation WHERE observation_id = ANY($1::bigint[])",
                    queue.observations,
                )
                await db.close()

        return asyncio.run(main())

    return run


def test_a_job_publishes_its_detections_track_and_manifest(queue, moving_field, tmp_path):
    async def scenario(q):
        job = await q.submit(moving_field())
        assert await comparison_worker.run_once(q.db, tmp_path / "out")
        assert not await comparison_worker.run_once(q.db, tmp_path / "out")
        row = await q.job(job)
        assert (row["status"], row["reason_code"], row["attempt_count"]) == ("succeeded", None, 1)
        assert await q.count("detection", job) == 9
        members = await q.db.fetch(
            "SELECT t.*, td.match_distance, td.match_score, d.flux FROM candidate_track t "
            "JOIN track_detection td USING (track_id) JOIN detection d USING (detection_id) "
            "WHERE d.job_id = $1",
            job,
        )
        assert len(members) == 3
        assert len({m["track_id"] for m in members}) == 1
        track = members[0]
        assert track["estimated_motion_ra"] == pytest.approx(EAST_ARCSEC_PER_DAY / 24, abs=0.05)
        assert (track["candidate_status"], track["quality_flags"]) == ("proposed", 0)
        assert all(m["match_distance"] < 1 for m in members)
        artifact = await q.db.fetchrow(
            "SELECT artifact_type, storage_uri, sha256 FROM processing_artifact WHERE job_id = $1",
            job,
        )
        stored = Path(artifact["storage_uri"]).read_bytes()
        assert artifact["artifact_type"] == "run_manifest"
        assert artifact["sha256"] == hashlib.sha256(stored).hexdigest()
        assert json.loads(stored)["job_id"] == str(row["public_id"])

    queue(scenario)


def test_a_pair_that_passes_every_gate_stores_its_difference(queue, differenceable_pair, tmp_path):
    async def scenario(q):
        job = await q.submit(differenceable_pair)
        assert await comparison_worker.run_once(q.db, tmp_path / "out")
        assert (await q.job(job))["status"] == "succeeded"
        artifact = await q.db.fetchrow(
            "SELECT artifact_id, storage_uri, sha256 FROM processing_artifact "
            "WHERE job_id = $1 AND artifact_type = 'difference_fits'",
            job,
        )
        stored = Path(artifact["storage_uri"])
        assert artifact["sha256"] == hashlib.sha256(stored.read_bytes()).hexdigest()
        residuals = await q.db.fetch(
            "SELECT * FROM difference_residual WHERE artifact_id = $1", artifact["artifact_id"]
        )
        manifest = json.loads((stored.parent / "run_manifest.json").read_text())
        [pair] = manifest["differences"]
        assert len(residuals) == len(pair["residuals"])
        assert {r["peak_z"] > 0 for r in residuals} == {True, False}
        # The new source supports a brightening, the vanished star a fading.
        supports = await q.db.fetch(
            "SELECT r.peak_z, i.input_order FROM difference_residual r "
            "JOIN residual_detection USING (residual_id) JOIN detection d USING (detection_id) "
            "JOIN comparison_input i ON i.job_id = d.job_id "
            "AND i.observation_id = d.observation_id "
            "WHERE r.job_id = $1",
            job,
        )
        assert {(s["peak_z"] > 0, s["input_order"]) for s in supports} >= {(True, 2), (False, 1)}

    queue(scenario)


def test_a_closed_gate_does_not_fail_the_job(queue, moving_field, tmp_path):
    async def scenario(q):
        job = await q.submit(moving_field((0, 1)))
        assert await comparison_worker.run_once(q.db, tmp_path / "out")
        assert (await q.job(job))["status"] == "succeeded"
        assert await q.count("detection", job) > 0
        assert await q.count("difference_residual", job) == 0
        assert [p.name for p in (tmp_path / "out").rglob("*.*")] == ["run_manifest.json"]

    queue(scenario)


def test_a_refused_job_keeps_its_reason_and_stores_nothing(queue, moving_field, tmp_path):
    async def scenario(q):
        job = await q.submit(moving_field((0, 1), omit=("VARIANCE",)))
        assert await comparison_worker.run_once(q.db, tmp_path / "out")
        row = await q.job(job)
        assert (row["status"], row["reason_code"]) == ("rejected", "NO_VARIANCE")
        assert "no_variance" in row["error_message"]
        assert await q.count("detection", job) == 0
        assert not list((tmp_path / "out").rglob("*"))

    queue(scenario)


def test_storage_faults_are_retried_and_changed_files_are_not(queue, moving_field, tmp_path):
    async def scenario(q):
        inputs = moving_field((0, 1))
        content = inputs[1].path.read_bytes()
        job = await q.submit(inputs)
        inputs[1].path.unlink()
        for expected in ("retrying", "retrying", "failed"):
            assert await comparison_worker.run_once(q.db, tmp_path / "out")
            row = await q.job(job)
            assert (row["status"], row["reason_code"]) == (expected, "LOCAL_STORAGE_ERROR")
        inputs[1].path.write_bytes(content + b"\0")
        changed = await q.submit(inputs)
        assert await comparison_worker.run_once(q.db, tmp_path / "out")
        row = await q.job(changed)
        assert (row["status"], row["reason_code"]) == ("failed", "INPUT_CHANGED")

    queue(scenario)


def test_a_worker_that_lost_its_lease_publishes_nothing(queue, moving_field, tmp_path, monkeypatch):
    async def scenario(q):
        job = await q.submit(moving_field((0, 1)))
        original = job_queue.lock_active

        async def reclaimed_first(db, job_id, token):
            await db.execute(
                "UPDATE comparison_job SET lease_token = gen_random_uuid() WHERE job_id = $1",
                job_id,
            )
            return await original(db, job_id, token)

        monkeypatch.setattr(comparison_worker, "lock_active", reclaimed_first)
        assert await comparison_worker.run_once(q.db, tmp_path / "out")
        row = await q.job(job)
        assert (row["status"], row["reason_code"]) == ("running", None)
        assert await q.count("detection", job) == 0
        assert await q.count("processing_artifact", job) == 0
        assert not list((tmp_path / "out").rglob("*.json"))

    queue(scenario)


def test_a_failed_publication_leaves_no_partial_results(queue, moving_field, tmp_path, monkeypatch):
    async def scenario(q):
        job = await q.submit(moving_field())

        async def broken(*_args, **_kwargs):
            raise RuntimeError("fixture")

        monkeypatch.setattr(comparison_worker, "insert_artifact", broken)
        with pytest.raises(RuntimeError, match="fixture"):
            await comparison_worker.run_once(q.db, tmp_path / "out")
        assert await q.count("detection", job) == 0
        assert (await q.job(job))["status"] == "running"  # reclaimed when the lease expires
        assert not list((tmp_path / "out").rglob("*.json"))

    queue(scenario)


def test_the_worker_command_processes_a_queued_job(queue, moving_field, tmp_path):
    async def scenario(q):
        job = await q.submit(moving_field((0, 1)))
        command = [sys.executable, "-m", "spherex_reduction.comparison_worker", "out", "--once"]
        environment = {**os.environ, "SPHEREX_DATABASE_URL": os.environ[DSN]}
        await asyncio.to_thread(
            subprocess.run, command, cwd=tmp_path, env=environment, check=True, timeout=120
        )
        assert (await q.job(job))["status"] == "succeeded"
        uri = await q.db.fetchval(
            "SELECT storage_uri FROM processing_artifact WHERE job_id = $1", job
        )
        assert Path(uri).is_absolute() and Path(uri).is_file()

    queue(scenario)


def test_real_ophelia_images_run_as_a_job(queue, tmp_path):
    directory = os.environ.get("SPHEREX_OPHELIA_DR1_DIR")
    if not directory:
        pytest.skip("set SPHEREX_OPHELIA_DR1_DIR to the DR1 Ophelia pair")
    names = ("2025W31_1A_0538_4D2_spx_l2b-v27-2026-222", "2025W31_2A_0552_1D2_spx_l2b-v27-2026-225")
    inputs = [job_input(Path(directory) / f"level2_{name}.fits") for name in names]
    cutout = {"ra_deg": 37.963, "dec_deg": 12.182, "width_arcmin": 10}

    async def scenario(q):
        job = await q.submit(inputs, {"algorithm_profile": "validated-v1", "cutout": cutout})
        full_frame = await q.submit(inputs, {"algorithm_profile": "validated-v1", "cutout": None})
        assert await comparison_worker.run_once(q.db, tmp_path / "out")
        assert (await q.job(job))["status"] == "succeeded"
        [path] = (tmp_path / "out").rglob("run_manifest.json")
        manifest = json.loads(path.read_text())
        assert manifest["mode"] == "direct_tracking"
        [pair] = manifest["differences"]
        assert pair["refused_by"] == "suitability:passband_mismatch"
        assert all(epoch["detections"] for epoch in manifest["epochs"])
        assert manifest["stationary_pairs"] > 0  # the same stars, 81 hours apart
        # Two images cannot test the motion model, so every track is provisional.
        assert all("provisional" in track["flags"] for track in manifest["tracks"])

        assert await comparison_worker.run_once(q.db, tmp_path / "out")
        row = await q.job(full_frame)
        assert (row["status"], row["reason_code"]) == ("rejected", "TOO_MANY_SOURCES")

    queue(scenario)


def test_a_real_december_pair_runs_in_difference_mode(queue, tmp_path):
    directory = os.environ.get("SPHEREX_M101_DR1_DIR")
    if not directory:
        pytest.skip("set SPHEREX_M101_DR1_DIR to the DR1 M101 images of December 2025")
    names = ("2025W50_1A_0223_1D2_spx_l2b-v27-2026-209", "2025W50_1A_0306_1D2_spx_l2b-v27-2026-209")
    inputs = [job_input(Path(directory) / f"level2_{name}.fits") for name in names]
    cutout = {"ra_deg": 210.8023, "dec_deg": 54.3489, "width_arcmin": 30}

    async def scenario(q):
        job = await q.submit(inputs, {"algorithm_profile": "validated-v1", "cutout": cutout})
        assert await comparison_worker.run_once(q.db, tmp_path / "out")
        assert (await q.job(job))["status"] == "succeeded"
        [path] = (tmp_path / "out").rglob("run_manifest.json")
        [pair] = json.loads(path.read_text())["differences"]
        assert pair["refused_by"] is None
        # Nothing is known to change here in 8 hours, so 5 sigma should find almost nothing.
        assert len(pair["residuals"]) <= 1

    queue(scenario)
