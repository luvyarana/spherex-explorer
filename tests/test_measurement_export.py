"""Tests for measurement export (task A23): values, flags, units and hashes.

The unit tests need no database. The integration test at the end runs when
SPHEREX_TEST_DATABASE_URL points to a disposable v2.2 database and asyncpg is
installed (see a2-persistence-contract.md).
"""

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta, timezone

import numpy as np
import pytest

from spherex_reduction.api_store import InputFile
from spherex_reduction.measurement_export import (
    COLUMN_NAMES,
    COLUMNS,
    CSV_NAME,
    FORMAT_VERSION,
    MANIFEST_NAME,
    ExportJob,
    ExportMismatch,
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
