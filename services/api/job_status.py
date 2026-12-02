"""Read persisted job state after a caller-specific access decision."""

from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Protocol
from uuid import UUID

from services.api.contracts import JobStatus


class JobStatusConnection(Protocol):
    async def fetchrow(self, query: str, *args: object) -> Mapping[str, Any] | None: ...


AuthorizeJob = Callable[[UUID, str | None], Awaitable[None]]


class PostgresJobStatus:
    """Use a connection or pool and a mandatory job authorization callback.

    The callback must raise on denial and conceal jobs the caller cannot
    discover. It receives the public UUID and the request authorization header.
    """

    def __init__(self, db: JobStatusConnection, authorize: AuthorizeJob) -> None:
        self._db = db
        self._authorize = authorize

    async def get_status(self, job_id: UUID, authorization: str | None) -> JobStatus | None:
        await self._authorize(job_id, authorization)
        row = await self._db.fetchrow(
            """
            SELECT status AS state, reason_code
            FROM comparison_job
            WHERE public_id = $1
            """,
            job_id,
        )
        if row is None:
            return None
        return JobStatus(
            job_id=job_id,
            state=row["state"],
            reason_code=row["reason_code"],
            retryable=row["state"] == "retrying",
        )
