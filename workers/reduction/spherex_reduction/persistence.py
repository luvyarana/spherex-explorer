"""Parameterized writes for the PostgreSQL v2 observation and comparison tables."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from json import dumps
from typing import Protocol


class DatabaseConnection(Protocol):
    """The subset of an asyncpg connection used by the persistence functions."""

    async def fetchval(self, query: str, *args: object) -> int: ...

    def transaction(self) -> AbstractAsyncContextManager[object]: ...

    async def executemany(self, query: str, args: list[tuple[int, int, str, int]]) -> None: ...


@dataclass(frozen=True)
class ObservationRow:
    archive_id: str
    band_id: int
    observation_time: datetime
    ra_center_deg: float
    dec_center_deg: float
    data_product: str
    fits_uri: str
    data_release: str | None = None
    sha256: str | None = None
    retrieved_at: datetime | None = None
    native_time: str | None = None
    native_time_scale: str | None = None


async def insert_observation(db: DatabaseConnection, record: ObservationRow) -> int:
    """Insert one product and return its database ID. Duplicate archive IDs fail."""
    return await db.fetchval(
        """
        INSERT INTO observation (
            archive_id, band_id, observation_time, ra_center_deg, dec_center_deg,
            data_product, fits_uri, data_release, sha256, retrieved_at, native_time,
            native_time_scale
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
        RETURNING observation_id
        """,
        record.archive_id,
        record.band_id,
        record.observation_time,
        record.ra_center_deg,
        record.dec_center_deg,
        record.data_product,
        record.fits_uri,
        record.data_release,
        record.sha256,
        record.retrieved_at,
        record.native_time,
        record.native_time_scale,
    )


@dataclass(frozen=True)
class ComparisonInput:
    observation_id: int
    plane_selector: str = "primary"


async def insert_comparison(
    db: DatabaseConnection, inputs: list[ComparisonInput], parameters: dict[str, object]
) -> int:
    """Queue a comparison and atomically link its reference and targets in order."""
    if len(inputs) < 2:
        raise ValueError("A comparison requires a reference and at least one target.")
    encoded_parameters = dumps(parameters, allow_nan=False)
    async with db.transaction():
        job_id = await db.fetchval(
            """
            INSERT INTO comparison_job (job_type, parameters)
            VALUES ('comparison', $1::jsonb)
            RETURNING job_id
            """,
            encoded_parameters,
        )
        await db.executemany(
            """
            INSERT INTO comparison_input (job_id, observation_id, plane_selector, input_order)
            VALUES ($1, $2, $3, $4)
            """,
            [
                (job_id, item.observation_id, item.plane_selector, order)
                for order, item in enumerate(inputs, start=1)
            ],
        )
    return job_id


async def insert_artifact(
    db: DatabaseConnection,
    job_id: int,
    artifact_type: str,
    storage_uri: str,
    *,
    sha256: str | None = None,
    observation_id: int | None = None,
    plane_selector: str = "primary",
) -> int:
    """Record one file a job produced and return its artifact ID.

    A difference or significance image belongs to the whole job, so it has no
    ``observation_id``. The database checks the type list, the checksum format,
    the plane format and that an observation was an input of the job.
    """
    return await db.fetchval(
        """
        INSERT INTO processing_artifact (
            job_id, observation_id, plane_selector, artifact_type, storage_uri, sha256
        )
        VALUES ($1, $2, $3, $4, $5, $6)
        RETURNING artifact_id
        """,
        job_id,
        observation_id,
        plane_selector,
        artifact_type,
        storage_uri,
        sha256,
    )
