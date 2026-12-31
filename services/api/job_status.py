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
            SELECT j.status AS state, j.reason_code,
                   CASE WHEN j.job_type = 'ingest' AND j.status = 'succeeded' THEN ARRAY(
                       SELECT o.public_id
                       FROM comparison_input i JOIN observation o USING (observation_id)
                       WHERE i.job_id = j.job_id
                       ORDER BY i.input_order
                   ) ELSE ARRAY[]::uuid[] END AS output_observation_ids,
                   CASE WHEN j.job_type = 'comparison' AND j.status = 'succeeded' THEN ARRAY(
                       SELECT t.public_id
                       FROM candidate_track t
                       WHERE t.track_id IN (
                           SELECT m.track_id
                           FROM track_detection m JOIN detection d USING (detection_id)
                           WHERE d.job_id = j.job_id
                       )
                       ORDER BY t.track_id
                   ) ELSE ARRAY[]::uuid[] END AS output_track_ids,
                   CASE WHEN j.job_type = 'measurement' AND j.status = 'succeeded' THEN ARRAY(
                       SELECT s.public_id
                       FROM source s
                       WHERE s.source_id IN (
                           SELECT m.source_id FROM source_measurement m WHERE m.job_id = j.job_id
                       )
                   ) ELSE ARRAY[]::uuid[] END AS output_source_ids
            FROM comparison_job j
            WHERE j.public_id = $1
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
            output_observation_ids=row["output_observation_ids"],
            output_source_ids=row["output_source_ids"],
            output_track_ids=row["output_track_ids"],
        )
