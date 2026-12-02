"""Persist queued archive ingest jobs and their access grants together."""

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from fastapi import HTTPException

from services.api.contracts import ComparisonRequest, IngestRequest, MeasurementRequest

if TYPE_CHECKING:
    from services.api.main import SubmissionService


class IngestConnection(Protocol):
    async def fetchval(self, query: str, *args: object) -> UUID: ...

    def transaction(self) -> AbstractAsyncContextManager[object]: ...


async def enqueue_ingest(
    db: IngestConnection,
    request: IngestRequest,
    grant_access: Callable[[IngestConnection, UUID], Awaitable[None]],
) -> UUID:
    """Queue an authorized request and grant job access on the same connection.

    The submission service must authorize the request before calling this
    function. Its grant callback must use this transaction to persist access.
    """
    async with db.transaction():
        job_id = await db.fetchval(
            """
            INSERT INTO comparison_job (job_type, status, parameters)
            VALUES ('ingest', 'queued', $1::jsonb)
            RETURNING public_id
            """,
            request.model_dump_json(),
        )
        await grant_access(db, job_id)
    return job_id


IngestGrant = Callable[[IngestConnection, UUID], Awaitable[None]]
AuthorizeIngest = Callable[[IngestRequest, str | None], Awaitable[IngestGrant]]
AcquireIngestConnection = Callable[[], AbstractAsyncContextManager[IngestConnection]]


class PostgresIngestSubmission:
    """Handle ingest submissions and delegate other job kinds to a configured service."""

    def __init__(
        self,
        acquire: AcquireIngestConnection,
        authorize: AuthorizeIngest,
        *,
        other_submissions: "SubmissionService | None" = None,
    ) -> None:
        self._acquire = acquire
        self._authorize = authorize
        self._other_submissions = other_submissions

    async def submit(
        self,
        kind: str,
        payload: ComparisonRequest | IngestRequest | MeasurementRequest,
        authorization: str | None,
    ) -> UUID:
        if kind != "ingest":
            if self._other_submissions is None:
                raise HTTPException(503, detail={"code": "SUBMISSION_UNAVAILABLE"})
            return await self._other_submissions.submit(kind, payload, authorization)
        if not isinstance(payload, IngestRequest):
            raise TypeError("Ingest jobs require an IngestRequest.")

        grant_access = await self._authorize(payload, authorization)
        async with self._acquire() as db:
            return await enqueue_ingest(db, payload, grant_access)
