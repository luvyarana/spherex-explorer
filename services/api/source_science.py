"""Read calibrated source spectra and light curves from PostgreSQL."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Protocol
from uuid import UUID

from scipy.stats import norm

from services.api.contracts import (
    LightCurveSample,
    SourceLightCurve,
    SourceSpectrum,
    SpectrumSample,
    provenance_url,
)


class SourceScienceConnection(Protocol):
    async def fetch(self, query: str, *args: object) -> Sequence[Mapping[str, Any]]: ...

    async def fetchval(self, query: str, *args: object) -> object: ...


AuthorizeSource = Callable[[UUID, str | None], Awaitable[bool]]

_MEASUREMENTS = """
SELECT o.archive_id,
       j.public_id AS run_id,
       o.observation_time,
       m.plane_selector,
       m.value_status,
       m.effective_wavelength_um,
       m.flux,
       m.flux_uncertainty,
       m.wavelength_source,
       m.is_upper_limit,
       m.limit_sigma,
       m.method
FROM source_measurement m
JOIN observation o USING (observation_id)
JOIN comparison_job j USING (job_id)
WHERE m.{key} = (SELECT {key} FROM {table} WHERE public_id = $1)
ORDER BY o.observation_time, m.measurement_id
"""
_SOURCE_MEASUREMENTS = _MEASUREMENTS.format(key="source_id", table="source")
TRACK_MEASUREMENTS = _MEASUREMENTS.format(key="track_id", table="candidate_track")


def _sample_fields(row: Mapping[str, Any]) -> dict:
    """Fields shared by spectrum and light-curve samples, upper limits included."""
    is_limit = bool(row["is_upper_limit"])
    flux, sigma, k = row["flux"], row["flux_uncertainty"], row["limit_sigma"]
    limit = confidence = None
    if is_limit and flux is not None and sigma is not None and k is not None:
        limit = max(0.0, flux) + k * sigma  # the A18 / A21 rule
        confidence = float(norm.cdf(k))
    return {
        "archive_id": row["archive_id"],
        "provenance_url": provenance_url(row["run_id"]),
        "observation_time": row["observation_time"],
        "status": "upper_limit" if is_limit else row["value_status"],
        "wavelength_um": row["effective_wavelength_um"],
        "flux_ujy": flux,
        "flux_uncertainty_ujy": sigma,
        "wavelength_provenance": row["wavelength_source"],
        "upper_limit_ujy": limit,
        "limit_sigma": k,
        "limit_confidence": confidence,
    }


def spectrum_samples(rows: Sequence[Mapping[str, Any]]) -> list[SpectrumSample]:
    return [SpectrumSample(**_sample_fields(row)) for row in rows]


def light_curve_samples(rows: Sequence[Mapping[str, Any]]) -> list[LightCurveSample]:
    return [
        LightCurveSample(
            **_sample_fields(row), plane_selector=row["plane_selector"], flux_method=row["method"]
        )
        for row in rows
    ]


class PostgresSourceScience:
    """Read source spectra and light curves after verifying caller visibility."""

    def __init__(self, db: SourceScienceConnection, authorize: AuthorizeSource) -> None:
        self._db = db
        self._authorize = authorize

    async def _fetch_rows(
        self, source_id: UUID, authorization: str | None
    ) -> Sequence[Mapping[str, Any]] | None:
        if not await self._authorize(source_id, authorization):
            return None
        exists = await self._db.fetchval("SELECT 1 FROM source WHERE public_id = $1", source_id)
        if not exists:
            return None
        return await self._db.fetch(_SOURCE_MEASUREMENTS, source_id)

    async def spectrum(self, source_id: UUID, authorization: str | None) -> SourceSpectrum | None:
        rows = await self._fetch_rows(source_id, authorization)
        if rows is None:
            return None
        return SourceSpectrum(source_id=source_id, samples=spectrum_samples(rows))

    async def light_curve(
        self, source_id: UUID, authorization: str | None
    ) -> SourceLightCurve | None:
        rows = await self._fetch_rows(source_id, authorization)
        if rows is None:
            return None
        return SourceLightCurve(source_id=source_id, points=light_curve_samples(rows))
