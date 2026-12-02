"""Exercise the application writes against a disposable v2 database."""

import asyncio
import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from spherex_reduction.persistence import (
    ComparisonInput,
    ObservationRow,
    insert_artifact,
    insert_comparison,
    insert_observation,
)


def test_observation_and_comparison_round_trip():
    dsn = os.environ.get("SPHEREX_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("set SPHEREX_TEST_DATABASE_URL to a disposable PostgreSQL v2 database")
    import asyncpg

    async def run():
        db = await asyncpg.connect(dsn)
        transaction = db.transaction()
        await transaction.start()
        try:
            prefix = f"level2_a2-{uuid4().hex}"
            band = await db.fetchval(
                """
                INSERT INTO spectral_band (band_name, wavelength_min_um, wavelength_max_um)
                VALUES ($1, 1, 2)
                RETURNING band_id
                """,
                prefix,
            )
            midpoint = datetime(2025, 8, 1, tzinfo=UTC)
            records = [
                ObservationRow(
                    f"{prefix}-{name}",
                    band,
                    midpoint,
                    120,
                    30,
                    "spectral_image",
                    f"raw/{name}.fits",
                    "dr1",
                    "a" * 64,
                )
                for name in ("reference", "target")
            ]
            ids = [await insert_observation(db, record) for record in records]
            job_id = await insert_comparison(db, [ComparisonInput(i) for i in ids], {})
            rows = await db.fetch(
                """
                SELECT o.archive_id, o.sha256, i.plane_selector, i.input_order
                FROM comparison_input i
                JOIN observation o USING (observation_id)
                WHERE i.job_id = $1
                ORDER BY i.input_order
                """,
                job_id,
            )
            assert [tuple(row) for row in rows] == [
                (record.archive_id, record.sha256, "primary", index)
                for index, record in enumerate(records, start=1)
            ]
            # a job-level difference image, then the database's own checks
            artifact_id = await insert_artifact(
                db, job_id, "difference_fits", f"jobs/{prefix}/diff.fits", sha256="c" * 64
            )
            row = await db.fetchrow(
                "SELECT job_id, observation_id, plane_selector, artifact_type, sha256"
                " FROM processing_artifact WHERE artifact_id = $1",
                artifact_id,
            )
            assert tuple(row) == (job_id, None, "primary", "difference_fits", "c" * 64)
            for index, (kind, checksum) in enumerate(
                (("not_a_type", None), ("difference_fits", "not-hex"))
            ):
                uri = f"jobs/{prefix}/bad-{index}.fits"
                with pytest.raises(asyncpg.CheckViolationError):
                    async with db.transaction():
                        await insert_artifact(db, job_id, kind, uri, sha256=checksum)
            with pytest.raises(asyncpg.ForeignKeyViolationError):
                async with db.transaction():
                    await insert_artifact(db, job_id, "variance_fits", f"jobs/{prefix}/v.fits",
                                          observation_id=-1)  # fmt: skip
            parameters = {"integration_case": prefix}
            with pytest.raises(asyncpg.ForeignKeyViolationError):
                await insert_comparison(
                    db, [ComparisonInput(ids[0]), ComparisonInput(-1)], parameters
                )
            assert not await db.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1 FROM comparison_job WHERE parameters->>'integration_case' = $1
                )
                """,
                prefix,
            )
        finally:
            try:
                await transaction.rollback()
            finally:
                await db.close()

    asyncio.run(run())
