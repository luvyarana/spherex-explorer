"""List authorized observations using PostgreSQL and spherical bounding caps."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from math import cos, radians, sin
from typing import Any, Protocol
from uuid import UUID

from services.api.contracts import ObservationPage, ObservationQuery, ObservationSummary


class ObservationConnection(Protocol):
    async def fetch(self, query: str, *args: object) -> Sequence[Mapping[str, Any]]: ...


ObservationScope = Callable[[str | None], Awaitable[Mapping[UUID, Sequence[str]]]]

_SEARCH = """
SELECT o.public_id AS observation_id, o.archive_id, o.observation_time,
       o.ra_center_deg, o.dec_center_deg, b.band_name AS band, o.data_product AS product
FROM observation o
JOIN spectral_band b USING (band_id)
WHERE o.public_id = ANY($1::uuid[])
  AND ($2::timestamptz IS NULL OR o.observation_time >= $2)
  AND ($3::timestamptz IS NULL OR o.observation_time < $3)
  AND ($4::text IS NULL OR b.band_name = $4)
  AND ($5::text IS NULL OR o.data_product = $5)
  AND ($6::double precision IS NULL OR o.observation_id IN (
      SELECT observation_id FROM footprint_candidates($6, $7, $8, $9)
  ))
ORDER BY o.observation_time, o.public_id
LIMIT $10 OFFSET $11
"""


class PostgresObservationSearch:
    """Read observations and capabilities granted by the supplied policy."""

    def __init__(self, db: ObservationConnection, scope: ObservationScope) -> None:
        self._db = db
        self._scope = scope

    async def search(self, query: ObservationQuery, authorization: str | None) -> ObservationPage:
        visible = await self._scope(authorization)
        if not visible:
            return ObservationPage(observations=[])

        x = y = z = None
        if query.ra_deg is not None and query.dec_deg is not None:
            ra = radians(query.ra_deg)
            dec = radians(query.dec_deg)
            x, y, z = cos(dec) * cos(ra), cos(dec) * sin(ra), sin(dec)
        rows = await self._db.fetch(
            _SEARCH,
            list(visible),
            query.start,
            query.end,
            query.band,
            query.product,
            x,
            y,
            z,
            query.radius_deg,
            query.limit + 1,
            query.offset,
        )
        return ObservationPage(
            observations=[
                ObservationSummary.model_validate(
                    dict(row, capabilities=list(visible[row["observation_id"]]))
                )
                for row in rows[: query.limit]
            ],
            next_offset=query.offset + query.limit if len(rows) > query.limit else None,
        )
