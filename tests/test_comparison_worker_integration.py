"""PostgreSQL integration tests for the A25 comparison worker."""

import asyncio
import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from conftest import EAST_ARCSEC_PER_DAY

from spherex_reduction import comparison_worker, job_queue
from spherex_reduction.persistence import (
    ComparisonInput,
    ObservationRow,
    insert_comparison,
    insert_observation,
)


@pytest.fixture
def queue():
    """Run a scenario against the test database, then remove what it stored."""
    dsn = os.environ.get("SPHEREX_TEST_DATABASE_URL")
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
