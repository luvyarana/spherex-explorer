"""Recovery from killed workers and database crashes (tracker task A27).

These tests start their own PostgreSQL server, because they crash it. They
skip when no PostgreSQL server programs are installed.
"""

import asyncio
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import DSN

from spherex_reduction import comparison_worker

ROOT = Path(__file__).parents[1]
SCHEMA = (
    "schema.sql",
    "schema_v2_additions.sql",
    "schema_v21_additions.sql",
    "schema_v22_additions.sql",
    "seed_spectral_bands.sql",
)
LEASE_SECONDS = 4.0


def _server_programs() -> Path | None:
    """The newest installed PostgreSQL; packagers often leave it off PATH."""
    found = [
        path
        for pattern in ("usr/lib/postgresql/*/bin", "opt/homebrew/opt/postgresql@*/bin")
        for path in Path("/").glob(pattern)
        if (path / "initdb").exists()
    ]
    if found:
        return max(found, key=lambda path: int("".join(filter(str.isdigit, path.parent.name))))
    on_path = shutil.which("initdb")
    return Path(on_path).parent if on_path else None


class Server:
    """A throwaway PostgreSQL server that a test may crash and start again."""

    def __init__(self, programs: Path, directory: Path) -> None:
        self._programs, self._data, self._log = programs, directory / "data", directory / "log"
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self._port = free.getsockname()[1]
        self.dsn = f"postgresql://spherex@127.0.0.1:{self._port}/postgres"
        self._run("initdb", "-U", "spherex", "-A", "trust", "-E", "UTF8", "--locale=C", "--no-sync")
        self.start()
        for name in SCHEMA:
            path = ROOT / "docs/database" / name
            command = [self._programs / "psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-f", path]
            subprocess.run([*command, self.dsn], check=True, capture_output=True, timeout=60)

    def _run(self, program: str, *arguments: str) -> None:
        subprocess.run(
            [self._programs / program, "-D", self._data, *arguments],
            env={**os.environ, "LC_ALL": "C"},  # macOS refuses to start without a locale
            check=True,
            stdout=subprocess.DEVNULL,  # a pipe would stay open in the server
            timeout=60,
        )

    def start(self) -> None:
        options = f"-p {self._port} -c listen_addresses=127.0.0.1 -c unix_socket_directories=''"
        self._run("pg_ctl", "-o", options, "-l", str(self._log), "-w", "start")

    def crash(self) -> None:
        """Kill every server process with no shutdown work, as a power cut would."""
        self._run("pg_ctl", "-m", "immediate", "-w", "stop")


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    programs = _server_programs()
    if programs is None:
        pytest.skip("install PostgreSQL server programs (initdb, pg_ctl)")
    server = Server(programs, tmp_path_factory.mktemp("postgresql"))
    yield server
    server.crash()


@pytest.fixture(autouse=True)
def own_database(server, monkeypatch):
    """Point the shared ``queue`` fixture at this module's server."""
    monkeypatch.setenv(DSN, server.dsn)


# A real worker process that stops at one step of its job, says so, and waits to be killed.
_STOPPING_WORKER = """
import asyncio, sys, time
from pathlib import Path
import asyncpg
from spherex_reduction import comparison_worker, job_run

dsn, out, reached, step, lease = sys.argv[1:]

def stop(*_args, **_kwargs):
    Path(reached).touch()
    time.sleep(600)

module, name = {
    "computing": (comparison_worker, "compare"),
    "publishing": (job_run, "insert_artifact"),  # every other row is already written
}[step]
setattr(module, name, stop)

async def main():
    db = await asyncpg.connect(dsn)
    await comparison_worker.run_once(
        db, Path(out), lease_seconds=float(lease), heartbeat_interval=0.5
    )

asyncio.run(main())
"""


async def _wait_for(condition, seconds=60.0):
    deadline = time.monotonic() + seconds
    while not await condition():
        assert time.monotonic() < deadline, "timed out"
        await asyncio.sleep(0.05)


async def _results(q, job):
    """What a job published: detections, tracks and artifacts."""
    return (
        await q.count("detection", job),
        await q.db.fetchval(
            "SELECT count(DISTINCT track_id) FROM track_detection "
            "JOIN detection USING (detection_id) WHERE job_id = $1",
            job,
        ),
        await q.count("processing_artifact", job),
    )


@pytest.mark.parametrize("step", ["computing", "publishing"])
def test_a_job_whose_worker_is_killed_is_done_once_by_the_next(
    queue, moving_field, server, tmp_path, step
):
    async def scenario(q):
        job = await q.submit(moving_field())
        reached, out = tmp_path / "reached", tmp_path / "out"
        arguments = [server.dsn, out, reached, step, str(LEASE_SECONDS)]
        worker = subprocess.Popen([sys.executable, "-c", _STOPPING_WORKER, *map(str, arguments)])

        async def stopped():
            assert worker.poll() is None, "the worker ended early"
            return reached.exists()

        try:
            await _wait_for(stopped)
        finally:
            worker.send_signal(signal.SIGKILL)
            worker.wait()

        # The dead worker's lease still protects the job, and nothing of it is visible.
        assert not await comparison_worker.run_once(q.db, out)
        assert (await q.job(job))["status"] == "running"
        assert await _results(q, job) == (0, 0, 0)

        async def reclaimed():
            return await comparison_worker.run_once(q.db, out)

        await _wait_for(reclaimed)
        row = await q.job(job)
        assert (row["status"], row["attempt_count"]) == ("succeeded", 2)
        assert await _results(q, job) == (9, 1, 1)
        manifest = await q.db.fetchval(
            "SELECT storage_uri FROM processing_artifact WHERE job_id = $1", job
        )
        assert Path(manifest).is_file()

    queue(scenario)
