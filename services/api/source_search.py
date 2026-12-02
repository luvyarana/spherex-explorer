"""Search PostgreSQL sources within a caller's authorized scope."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Protocol
from uuid import UUID

from services.api.contracts import SourcePage, SourceQuery, SourceSummary


class SourceSearchConnection(Protocol):
    async def fetch(self, query: str, *args: object) -> Sequence[Mapping[str, Any]]: ...


SourceScope = Callable[[UUID | None, str | None], Awaitable[Sequence[UUID]]]

_SEARCH = """
SELECT s.public_id AS source_id, s.ra_deg, s.dec_deg
FROM source s
WHERE s.public_id = ANY($1::uuid[])
  AND ($2::uuid IS NULL OR EXISTS (
      SELECT 1
      FROM source_measurement m
      JOIN observation o USING (observation_id)
      WHERE m.source_id = s.source_id AND o.public_id = $2
  ))
  AND ($3::double precision IS NULL OR (
      sin(radians(s.dec_deg)) * sin(radians($4::double precision))
      + cos(radians(s.dec_deg)) * cos(radians($4::double precision))
        * cos(radians(s.ra_deg - $3))
      >= cos(radians($5::double precision))
  ))
ORDER BY s.public_id
LIMIT $6 OFFSET $7
"""


class PostgresSourceSearch:
    """Search public UUIDs granted by the supplied visibility policy.

    The policy receives the observation filter and request authorization.
    When filtering, it must grant only sources whose link to that observation
    the caller may see. An empty scope yields an empty page.
    """

    def __init__(self, db: SourceSearchConnection, scope: SourceScope) -> None:
        self._db = db
        self._scope = scope

    async def search(self, query: SourceQuery, authorization: str | None) -> SourcePage:
        visible_ids = await self._scope(query.observation_id, authorization)
        if not visible_ids:
            return SourcePage(sources=[])

        rows = await self._db.fetch(
            _SEARCH,
            list(visible_ids),
            query.observation_id,
            query.ra_deg,
            query.dec_deg,
            query.radius_deg,
            query.limit + 1,
            query.offset,
        )
        return SourcePage(
            sources=[SourceSummary.model_validate(dict(row)) for row in rows[: query.limit]],
            next_offset=query.offset + query.limit if len(rows) > query.limit else None,
        )
