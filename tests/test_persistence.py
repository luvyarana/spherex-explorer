import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

from spherex_reduction.persistence import ObservationRecord, insert_observation


def test_observation_insert_binds_provenance_and_returns_database_id():
    db = AsyncMock()
    db.fetchval.return_value = 42
    midpoint = datetime(2025, 8, 1, tzinfo=UTC)
    retrieval = datetime(2026, 12, 1, tzinfo=UTC)
    record = ObservationRecord(
        "irsa-product",
        3,
        midpoint,
        120,
        30,
        "spectral_image",
        "raw/product.fits",
        "dr1",
        "a" * 64,
        retrieval,
        "2025-08-01T00:00:00",
        "utc",
    )

    assert asyncio.run(insert_observation(db, record)) == 42
    sql, *values = db.fetchval.await_args.args
    assert "RETURNING observation_id" in sql
    assert "irsa-product" not in sql
    assert values == [
        "irsa-product",
        3,
        midpoint,
        120,
        30,
        "spectral_image",
        "raw/product.fits",
        "dr1",
        "a" * 64,
        retrieval,
        "2025-08-01T00:00:00",
        "utc",
    ]
