"""Read candidate tracks and epoch detections from PostgreSQL."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from math import isfinite
from typing import Any, Protocol
from uuid import UUID

from services.api.contracts import (
    CandidatePage,
    CandidateQuery,
    CandidateSummary,
    SkyPosition,
    TrackDetail,
    TrackEpoch,
)

# Bit order matches TrackQualityFlag in spherex_reduction.track_quality.
_QUALITY_FLAGS = (
    "outside_rate_window",
    "poor_fit",
    "member_outliers",
    "provisional",
    "missing_epochs",
    "competing_detections",
)


def decode_quality_flags(mask: int) -> list[str]:
    """Decode the integer quality_flags bitmask into ordered string flag names."""
    return [name for bit, name in enumerate(_QUALITY_FLAGS) if mask & (1 << bit)]


class CandidateConnection(Protocol):
    async def fetch(self, query: str, *args: object) -> Sequence[Mapping[str, Any]]: ...

    async def fetchrow(self, query: str, *args: object) -> Mapping[str, Any] | None: ...


CandidateScope = Callable[[str | None], Awaitable[Sequence[UUID]]]
AuthorizeTrack = Callable[[UUID, str | None], Awaitable[bool]]

_SEARCH = """
SELECT ct.public_id AS track_id,
       ct.candidate_status AS review_state,
       ct.quality_flags,
       rep.ra_deg,
       rep.dec_deg
FROM candidate_track ct
JOIN LATERAL (
    SELECT d.ra_deg, d.dec_deg, o.observation_time
    FROM track_detection td
    JOIN detection d ON d.detection_id = td.detection_id
    JOIN observation o ON o.observation_id = d.observation_id
    WHERE td.track_id = ct.track_id
      AND d.ra_deg IS NOT NULL
      AND d.dec_deg IS NOT NULL
    ORDER BY o.observation_time, d.detection_id
    LIMIT 1
) rep ON true
WHERE ct.public_id = ANY($1::uuid[])
  AND ($2::text IS NULL OR ct.candidate_status = $2)
  AND ($3::uuid IS NULL OR EXISTS (
      SELECT 1
      FROM track_detection td
      JOIN detection d USING (detection_id)
      JOIN comparison_job j USING (job_id)
      WHERE td.track_id = ct.track_id AND j.public_id = $3
  ))
  AND ($4::timestamptz IS NULL OR rep.observation_time >= $4)
  AND ($5::timestamptz IS NULL OR rep.observation_time < $5)
  AND ($6::double precision IS NULL OR (
      sin(radians(rep.dec_deg)) * sin(radians($7::double precision))
      + cos(radians(rep.dec_deg)) * cos(radians($7::double precision))
        * cos(radians(rep.ra_deg - $6))
      >= cos(radians($8::double precision))
  ))
ORDER BY ct.public_id
LIMIT $9 OFFSET $10
"""

_TRACK = """
SELECT ct.track_id AS internal_id,
       ct.public_id AS track_id,
       ct.candidate_status AS review_state,
       ct.estimated_motion_ra,
       ct.estimated_motion_dec,
       ct.motion_sigma_ra,
       ct.motion_sigma_dec,
       ct.quality_flags
FROM candidate_track ct
WHERE ct.public_id = $1
"""

_TRACK_EPOCHS = """
SELECT o.public_id AS observation_id,
       o.observation_time AS midpoint,
       d.ra_deg,
       d.dec_deg
FROM track_detection td
JOIN detection d ON d.detection_id = td.detection_id
JOIN observation o ON o.observation_id = d.observation_id
WHERE td.track_id = $1
ORDER BY o.observation_time, d.detection_id
"""


class PostgresCandidateRead:
    """Read visible candidates and track details from PostgreSQL."""

    def __init__(
        self,
        db: CandidateConnection,
        scope: CandidateScope,
        authorize_track: AuthorizeTrack,
    ) -> None:
        self._db = db
        self._scope = scope
        self._authorize_track = authorize_track

    async def search(self, query: CandidateQuery, authorization: str | None) -> CandidatePage:
        visible = await self._scope(authorization)
        if not visible:
            return CandidatePage(candidates=[])

        # Fetch up to a bounded window when filtering by flag in Python.
        fetch_limit = query.limit + 1 if query.flag is None else 1000
        fetch_offset = query.offset if query.flag is None else 0
        rows = await self._db.fetch(
            _SEARCH,
            list(visible),
            query.review_state,
            query.job_id,
            query.start,
            query.end,
            query.ra_deg,
            query.dec_deg,
            query.radius_deg,
            fetch_limit,
            fetch_offset,
        )
        items: list[CandidateSummary] = []
        for row in rows:
            flags = decode_quality_flags(row["quality_flags"])
            if query.flag is not None and query.flag not in flags:
                continue
            items.append(
                CandidateSummary(
                    track_id=row["track_id"],
                    position=SkyPosition(ra_deg=row["ra_deg"], dec_deg=row["dec_deg"]),
                    review_state=row["review_state"],
                    provisional=row["review_state"] in ("proposed", "under_review"),
                    flags=flags,
                )
            )
        if query.flag is not None:
            page = items[query.offset : query.offset + query.limit]
            has_more = len(items) > query.offset + query.limit
        else:
            page = items[: query.limit]
            has_more = len(items) > query.limit
        return CandidatePage(
            candidates=page,
            next_offset=query.offset + query.limit if has_more else None,
        )

    async def get_track(self, track_id: UUID, authorization: str | None) -> TrackDetail | None:
        if not await self._authorize_track(track_id, authorization):
            return None
        row = await self._db.fetchrow(_TRACK, track_id)
        if row is None:
            return None
        epoch_rows = await self._db.fetch(_TRACK_EPOCHS, row["internal_id"])
        epochs: list[TrackEpoch] = []
        first_pos: SkyPosition | None = None
        for ep in epoch_rows:
            pos = (
                SkyPosition(ra_deg=ep["ra_deg"], dec_deg=ep["dec_deg"])
                if ep["ra_deg"] is not None and ep["dec_deg"] is not None
                else None
            )
            if first_pos is None and pos is not None:
                first_pos = pos
            epochs.append(
                TrackEpoch(
                    observation_id=ep["observation_id"],
                    midpoint=ep["midpoint"],
                    position=pos,
                )
            )
        if first_pos is None:
            return None

        sigma_ra = row["motion_sigma_ra"]
        sigma_dec = row["motion_sigma_dec"]
        covariance = None
        if (
            sigma_ra is not None
            and sigma_dec is not None
            and isfinite(sigma_ra)
            and isfinite(sigma_dec)
        ):
            covariance = ((sigma_ra**2, 0.0), (0.0, sigma_dec**2))

        return TrackDetail(
            track_id=row["track_id"],
            position=first_pos,
            review_state=row["review_state"],
            provisional=row["review_state"] in ("proposed", "under_review"),
            flags=decode_quality_flags(row["quality_flags"]),
            epochs=epochs,
            east_rate_arcsec_per_hour=row["estimated_motion_ra"],
            north_rate_arcsec_per_hour=row["estimated_motion_dec"],
            rate_covariance=covariance,
        )
