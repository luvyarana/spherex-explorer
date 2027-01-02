# Task A27: recovery tests

**Acceptance criterion:** request errors and authorization match OpenAPI;
duplicate submissions and broker or worker failures produce at most one
published result per execution signature.

Recorded on 2 January 2027 with PostgreSQL 17. PostgreSQL is both the database
and the job queue in V1 (decision D1), so a broker failure is a database failure.

**Tests:** `tests/test_recovery.py`. It starts its own PostgreSQL server,
because it crashes it, and skips when no server programs are installed:

```sh
uv run pytest tests/test_recovery.py
```

## What was broken, and what happened

| Fault | How the test causes it | Result |
| --- | --- | --- |
| Worker killed while computing | `SIGKILL` to a real worker process | the lease keeps the job from other workers until it expires; the next worker finishes it on attempt 2, with one set of results |
| Worker killed while publishing | the same, after every detection and track is written but before the commit | PostgreSQL rolls everything back; nothing is visible until attempt 2 publishes it once |
| Database crash during a job | every server process killed at once, then started again | the finished job's rows are unchanged; the interrupted job succeeds on attempt 2; the waiting job on attempt 1; the API reports `unavailable`, then `ready`, without a restart |
| Duplicate submissions | 8 identical requests at once, then 3 workers racing | one job, one attempt, one measurement, one manifest, one source; asking again later returns the same job |

Request errors and authorization are covered by [Task 35](task-35-api-integration.md).

## Fault found and fixed

A worker that lost its connection tried to reconnect once. If PostgreSQL was
still down, the worker exited. Docker Compose would start it again, but a
worker started by hand stayed down. It now tries again on every poll.

## Limits

- **Waiting time.** A job whose worker died waits for its lease, 10 minutes by
  default, before it is tried again.
- **Left-over files.** A killed worker cannot remove its own run directory. No
  stored artifact points at it, and nothing cleans it up.
- **Three attempts.** Every crash uses one. A job interrupted three times fails
  with `ATTEMPT_LIMIT`; submitting the same request again queues it afresh.
- **What the crash covers.** The server processes are killed, not the machine.
  Losing the disk needs a backup, which is tracker task A28.
- The kill tests use the comparison worker. The measurement worker shares its
  job code (`job_run.py`). The ingest worker publishes with its own code; its
  lease, fencing and rollback tests are in `test_ingest_worker_integration.py`.
