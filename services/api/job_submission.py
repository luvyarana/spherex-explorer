"""Queue comparison and measurement jobs with their inputs (A25).

The job and its ordered input links commit in one transaction, so a worker
never sees a job without its inputs. Before anything is written, the request
is checked against stored metadata, and a request that could never run is
refused with 409 and a reason code:

- ``INPUT_NOT_AVAILABLE``: an input is not a stored observation.
- ``INPUTS_SAME_EPOCH``: two comparison inputs share a midpoint, so there is
  no time baseline (for example two detectors of one exposure).
- ``FOOTPRINT_UNAVAILABLE``: a comparison input has no spherical footprint,
  so shared sky cannot be checked.
- ``INPUTS_NO_SHARED_SKY``: an input's footprint cap does not meet the
  reference's (input 1). Caps contain their footprints, so this refusal is
  never wrong; the worker makes the exact coverage check.
- ``TARGET_NOT_AVAILABLE``: the measurement's source or track is not stored.
- ``TRACK_NOT_ELIGIBLE``: a track-following measurement needs a motion fit.

The worker still runs the science checks (A1 and the later gates) and
rejects a job with a reason code when they fail.

The same work is queued once. Each job stores an execution signature, a
hash of its kind, request and pipeline version. A submission whose
signature matches a queued, running, retrying or succeeded job returns that
job instead of a new one; after a rejected or failed job it queues afresh.

New work is refused with 429 ``QUEUE_FULL`` and a ``Retry-After`` header
while ``max_waiting`` comparison and measurement jobs are already queued,
running or retrying. A repeat of waiting work still gets its job back.
"""

import json
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from hashlib import sha256
from math import cos, radians
from typing import Any, Protocol
from uuid import UUID

from fastapi import HTTPException

from services.api.contracts import ComparisonRequest, MeasurementRequest
from spherex_reduction import __version__ as PIPELINE_VERSION

JobRequest = ComparisonRequest | MeasurementRequest
_KINDS = {"comparison": ComparisonRequest, "measurement": MeasurementRequest}


class JobConnection(Protocol):
    async def fetch(self, query: str, *args: object) -> Sequence[Any]: ...

    async def fetchrow(self, query: str, *args: object) -> Any: ...

    async def fetchval(self, query: str, *args: object) -> Any: ...

    async def execute(self, query: str, *args: object) -> str: ...

    async def executemany(self, command: str, args: Sequence[Sequence[object]]) -> None: ...

    def transaction(self) -> AbstractAsyncContextManager[object]: ...


JobGrant = Callable[[JobConnection, UUID], Awaitable[None]]
AuthorizeJob = Callable[[JobRequest, str | None], Awaitable[JobGrant]]
AcquireJobConnection = Callable[[], AbstractAsyncContextManager[JobConnection]]


_INPUTS = """
SELECT o.public_id, o.observation_id, o.observation_time,
       f.centre_x, f.centre_y, f.centre_z, f.cap_radius_deg
FROM observation o LEFT JOIN spatial_footprint f USING (observation_id)
WHERE o.public_id = ANY($1::uuid[])
"""


def _refuse(code: str, observation_ids: Sequence[object] = ()) -> HTTPException:
    detail: dict[str, object] = {"code": code}
    if observation_ids:
        detail["observation_ids"] = [str(public_id) for public_id in observation_ids]
    return HTTPException(409, detail=detail)


async def _stored_inputs(db: JobConnection, request: JobRequest) -> list[Any]:
    """The stored rows of the request's inputs, in request order."""
    wanted = [item.observation_id for item in request.inputs]
    rows = {row["public_id"]: row for row in await db.fetch(_INPUTS, wanted)}
    missing = [public_id for public_id in wanted if public_id not in rows]
    if missing:
        raise _refuse("INPUT_NOT_AVAILABLE", missing)
    return [rows[public_id] for public_id in wanted]


def _caps_meet(a: Any, b: Any) -> bool:
    dot = (
        a["centre_x"] * b["centre_x"]
        + a["centre_y"] * b["centre_y"]
        + a["centre_z"] * b["centre_z"]
    )
    # 1e-6 degree of slack, as in footprint_candidate_pairs(), for rounding.
    return dot >= cos(radians(min(180.0, a["cap_radius_deg"] + b["cap_radius_deg"] + 1e-6)))


def _check_comparison(rows: Sequence[Any]) -> None:
    times = Counter(row["observation_time"] for row in rows)
    same = [row["public_id"] for row in rows if times[row["observation_time"]] > 1]
    if same:
        raise _refuse("INPUTS_SAME_EPOCH", same)
    unplaced = [row["public_id"] for row in rows if row["centre_x"] is None]
    if unplaced:
        raise _refuse("FOOTPRINT_UNAVAILABLE", unplaced)
    apart = [row["public_id"] for row in rows[1:] if not _caps_meet(rows[0], row)]
    if apart:
        raise _refuse("INPUTS_NO_SHARED_SKY", apart)


async def _check_target(db: JobConnection, request: MeasurementRequest) -> None:
    if request.source_id is not None:
        if await db.fetchval("SELECT 1 FROM source WHERE public_id = $1", request.source_id):
            return
        raise _refuse("TARGET_NOT_AVAILABLE")
    if request.track_id is not None:
        fitted = await db.fetchrow(
            "SELECT estimated_motion_ra IS NOT NULL AS fitted FROM candidate_track "
            "WHERE public_id = $1",
            request.track_id,
        )
        if fitted is None:
            raise _refuse("TARGET_NOT_AVAILABLE")
        if not fitted["fitted"]:
            raise _refuse("TRACK_NOT_ELIGIBLE")


def execution_signature(kind: str, request: JobRequest) -> str:
    """The work a request asks for: its kind, request and pipeline version."""
    body = {"kind": kind, "pipeline": PIPELINE_VERSION, "request": request.model_dump(mode="json")}
    return sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class PostgresJobSubmission:
    """Authorize, check and queue comparison and measurement jobs.

    ``authorize`` receives the validated request and the Authorization header.
    It raises 401 or 403 on denial and otherwise returns a grant writer, which
    records the caller's access to the job on the same transaction.
    """

    def __init__(
        self, acquire: AcquireJobConnection, authorize: AuthorizeJob, *, max_waiting: int = 50
    ) -> None:
        if max_waiting < 1:
            raise ValueError("max_waiting must be at least 1.")
        self._acquire = acquire
        self._authorize = authorize
        self._max_waiting = max_waiting

    async def submit(self, kind: str, payload: JobRequest, authorization: str | None) -> UUID:
        if not isinstance(payload, _KINDS.get(kind, ())):
            raise TypeError(f"A {kind!r} job cannot take a {type(payload).__name__}.")
        grant_access = await self._authorize(payload, authorization)
        async with self._acquire() as db, db.transaction():
            rows = await _stored_inputs(db, payload)
            if isinstance(payload, ComparisonRequest):
                _check_comparison(rows)
            else:
                await _check_target(db, payload)
            signature = execution_signature(kind, payload)
            # Same-work submissions wait for each other, so only one can queue it.
            await db.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", signature)
            job = await db.fetchrow(
                """
                SELECT job_id, public_id FROM comparison_job
                WHERE execution_signature = $1
                  AND status IN ('queued', 'running', 'retrying', 'succeeded')
                ORDER BY job_id DESC LIMIT 1
                """,
                signature,
            )
            if job is None:
                # shortcut: different work does not share a lock, so a burst of
                # submissions can overshoot the limit by its size; lock here if
                # the limit must be exact.
                waiting = await db.fetchval(
                    "SELECT count(*) FROM comparison_job WHERE job_type <> 'ingest' "
                    "AND status IN ('queued', 'running', 'retrying')"
                )
                if waiting >= self._max_waiting:
                    raise HTTPException(
                        429, detail={"code": "QUEUE_FULL"}, headers={"Retry-After": "60"}
                    )
                job = await db.fetchrow(
                    """
                    INSERT INTO comparison_job (job_type, status, parameters, execution_signature)
                    VALUES ($1, 'queued', $2::jsonb, $3)
                    RETURNING job_id, public_id
                    """,
                    kind,
                    payload.model_dump_json(),
                    signature,
                )
                await db.executemany(
                    """
                    INSERT INTO comparison_input (
                        job_id, observation_id, plane_selector, input_order
                    )
                    VALUES ($1, $2, $3, $4)
                    """,
                    [
                        (job["job_id"], row["observation_id"], item.plane_selector, item.order)
                        for row, item in zip(rows, payload.inputs, strict=True)
                    ],
                )
            # Grant writers must be idempotent: a repeat grants the same job again.
            await grant_access(db, job["public_id"])
        return job["public_id"]
