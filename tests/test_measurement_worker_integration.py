"""PostgreSQL integration tests for the A25 measurement worker."""

import asyncio
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from conftest import DSN, job_input

from services.api.job_status import PostgresJobStatus
from spherex_reduction import comparison_worker, job_run, measurement_worker

CENTRE = {"ra_deg": 120.0, "dec_deg": 30.0}


async def rows_of(q, job):
    return await q.db.fetch(
        "SELECT m.* FROM source_measurement m JOIN comparison_input USING (job_id, observation_id) "
        "WHERE job_id = $1 ORDER BY input_order",
        job,
    )


def test_a_position_gets_one_source_and_a_row_for_every_input(queue, science_frame, tmp_path):
    frames = [
        science_frame("clear"),
        science_frame("masked", seed=43, bad_pixels=[(15, 15)]),
        science_frame("no-variance", seed=44, omit=("VARIANCE",)),
    ]

    async def scenario(q):
        ids = await q.store([job_input(frame.path) for frame in frames])
        job = await q.submit_measurement(ids, position=CENTRE)
        near = {"ra_deg": 120.0, "dec_deg": 30.0 + 0.5 / 3600}
        again = await q.submit_measurement(ids[:1], position=near)
        apart = await q.submit_measurement(ids[:1], position={"ra_deg": 120.0, "dec_deg": 30.001})
        for _ in range(3):
            assert await measurement_worker.run_once(q.db, tmp_path / "out")
        assert not await measurement_worker.run_once(q.db, tmp_path / "out")
        assert (await q.job(job))["status"] == "succeeded"

        clear, masked, bare = await rows_of(q, job)
        assert (clear["value_status"], clear["method"]) == ("measured", "forced_fixed")
        assert (clear["flux_unit"], clear["aperture_radius_pix"]) == ("uJy", 2.5)
        assert clear["flux_uncertainty"] > 0
        assert (masked["value_status"], masked["flux"]) == ("masked", None)
        assert masked["quality_flags"] == 1 << 6
        assert (bare["value_status"], bare["uncertainty_status"]) == ("measured", "unavailable")

        async def public(*_args):
            return None

        status = PostgresJobStatus(q.db, public)
        done = await status.get_status((await q.job(job))["public_id"], None)
        source = await q.db.fetchval(
            "SELECT public_id FROM source WHERE source_id = $1", clear["source_id"]
        )
        assert (done.output_source_ids, done.output_track_ids) == ([source], [])

        [repeat], [other] = await rows_of(q, again), await rows_of(q, apart)
        assert {clear["source_id"], masked["source_id"], bare["source_id"]} == {repeat["source_id"]}
        assert (repeat["dec_deg"], repeat["flux"]) == (30.0, clear["flux"])  # the source's place
        assert other["source_id"] != clear["source_id"]

        artifact = await q.db.fetchrow(
            "SELECT storage_uri, sha256 FROM processing_artifact WHERE job_id = $1", job
        )
        stored = Path(artifact["storage_uri"]).read_bytes()
        assert artifact["sha256"] == hashlib.sha256(stored).hexdigest()
        manifest = json.loads(stored)
        assert manifest["job_id"] == str((await q.job(job))["public_id"])
        assert manifest["parameters"]["sky_annulus_pix"] == [5.0, 9.0]
        statuses = [item["status"] for item in manifest["measurements"]]
        assert statuses == ["measured", "masked", "measured"]
        assert manifest["measurements"][0]["aperture"]["flux_ujy"] == clear["flux"]

    queue(scenario)


def test_a_track_found_by_a_comparison_is_measured_in_every_image(queue, moving_field, tmp_path):
    async def scenario(q):
        found = await q.submit(moving_field())
        assert await comparison_worker.run_once(q.db, tmp_path / "out")
        track = await q.db.fetchrow(
            "SELECT DISTINCT track_id, t.public_id FROM candidate_track t "
            "JOIN track_detection USING (track_id) JOIN detection USING (detection_id) "
            "WHERE job_id = $1",
            found,
        )
        job = await q.submit_measurement(q.observations, track_id=str(track["public_id"]))
        assert await measurement_worker.run_once(q.db, tmp_path / "out")
        assert (await q.job(job))["status"] == "succeeded"
        rows = await rows_of(q, job)
        assert len(rows) == 3
        assert {(r["method"], r["track_id"]) for r in rows} == {("forced_track", track["track_id"])}
        assert rows[0]["ra_deg"] > rows[1]["ra_deg"] > rows[2]["ra_deg"]  # it moves west
        measured = [r for r in rows if r["value_status"] == "measured"]
        assert len(measured) >= 2
        assert all(r["flux"] > 20 * r["flux_uncertainty"] for r in measured)

    queue(scenario)


def test_refused_measurements_store_nothing(queue, science_frame, tmp_path):
    async def scenario(q):
        good, bare = await q.store(
            [
                job_input(science_frame("good").path),
                job_input(science_frame("bare", omit=("FLAGS",)).path),
            ]
        )
        unfitted = await q.db.fetchrow(
            "INSERT INTO candidate_track DEFAULT VALUES RETURNING track_id, public_id"
        )
        try:
            track = str(unfitted["public_id"])
            cases = [
                ([good], {"source_id": str(uuid4())}, "TARGET_NOT_AVAILABLE"),
                ([good], {"track_id": track}, "TRACK_NOT_ELIGIBLE"),
                ([good, bare], {"position": CENTRE}, "NOT_MEASURABLE"),
                ([], {"position": CENTRE}, "INPUT_NOT_AVAILABLE"),
            ]
            sources = await q.db.fetchval("SELECT count(*) FROM source")
            for inputs, target, code in cases:
                job = await q.submit_measurement(inputs, **target)
                assert await measurement_worker.run_once(q.db, tmp_path / "out")
                row = await q.job(job)
                assert (row["status"], row["reason_code"]) == ("rejected", code)
                assert await q.count("source_measurement", job) == 0
            assert await q.db.fetchval("SELECT count(*) FROM source") == sources
            assert not list((tmp_path / "out").rglob("*"))
        finally:
            await q.db.execute(
                "DELETE FROM candidate_track WHERE track_id = $1", unfitted["track_id"]
            )

    queue(scenario)


def test_a_failed_publication_creates_no_source(queue, science_frame, tmp_path, monkeypatch):
    async def scenario(q):
        ids = await q.store([job_input(science_frame().path)])
        job = await q.submit_measurement(ids, position=CENTRE)
        sources = await q.db.fetchval("SELECT count(*) FROM source")

        async def broken(*_args, **_kwargs):
            raise RuntimeError("fixture")

        monkeypatch.setattr(job_run, "insert_artifact", broken)
        with pytest.raises(RuntimeError, match="fixture"):
            await measurement_worker.run_once(q.db, tmp_path / "out")
        assert await q.count("source_measurement", job) == 0
        assert await q.db.fetchval("SELECT count(*) FROM source") == sources

    queue(scenario)


def test_the_worker_command_processes_a_queued_job(queue, science_frame, tmp_path):
    async def scenario(q):
        ids = await q.store([job_input(science_frame().path)])
        job = await q.submit_measurement(ids, position=CENTRE)
        command = [sys.executable, "-m", "spherex_reduction.measurement_worker", "out", "--once"]
        environment = {**os.environ, "SPHEREX_DATABASE_URL": os.environ[DSN]}
        await asyncio.to_thread(
            subprocess.run, command, cwd=tmp_path, env=environment, check=True, timeout=120
        )
        assert (await q.job(job))["status"] == "succeeded"

    queue(scenario)


def test_real_ophelia_images_give_the_validated_flux(queue, tmp_path):
    directory = os.environ.get("SPHEREX_OPHELIA_DR1_DIR")
    if not directory:
        pytest.skip("set SPHEREX_OPHELIA_DR1_DIR to the DR1 Ophelia pair")
    names = ("2025W31_1A_0538_4D2_spx_l2b-v27-2026-222", "2025W31_2A_0552_1D2_spx_l2b-v27-2026-225")
    inputs = [job_input(Path(directory) / f"level2_{name}.fits") for name in names]

    async def scenario(q):
        ids = await q.store(inputs)
        place = {"ra_deg": 38.222978, "dec_deg": 12.247950}
        job = await q.submit_measurement(ids, position=place)
        assert await measurement_worker.run_once(q.db, tmp_path / "out")
        assert (await q.job(job))["status"] == "succeeded"
        _, august = await rows_of(q, job)
        # The A17 reference values for this file, position and aperture.
        assert august["flux"] == pytest.approx(6138.88, abs=0.01)
        assert august["wavelength_source"] == "local_response"
        assert august["effective_wavelength_um"] == pytest.approx(1.28217, abs=1e-5)
        [path] = (tmp_path / "out").rglob("run_manifest.json")
        aperture = json.loads(path.read_text())["measurements"][1]["aperture"]
        assert aperture["epsf_corrected_flux_ujy"] == pytest.approx(6224.49, abs=0.01)

    queue(scenario)
