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
"""

from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from math import cos, radians
from typing import Any, Protocol
from uuid import UUID

from fastapi import HTTPException

from services.api.contracts import ComparisonRequest, MeasurementRequest

JobRequest = ComparisonRequest | MeasurementRequest
_KINDS = {"comparison": ComparisonRequest, "measurement": MeasurementRequest}


class JobConnection(Protocol):
    async def fetch(self, query: str, *args: object) -> Sequence[Any]: ...

    async def fetchrow(self, query: str, *args: object) -> Any: ...

    async def fetchval(self, query: str, *args: object) -> Any: ...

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


class PostgresJobSubmission:
    """Authorize, check and queue comparison and measurement jobs.

    ``authorize`` receives the validated request and the Authorization header.
    It raises 401 or 403 on denial and otherwise returns a grant writer, which
    records the caller's access to the job on the same transaction.
    """

    def __init__(self, acquire: AcquireJobConnection, authorize: AuthorizeJob) -> None:
        self._acquire = acquire
        self._authorize = authorize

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
            job = await db.fetchrow(
                """
                INSERT INTO comparison_job (job_type, status, parameters)
                VALUES ($1, 'queued', $2::jsonb)
                RETURNING job_id, public_id
                """,
                kind,
                payload.model_dump_json(),
            )
            await db.executemany(
                """
                INSERT INTO comparison_input (job_id, observation_id, plane_selector, input_order)
                VALUES ($1, $2, $3, $4)
                """,
                [
                    (job["job_id"], row["observation_id"], item.plane_selector, item.order)
                    for row, item in zip(rows, payload.inputs, strict=True)
                ],
            )
            await grant_access(db, job["public_id"])
        return job["public_id"]
