"""Persist queued archive ingest jobs and their access grants together."""

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import Protocol
from uuid import UUID

from services.api.contracts import IngestRequest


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
