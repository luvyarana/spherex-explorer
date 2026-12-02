"""Append a candidate review and update its workflow state atomically."""

from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol
from uuid import UUID

from services.api.contracts import CandidateReviewRequest, CandidateReviewResult

_REVIEW_STATE = {
    "confirm": "accepted",
    "reject": "rejected",
    "inconclusive": "under_review",
}


class ReviewConnection(Protocol):
    async def fetchrow(self, query: str, *args: object) -> Mapping[str, Any] | None: ...

    def transaction(self) -> AbstractAsyncContextManager[object]: ...


AuthorizeReview = Callable[[ReviewConnection, UUID, str | None], Awaitable[str | None]]


class PostgresCandidateReview:
    """Use a verified identity from the access callback for each review."""

    def __init__(
        self,
        acquire: Callable[[], AbstractAsyncContextManager[ReviewConnection]],
        authorize: AuthorizeReview,
    ) -> None:
        self._acquire = acquire
        self._authorize = authorize

    async def submit_review(
        self, track_id: UUID, payload: CandidateReviewRequest, authorization: str | None
    ) -> CandidateReviewResult | None:
        async with self._acquire() as db, db.transaction():
            reviewer = await self._authorize(db, track_id, authorization)
            if reviewer is None:
                return None
            if not reviewer.strip():
                raise ValueError("Reviewer authorization returned an empty identity.")

            row = await db.fetchrow(
                """
                WITH updated_track AS (
                    UPDATE candidate_track SET candidate_status = $2
                    WHERE public_id = $1
                    RETURNING track_id
                )
                INSERT INTO candidate_review (track_id, reviewer, decision, rationale, reviewed_at)
                SELECT track_id, $3, $4, $5, clock_timestamp() FROM updated_track
                RETURNING public_id AS review_id, reviewed_at
                """,
                track_id,
                _REVIEW_STATE[payload.decision],
                reviewer,
                payload.decision,
                payload.rationale,
            )
            if row is None:
                return None
            result = CandidateReviewResult(
                **dict(row), **payload.model_dump(), track_id=track_id, reviewer=reviewer
            )
        return result
