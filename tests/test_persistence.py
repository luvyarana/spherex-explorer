import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from spherex_reduction.persistence import (
    ComparisonInput,
    ObservationRow,
    insert_artifact,
    insert_comparison,
    insert_observation,
)


def test_observation_insert_binds_provenance_and_returns_database_id():
    db = AsyncMock()
    db.fetchval.return_value = 42
    midpoint = datetime(2025, 8, 1, tzinfo=UTC)
    retrieval = datetime(2026, 12, 1, tzinfo=UTC)
    record = ObservationRow(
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


def test_comparison_insert_preserves_reference_and_target_order():
    db = MagicMock(fetchval=AsyncMock(return_value=9), executemany=AsyncMock())

    result = asyncio.run(
        insert_comparison(db, [ComparisonInput(3), ComparisonInput(4, "IMAGE[1]")], {"a": 1})
    )
    assert result == 9
    assert db.fetchval.await_args.args[1] == '{"a": 1}'
    assert db.executemany.await_args.args[1] == [(9, 3, "primary", 1), (9, 4, "IMAGE[1]", 2)]
    db.transaction.return_value.__aexit__.assert_awaited_once_with(None, None, None)


def test_failed_comparison_input_exits_transaction_with_error():
    error = RuntimeError("missing referenced observation")
    db = MagicMock(fetchval=AsyncMock(return_value=9), executemany=AsyncMock(side_effect=error))
    with pytest.raises(RuntimeError, match="missing referenced observation"):
        asyncio.run(insert_comparison(db, [ComparisonInput(3), ComparisonInput(4)], {}))
    exception_type, exception, traceback = db.transaction.return_value.__aexit__.await_args.args
    assert exception_type is RuntimeError
    assert exception is error
    assert traceback is not None


def test_a_job_level_difference_artifact_binds_its_values():
    db = AsyncMock()
    db.fetchval.return_value = 7
    result = asyncio.run(
        insert_artifact(db, 9, "difference_fits", "jobs/9/diff.fits", sha256="b" * 64)
    )
    assert result == 7
    sql, *values = db.fetchval.await_args.args
    assert "RETURNING artifact_id" in sql and "diff.fits" not in sql
    assert values == [9, None, "primary", "difference_fits", "jobs/9/diff.fits", "b" * 64]
