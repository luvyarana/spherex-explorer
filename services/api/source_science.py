"""Read calibrated source spectra and light curves from PostgreSQL."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Protocol
from uuid import UUID

from services.api.contracts import (
    LightCurveSample,
    SourceLightCurve,
    SourceSpectrum,
    SpectrumSample,
)


class SourceScienceConnection(Protocol):
    async def fetch(self, query: str, *args: object) -> Sequence[Mapping[str, Any]]: ...

    async def fetchval(self, query: str, *args: object) -> object: ...


AuthorizeSource = Callable[[UUID, str | None], Awaitable[bool]]

_MEASUREMENTS = """
SELECT o.archive_id,
       o.observation_time,
       m.plane_selector,
       m.value_status,
       m.effective_wavelength_um,
       m.flux,
       m.flux_uncertainty,
       m.wavelength_source,
       m.is_upper_limit,
       m.limit_sigma,
       m.method,
       b.band_name AS passband_key
FROM source_measurement m
JOIN source s USING (source_id)
JOIN observation o USING (observation_id)
LEFT JOIN spectral_band b USING (band_id)
WHERE s.public_id = $1
ORDER BY o.observation_time, m.measurement_id
"""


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
        return await self._db.fetch(_MEASUREMENTS, source_id)

    async def spectrum(self, source_id: UUID, authorization: str | None) -> SourceSpectrum | None:
        rows = await self._fetch_rows(source_id, authorization)
        if rows is None:
            return None
        samples = [
            SpectrumSample(
                archive_id=row["archive_id"],
                observation_time=row["observation_time"],
                status=row["value_status"],
                wavelength_um=row["effective_wavelength_um"],
                flux_ujy=row["flux"],
                flux_uncertainty_ujy=row["flux_uncertainty"],
                wavelength_provenance=row["wavelength_source"],
            )
            for row in rows
        ]
        return SourceSpectrum(source_id=source_id, samples=samples)

    async def light_curve(
        self, source_id: UUID, authorization: str | None
    ) -> SourceLightCurve | None:
        rows = await self._fetch_rows(source_id, authorization)
        if rows is None:
            return None
        points: list[LightCurveSample] = []
        for row in rows:
            is_limit = bool(row["is_upper_limit"])
            status = "upper_limit" if is_limit else row["value_status"]
            upper_limit = (
                row["limit_sigma"] * row["flux_uncertainty"]
                if is_limit
                and row["limit_sigma"] is not None
                and row["flux_uncertainty"] is not None
                else None
            )
            points.append(
                LightCurveSample(
                    archive_id=row["archive_id"],
                    observation_time=row["observation_time"],
                    status=status,
                    plane_selector=row["plane_selector"],
                    passband_key=row["passband_key"],
                    wavelength_um=row["effective_wavelength_um"],
                    flux_ujy=row["flux"],
                    flux_uncertainty_ujy=row["flux_uncertainty"],
                    upper_limit_ujy=upper_limit,
                    limit_sigma=row["limit_sigma"],
                    wavelength_provenance=row["wavelength_source"],
                    flux_method=row["method"],
                )
            )
        return SourceLightCurve(source_id=source_id, points=points)
