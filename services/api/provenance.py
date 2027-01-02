"""Expose the immutable inputs and result files of a run the caller may inspect."""

from collections.abc import Awaitable, Callable
from uuid import UUID

from fastapi import HTTPException

from services.api.contracts import ProvenanceArtifact, ProvenanceInput, RunProvenance
from spherex_reduction.api_store import ApiConnection, NotResolvable, export_inputs

_ARTIFACTS = """
SELECT a.public_id AS artifact_id, a.artifact_type, a.sha256, a.created_at
FROM processing_artifact a JOIN comparison_job j USING (job_id)
WHERE j.public_id = $1 ORDER BY a.artifact_id
"""


class PostgresProvenance:
    """The authorization callback must grant access to the run and its input metadata."""

    def __init__(
        self, db: ApiConnection, authorize: Callable[[UUID, str | None], Awaitable[None]]
    ) -> None:
        self._db = db
        self._authorize = authorize

    async def get_provenance(self, run_id: UUID, authorization: str | None) -> RunProvenance:
        await self._authorize(run_id, authorization)
        try:
            inputs = await export_inputs(self._db, "job", run_id)
        except LookupError:
            raise HTTPException(404, detail={"code": "RUN_NOT_FOUND"}) from None
        except NotResolvable:
            raise HTTPException(409, detail={"code": "PROVENANCE_UNAVAILABLE"}) from None
        artifacts = await self._db.fetch(_ARTIFACTS, run_id)

        return RunProvenance(
            run_id=run_id,
            inputs=[
                ProvenanceInput(
                    observation_id=item.public_id, archive_id=item.archive_id, sha256=item.sha256
                )
                for item in inputs
            ],
            artifacts=[ProvenanceArtifact(**row) for row in artifacts],
        )
