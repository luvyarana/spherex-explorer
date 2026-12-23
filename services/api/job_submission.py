"""Queue comparison and measurement jobs with their inputs (A25).

The job and its ordered input links commit in one transaction, so a worker
never sees a job without its inputs. Every input must be a stored
observation: unknown or unavailable IDs are refused with 409 before
anything is written.
"""

from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol
from uuid import UUID

from fastapi import HTTPException

from services.api.contracts import ComparisonRequest, MeasurementRequest

JobRequest = ComparisonRequest | MeasurementRequest
_KINDS = {"comparison": ComparisonRequest, "measurement": MeasurementRequest}


class JobConnection(Protocol):
    async def fetch(self, query: str, *args: object) -> Sequence[Any]: ...

    async def fetchrow(self, query: str, *args: object) -> Any: ...

    async def executemany(self, command: str, args: Sequence[Sequence[object]]) -> None: ...

    def transaction(self) -> AbstractAsyncContextManager[object]: ...


JobGrant = Callable[[JobConnection, UUID], Awaitable[None]]
AuthorizeJob = Callable[[JobRequest, str | None], Awaitable[JobGrant]]
AcquireJobConnection = Callable[[], AbstractAsyncContextManager[JobConnection]]


async def _input_ids(db: JobConnection, request: JobRequest) -> list[int]:
    """Internal observation IDs in request order; 409 naming any that are missing."""
    wanted = [item.observation_id for item in request.inputs]
    rows = await db.fetch(
        "SELECT public_id, observation_id FROM observation WHERE public_id = ANY($1::uuid[])",
        wanted,
    )
    found = {row["public_id"]: row["observation_id"] for row in rows}
    missing = [str(public_id) for public_id in wanted if public_id not in found]
    if missing:
        raise HTTPException(409, detail={"code": "INPUT_NOT_AVAILABLE", "observation_ids": missing})
    return [found[public_id] for public_id in wanted]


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
            observation_ids = await _input_ids(db, payload)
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
                    (job["job_id"], observation_id, item.plane_selector, item.order)
                    for observation_id, item in zip(observation_ids, payload.inputs, strict=True)
                ],
            )
            await grant_access(db, job["public_id"])
        return job["public_id"]
