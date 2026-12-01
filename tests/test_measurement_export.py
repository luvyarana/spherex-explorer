"""Tests for measurement export (task A23): values, flags, units and hashes.

The unit tests need no database. The integration test at the end runs when
SPHEREX_TEST_DATABASE_URL points to a disposable v2.2 database and asyncpg is
installed (see a2-persistence-contract.md).
"""

import asyncio
import hashlib
import json
import os
import uuid
from datetime import UTC, datetime, timedelta, timezone

import numpy as np
import pytest

from spherex_reduction.api_store import InputFile, NotResolvable, UnknownKind
from spherex_reduction.measurement_export import (
    COLUMN_NAMES,
    COLUMNS,
    CSV_NAME,
    FORMAT_VERSION,
    MANIFEST_NAME,
    ExportJob,
    ExportMismatch,
    export_measurements,
    read_export,
    write_export,
)

T = datetime(2025, 4, 27, 3, 4, 5, 123456, tzinfo=UTC)
SOURCE = uuid.UUID("11111111-1111-4111-8111-111111111111")
JOB = ExportJob(uuid.UUID("22222222-2222-4222-8222-222222222222"), "measurement",
                {"radius_pix": 2.5, "annulus_pix": [6, 10]}, "sig-abc")  # fmt: skip
INPUTS = [
    InputFile(uuid.UUID("33333333-3333-4333-8333-333333333333"), "level2_b", "b" * 64),
    InputFile(uuid.UUID("44444444-4444-4444-8444-444444444444"), "level2_a", "a" * 64),
]


def row(**changes):
    base = {
        "measurement_id": uuid.uuid4(),
        "target_kind": "source",
        "target_id": SOURCE,
        "observation_id": INPUTS[1].public_id,
        "archive_id": "level2_a",
        "observation_time_utc": T,
        "band_name": "D2",
        "plane_selector": "primary",
        "job_id": JOB.public_id,
        "method": "aperture",
        "ra_deg": 150.12345678901234,
        "dec_deg": -30.000000000000004,
        "aperture_radius_pix": 2.5,
        "value_status": "measured",
        "flux": 0.1 + 0.2,  # 0.30000000000000004: must survive exactly
        "flux_uncertainty": 1e-17,
        "flux_unit": "uJy",
        "uncertainty_status": "measured",
        "is_upper_limit": False,
        "limit_sigma": None,
        "wavelength_source": "local_response",
        "effective_wavelength_um": 1.3685123456789,
        "quality_flags": (1 << 21) | 64,
    }
    base.update(changes)
    return base


def export(tmp_path, rows):
    return write_export(
        tmp_path, target_kind="source", target_id=SOURCE, rows=rows, jobs=[JOB],
        inputs=INPUTS, created_at=T,
    )  # fmt: skip


def test_values_flags_and_units_read_back_exactly(tmp_path):
    stored = [
        row(),
        row(flux=-4.25, flux_uncertainty=0.5),  # signed flux stays negative
        row(is_upper_limit=True, limit_sigma=3.0, flux=12.0),
        row(
            value_status="masked",
            flux=None,
            flux_uncertainty=None,
            uncertainty_status="unavailable",
            effective_wavelength_um=None,
            wavelength_source="unavailable",
        ),  # fmt: skip
        row(
            value_status="no_coverage",
            flux=None,
            flux_uncertainty=None,
            uncertainty_status="unavailable",
            observation_time_utc=T + timedelta(days=1),
        ),  # fmt: skip
    ]
    export(tmp_path, stored)
    manifest, rows = read_export(tmp_path)
    assert rows == stored  # every value, flag and status identical, float bits included
    for back, original in zip(rows, stored, strict=True):
        for name in ("flux", "ra_deg", "dec_deg", "effective_wavelength_um"):
            if original[name] is not None:
                assert np.float64(back[name]).tobytes() == np.float64(original[name]).tobytes()
    assert [r["value_status"] for r in rows][-2:] == ["masked", "no_coverage"]
    units = {c["name"]: c["unit"] for c in manifest["columns"]}
    assert units["flux"] == units["flux_uncertainty"] == "uJy"
    assert units["effective_wavelength_um"] == "um" and units["observation_time_utc"] == "UTC"


def test_manifest_names_hashes_parameters_and_version(tmp_path):
    manifest = export(tmp_path, [row(), row()])
    data = (tmp_path / CSV_NAME).read_bytes()
    assert manifest == json.loads((tmp_path / MANIFEST_NAME).read_text())
    assert manifest["format_version"] == FORMAT_VERSION
    assert manifest["files"] == [
        {"path": CSV_NAME, "sha256": hashlib.sha256(data).hexdigest(), "rows": 2}
    ]
    assert [i["archive_id"] for i in manifest["inputs"]] == ["level2_a", "level2_b"]
    assert manifest["inputs"][0]["sha256"] == "a" * 64
    assert manifest["jobs"] == [{
        "public_id": str(JOB.public_id), "job_type": "measurement",
        "parameters": {"radius_pix": 2.5, "annulus_pix": [6, 10]},
        "execution_signature": "sig-abc",
    }]  # fmt: skip
    assert manifest["target"] == {"kind": "source", "public_id": str(SOURCE)}
    assert manifest["created_at_utc"] == "2025-04-27T03:04:05.123456Z"
    assert [c["name"] for c in manifest["columns"]] == list(COLUMN_NAMES)


def test_times_are_written_in_utc(tmp_path):
    ist = timezone(timedelta(hours=5, minutes=30))
    export(tmp_path, [row(observation_time_utc=T.astimezone(ist))])
    line = (tmp_path / CSV_NAME).read_text().splitlines()[1]
    assert "2025-04-27T03:04:05.123456Z" in line
    with pytest.raises(ValueError, match="timezone-aware"):
        export(tmp_path, [row(observation_time_utc=T.replace(tzinfo=None))])


def test_a_changed_csv_is_detected(tmp_path):
    export(tmp_path, [row()])
    path = tmp_path / CSV_NAME
    path.write_text(path.read_text().replace("0.30000000000000004", "0.3"))
    with pytest.raises(ExportMismatch, match="SHA-256"):
        read_export(tmp_path)


def test_an_export_without_hashed_inputs_is_refused(tmp_path):
    with pytest.raises(ValueError, match="input observations"):
        write_export(tmp_path, target_kind="source", target_id=SOURCE, rows=[row()],
                     jobs=[JOB], inputs=[], created_at=T)  # fmt: skip
    unhashed = [InputFile(uuid.uuid4(), "level2_x", "")]
    with pytest.raises(ValueError, match="SHA-256"):
        write_export(tmp_path, target_kind="source", target_id=SOURCE, rows=[row()],
                     jobs=[JOB], inputs=unhashed, created_at=T)  # fmt: skip


def test_rows_must_carry_every_column(tmp_path):
    incomplete = row()
    del incomplete["quality_flags"]
    with pytest.raises(ValueError, match="quality_flags"):
        export(tmp_path, [incomplete])


def test_every_column_has_a_known_type():
    assert {c.type for c in COLUMNS} <= {"uuid", "text", "time", "float", "int", "bool"}
    assert len(set(COLUMN_NAMES)) == len(COLUMN_NAMES)


DSN = os.environ.get("SPHEREX_TEST_DATABASE_URL")


@pytest.mark.skipif(not DSN, reason="set SPHEREX_TEST_DATABASE_URL to a disposable v2.2 database")
def test_export_matches_stored_records_against_postgres(tmp_path):
    asyncpg = pytest.importorskip("asyncpg")
    tag = uuid.uuid4().hex[:8]

    async def run():
        db = await asyncpg.connect(DSN)
        try:
            ids = await _scene(db, tag)
            source = await db.fetchval(
                "SELECT public_id FROM source WHERE source_id = $1", ids["source"]
            )
            manifest = await export_measurements(db, "source", str(source), tmp_path)
            _, rows = read_export(tmp_path)

            # values, flags, units and statuses are the stored ones, in time order
            stored = await db.fetch(
                "SELECT m.public_id, m.value_status, m.flux, m.flux_uncertainty, m.flux_unit, "
                "m.is_upper_limit, m.limit_sigma, m.quality_flags, m.effective_wavelength_um, "
                "o.archive_id FROM source_measurement m JOIN observation o USING (observation_id) "
                "WHERE m.source_id = $1 "
                "ORDER BY o.observation_time, o.archive_id, m.measurement_id",
                ids["source"],
            )
            assert len(rows) == len(stored) == 3
            for back, r in zip(rows, stored, strict=True):
                assert back["measurement_id"] == r["public_id"]
                assert back["archive_id"] == r["archive_id"]
                for name in ("value_status", "flux", "flux_uncertainty", "flux_unit",
                             "is_upper_limit", "limit_sigma", "quality_flags",
                             "effective_wavelength_um"):  # fmt: skip
                    assert back[name] == r[name], name
                assert back["target_kind"] == "source" and back["target_id"] == source
            assert [r["value_status"] for r in rows] == ["masked", "measured", "measured"]
            assert rows[1]["flux"] == 0.1 + 0.2

            # the manifest names the job's parameters and both hashed inputs
            assert manifest["target"] == {"kind": "source", "public_id": str(source)}
            assert [(i["archive_id"], i["sha256"]) for i in manifest["inputs"]] == [
                (f"level2_a23_{tag}_a", "a" * 64),
                (f"level2_a23_{tag}_b", "b" * 64),
            ]
            (job,) = manifest["jobs"]
            assert job["job_type"] == "measurement"
            assert job["parameters"] == {"a23": f"{tag}-mjob", "radius_pix": 2.5}

            # refusals: other kinds, unknown targets, unhashed inputs
            with pytest.raises(UnknownKind):
                await export_measurements(db, "detection", str(source), tmp_path / "x")
            with pytest.raises(LookupError):
                await export_measurements(db, "source", str(uuid.uuid4()), tmp_path / "x")
            await db.execute(
                "UPDATE observation SET sha256 = NULL WHERE observation_id = $1", ids["obs_a"]
            )
            with pytest.raises(NotResolvable, match=f"level2_a23_{tag}_a"):
                await export_measurements(db, "source", str(source), tmp_path / "x")
        finally:
            await _cleanup(db, tag)
            await db.close()

    asyncio.run(run())


async def _scene(db, tag):
    """A source measured three times on two hashed observations by one job."""
    ids = {}
    band = await db.fetchval(
        "INSERT INTO spectral_band (band_name, wavelength_min_um, wavelength_max_um) "
        "VALUES ($1, 1, 2) RETURNING band_id",
        f"a23-{tag}",
    )
    for key, hours in (("a", 0), ("b", 5)):
        ids[f"obs_{key}"] = await db.fetchval(
            "INSERT INTO observation (archive_id, band_id, observation_time, ra_center_deg, "
            "dec_center_deg, data_product, fits_uri, sha256) VALUES ($1, $2, $3, 10, 10, "
            "'spectral_image', $4, $5) RETURNING observation_id",
            f"level2_a23_{tag}_{key}",
            band,
            T + timedelta(hours=hours),
            f"/d/a23_{key}.fits",
            key * 64,
        )
    ids["job"] = await db.fetchval(
        "INSERT INTO comparison_job (job_type, parameters) VALUES ('measurement', $1::jsonb) "
        "RETURNING job_id",
        json.dumps({"a23": f"{tag}-mjob", "radius_pix": 2.5}),
    )
    for order, obs in enumerate(("obs_a", "obs_b"), start=1):
        await db.execute(
            "INSERT INTO comparison_input (job_id, observation_id, input_order) "
            "VALUES ($1, $2, $3)",
            ids["job"],
            ids[obs],
            order,
        )
    ids["source"] = await db.fetchval(
        "INSERT INTO source (ra_deg, dec_deg) VALUES (10, 10) RETURNING source_id"
    )
    insert = (
        "INSERT INTO source_measurement (job_id, observation_id, source_id, method, ra_deg, "
        "dec_deg, value_status, flux, flux_uncertainty, uncertainty_status, flux_unit, "
        "is_upper_limit, limit_sigma, wavelength_source, effective_wavelength_um, quality_flags) "
        "VALUES ($1, $2, $3, 'aperture', 10.000000000000002, 10, $4, $5, $6, $7, 'uJy', $8, $9, "
        "$10, $11, $12)"
    )
    for obs, values in (
        ("obs_b", ("measured", 0.1 + 0.2, 0.05, "measured", False, None,
                   "local_response", 1.3685123456789, 64)),
        ("obs_b", ("measured", 12.0, 4.0, "measured", True, 3.0, "nominal_band", 1.5, 0)),
        ("obs_a", ("masked", None, None, "unavailable", False, None, "unavailable", None,
                   1 << 21)),
    ):  # fmt: skip
        await db.execute(insert, ids["job"], ids[obs], ids["source"], *values)
    return ids


async def _cleanup(db, tag):
    job_ids = [
        r[0]
        for r in await db.fetch(
            "SELECT job_id FROM comparison_job WHERE parameters->>'a23' LIKE $1", f"{tag}-%"
        )
    ]
    source_ids = [
        r[0]
        for r in await db.fetch(
            "SELECT DISTINCT source_id FROM source_measurement WHERE job_id = ANY($1::bigint[])",
            job_ids,
        )
    ]
    async with db.transaction():
        await db.execute("DELETE FROM source_measurement WHERE job_id = ANY($1::bigint[])", job_ids)
        await db.execute("DELETE FROM source WHERE source_id = ANY($1::bigint[])", source_ids)
        await db.execute("DELETE FROM comparison_job WHERE job_id = ANY($1::bigint[])", job_ids)
        await db.execute("DELETE FROM observation WHERE archive_id LIKE $1", f"level2_a23_{tag}_%")
        await db.execute("DELETE FROM spectral_band WHERE band_name = $1", f"a23-{tag}")
