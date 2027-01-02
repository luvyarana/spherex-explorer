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
    TrackResidual,
    provenance_url,
)
from services.api.source_science import TRACK_MEASUREMENTS, light_curve_samples, spectrum_samples
from spherex_reduction.residuals import ResidualFlag
from spherex_reduction.track_quality import TrackQualityFlag

# Bit i of candidate_track.quality_flags is the i-th TrackQualityFlag; new flags append.
_QUALITY_FLAGS = tuple(str(flag) for flag in TrackQualityFlag)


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
    SELECT d.ra_deg, d.dec_deg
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
  -- a moving object is somewhere else at every epoch: match on any member
  AND (($4::timestamptz IS NULL AND $5::timestamptz IS NULL AND $6::double precision IS NULL)
       OR EXISTS (
      SELECT 1
      FROM track_detection td
      JOIN detection d ON d.detection_id = td.detection_id
      JOIN observation o ON o.observation_id = d.observation_id
      WHERE td.track_id = ct.track_id
        AND ($4::timestamptz IS NULL OR o.observation_time >= $4)
        AND ($5::timestamptz IS NULL OR o.observation_time < $5)
        AND ($6::double precision IS NULL OR (
            d.ra_deg IS NOT NULL AND d.dec_deg IS NOT NULL
            AND sin(radians(d.dec_deg)) * sin(radians($7::double precision))
                + cos(radians(d.dec_deg)) * cos(radians($7::double precision))
                  * cos(radians(d.ra_deg - $6))
                >= cos(radians($8::double precision))
        ))
  ))
  AND ($9::int IS NULL OR ct.quality_flags & $9 <> 0)
ORDER BY ct.public_id
LIMIT $10 OFFSET $11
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
       j.public_id AS run_id,
       d.ra_deg,
       d.dec_deg
FROM track_detection td
JOIN detection d ON d.detection_id = td.detection_id
JOIN comparison_job j ON j.job_id = d.job_id
JOIN observation o ON o.observation_id = d.observation_id
WHERE td.track_id = $1
ORDER BY o.observation_time, d.detection_id
"""

_TRACK_RESIDUALS = """
SELECT o.public_id AS observation_id,
       a.public_id AS artifact_id,
       j.public_id AS run_id,
       r.ra_deg, r.dec_deg, r.peak_z, r.npix, r.quality_flags
FROM track_detection td
JOIN residual_detection rd USING (detection_id)
JOIN difference_residual r USING (residual_id)
JOIN processing_artifact a USING (artifact_id)
JOIN comparison_job j ON j.job_id = r.job_id
JOIN observation o ON o.observation_id = td.observation_id
WHERE td.track_id = $1
ORDER BY o.observation_time, r.residual_id
"""


def _position(row: Mapping[str, Any]) -> SkyPosition | None:
    if row["ra_deg"] is None or row["dec_deg"] is None:
        return None
    return SkyPosition(ra_deg=row["ra_deg"], dec_deg=row["dec_deg"])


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
        flag_bit = None if query.flag is None else 1 << _QUALITY_FLAGS.index(str(query.flag))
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
            flag_bit,
            query.limit + 1,
            query.offset,
        )
        return CandidatePage(
            candidates=[
                CandidateSummary(
                    track_id=row["track_id"],
                    position=SkyPosition(ra_deg=row["ra_deg"], dec_deg=row["dec_deg"]),
                    review_state=row["review_state"],
                    provisional=row["review_state"] in ("proposed", "under_review"),
                    flags=decode_quality_flags(row["quality_flags"]),
                )
                for row in rows[: query.limit]
            ],
            next_offset=query.offset + query.limit if len(rows) > query.limit else None,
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
            pos = _position(ep)
            if first_pos is None and pos is not None:
                first_pos = pos
            epochs.append(
                TrackEpoch(
                    observation_id=ep["observation_id"],
                    provenance_url=provenance_url(ep["run_id"]),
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
            covariance = ((sigma_ra**2, None), (None, sigma_dec**2))  # correlation not stored

        measurements = await self._db.fetch(TRACK_MEASUREMENTS, track_id)
        residuals = await self._db.fetch(_TRACK_RESIDUALS, row["internal_id"])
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
            spectrum=spectrum_samples(measurements),
            light_curve=light_curve_samples(measurements),
            residuals=[
                TrackResidual(
                    observation_id=item["observation_id"],
                    artifact_id=item["artifact_id"],
                    provenance_url=provenance_url(item["run_id"]),
                    position=_position(item),
                    peak_z=item["peak_z"],
                    npix=item["npix"],
                    flags=[flag.name.lower() for flag in ResidualFlag(item["quality_flags"])],
                )
                for item in residuals
            ],
        )
