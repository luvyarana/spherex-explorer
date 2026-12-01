"""Export stored measurements as CSV with a provenance manifest (tracker task A23).

An export is a directory with two files:

* ``measurements.csv``: one row per stored ``source_measurement``, values
  copied exactly as stored. Floats are written in their shortest round-trip
  form, so reading the CSV back gives the identical numbers. Masked and
  no-coverage rows are kept, with an empty flux, so gaps stay visible.
* ``manifest.json``: the format version, the software version, the exported
  target, every column with its unit, the CSV's SHA-256 and row count, the
  jobs that produced the rows (type, parameters, execution signature) and the
  input observations, each with its archive ID and SHA-256.

``export_measurements`` exports every measurement of one source or one track
from the database, refusing if any input observation lacks a SHA-256 (as
task 29). Only stored records are read. Display transforms (task 11) never touch an
export: a stretch changes how an image looks, not a measured value.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from . import __version__
from .api_store import ApiConnection, InputFile, NotResolvable, UnknownKind, resolve

FORMAT_VERSION = "1.0"
CSV_NAME = "measurements.csv"
MANIFEST_NAME = "manifest.json"


@dataclass(frozen=True)
class Column:
    name: str
    type: str  # "uuid", "text", "time", "float", "int" or "bool"
    unit: str | None
    description: str


COLUMNS: tuple[Column, ...] = (
    Column("measurement_id", "uuid", None, "public ID of the measurement"),
    Column("target_kind", "text", None, "'source' (fixed) or 'track' (moving object)"),
    Column("target_id", "uuid", None, "public ID of the source or track"),
    Column("observation_id", "uuid", None, "public ID of the observation measured"),
    Column("archive_id", "text", None, "archive product name of that observation"),
    Column("observation_time_utc", "time", "UTC", "mid-exposure time, ISO 8601"),
    Column("band_name", "text", None, "spectral band of the observation"),
    Column("plane_selector", "text", None, "image plane measured"),
    Column("job_id", "uuid", None, "public ID of the job that measured it"),
    Column("method", "text", None, "aperture, psf, forced_fixed or forced_track"),
    Column("ra_deg", "float", "deg", "ICRS right ascension measured at"),
    Column("dec_deg", "float", "deg", "ICRS declination measured at"),
    Column("aperture_radius_pix", "float", "pix", "aperture radius, if any"),
    Column("value_status", "text", None, "measured, masked or no_coverage"),
    Column("flux", "float", "uJy", "signed flux density; empty unless measured"),
    Column("flux_uncertainty", "float", "uJy", "1-sigma; empty if unavailable"),
    Column("flux_unit", "text", None, "unit of flux and flux_uncertainty as stored"),
    Column("uncertainty_status", "text", None, "measured or unavailable"),
    Column("is_upper_limit", "bool", None, "true if flux is an upper limit"),
    Column("limit_sigma", "float", None, "significance of an upper limit"),
    Column("wavelength_source", "text", None, "local_response, nominal_band or unavailable"),
    Column("effective_wavelength_um", "float", "um", "effective wavelength, if known"),
    Column("quality_flags", "int", None, "quality bit mask (task 9)"),
)
COLUMN_NAMES = tuple(c.name for c in COLUMNS)


@dataclass(frozen=True)
class ExportJob:
    public_id: uuid.UUID
    job_type: str
    parameters: Mapping[str, object]
    execution_signature: str | None


class ExportMismatch(ValueError):
    """An export directory does not match its manifest."""


def _cell(column: Column, value: object) -> str:
    if value is None:
        return ""
    if column.type == "float":
        return repr(float(value))  # shortest text that reads back to the same float
    if column.type == "bool":
        return "true" if value else "false"
    if column.type == "time":
        if not isinstance(value, datetime) or value.tzinfo is None:
            raise ValueError(f"{column.name} must be a timezone-aware datetime")
        return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
    return str(value)


def _parse(column: Column, text: str) -> object:
    if text == "":
        return None
    if column.type == "float":
        return float(text)
    if column.type == "int":
        return int(text)
    if column.type == "bool":
        return {"true": True, "false": False}[text]
    if column.type == "uuid":
        return uuid.UUID(text)
    if column.type == "time":
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    return text


def csv_text(rows: Sequence[Mapping[str, object]]) -> str:
    """The CSV for these rows, in the given order (columns as ``COLUMNS``)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMN_NAMES)
    for row in rows:
        missing = set(COLUMN_NAMES) - set(row)
        if missing:
            raise ValueError(f"row is missing columns: {', '.join(sorted(missing))}")
        writer.writerow(_cell(c, row[c.name]) for c in COLUMNS)
    return out.getvalue()


def write_export(
    out_dir: str | Path,
    *,
    target_kind: str,
    target_id: uuid.UUID,
    rows: Sequence[Mapping[str, object]],
    jobs: Sequence[ExportJob],
    inputs: Sequence[InputFile],
    created_at: datetime,
) -> dict:
    """Write ``measurements.csv`` and ``manifest.json``; return the manifest."""
    if not inputs:
        raise ValueError("an export must name its input observations")
    if any(not f.sha256 for f in inputs):
        raise ValueError("every input observation needs a SHA-256")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    data = csv_text(rows).encode()
    (out_dir / CSV_NAME).write_bytes(data)
    manifest = {
        "format_version": FORMAT_VERSION,
        "created_at_utc": _cell(Column("created_at", "time", None, ""), created_at),
        "software": {"package": "spherex_reduction", "version": __version__},
        "target": {"kind": target_kind, "public_id": str(target_id)},
        "files": [
            {"path": CSV_NAME, "sha256": hashlib.sha256(data).hexdigest(), "rows": len(rows)}
        ],
        "columns": [
            {"name": c.name, "type": c.type, "unit": c.unit, "description": c.description}
            for c in COLUMNS
        ],
        "jobs": [
            {
                "public_id": str(j.public_id),
                "job_type": j.job_type,
                "parameters": dict(j.parameters),
                "execution_signature": j.execution_signature,
            }
            for j in sorted(jobs, key=lambda j: str(j.public_id))
        ],
        "inputs": [
            {"public_id": str(f.public_id), "archive_id": f.archive_id, "sha256": f.sha256}
            for f in sorted(inputs, key=lambda f: f.archive_id)
        ],
        "display_transforms": "none: values are copied from stored measurements",
    }
    (out_dir / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def read_export(out_dir: str | Path) -> tuple[dict, list[dict[str, object]]]:
    """Read an export back, checking it against its manifest."""
    out_dir = Path(out_dir)
    manifest = json.loads((out_dir / MANIFEST_NAME).read_text())
    if manifest.get("format_version") != FORMAT_VERSION:
        raise ExportMismatch(f"unsupported format version {manifest.get('format_version')!r}")
    (entry,) = manifest["files"]
    data = (out_dir / entry["path"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise ExportMismatch(f"{entry['path']} does not match the SHA-256 in the manifest")
    reader = csv.reader(io.StringIO(data.decode()))
    header = next(reader)
    if tuple(header) != COLUMN_NAMES:
        raise ExportMismatch("the CSV columns do not match this format version")
    rows = [
        {c.name: _parse(c, text) for c, text in zip(COLUMNS, line, strict=True)} for line in reader
    ]
    if len(rows) != entry["rows"]:
        raise ExportMismatch("the CSV row count does not match the manifest")
    return manifest, rows


#: exportable targets -> measurement column naming them
EXPORT_KINDS: dict[str, str] = {"source": "source_id", "track": "track_id"}

_ROWS = """
SELECT m.public_id AS measurement_id,
       CASE WHEN m.source_id IS NOT NULL THEN 'source' ELSE 'track' END AS target_kind,
       coalesce(s.public_id, t.public_id) AS target_id,
       o.public_id AS observation_id, o.archive_id,
       o.observation_time AS observation_time_utc, b.band_name, m.plane_selector,
       j.public_id AS job_id, m.method, m.ra_deg, m.dec_deg, m.aperture_radius_pix,
       m.value_status, m.flux, m.flux_uncertainty, m.flux_unit, m.uncertainty_status,
       m.is_upper_limit, m.limit_sigma, m.wavelength_source, m.effective_wavelength_um,
       m.quality_flags
  FROM source_measurement m
  JOIN observation o ON o.observation_id = m.observation_id
  JOIN spectral_band b ON b.band_id = o.band_id
  JOIN comparison_job j ON j.job_id = m.job_id
  LEFT JOIN source s ON s.source_id = m.source_id
  LEFT JOIN candidate_track t ON t.track_id = m.track_id
 WHERE m.{key} = $1
 ORDER BY o.observation_time, o.archive_id, m.measurement_id
"""

_JOBS = """
SELECT public_id, job_type, parameters, execution_signature FROM comparison_job
 WHERE job_id IN (SELECT job_id FROM source_measurement WHERE {key} = $1)
"""

_INPUTS = """
SELECT DISTINCT o.public_id, o.archive_id, o.sha256
  FROM comparison_input ci JOIN observation o ON o.observation_id = ci.observation_id
 WHERE ci.job_id IN (SELECT job_id FROM source_measurement WHERE {key} = $1)
 ORDER BY o.archive_id
"""


async def export_measurements(
    db: ApiConnection,
    kind: str,
    public_id: object,
    out_dir: str | Path,
    *,
    created_at: datetime | None = None,
) -> dict:
    """Export every stored measurement of one source or track; return the manifest.

    Raises ``UnknownKind`` for other kinds, ``LookupError`` if the target does
    not exist, and ``NotResolvable`` if it has no measurements or an input
    observation has no SHA-256.
    """
    if kind not in EXPORT_KINDS:
        raise UnknownKind(f"measurements are exported per source or track, not {kind!r}")
    internal = await resolve(db, kind, public_id)
    if internal is None:
        raise LookupError(f"no {kind} with public ID {public_id}")
    key = EXPORT_KINDS[kind]
    rows = [dict(r) for r in await db.fetch(_ROWS.format(key=key), internal)]
    if not rows:
        raise NotResolvable(f"{kind} {public_id} has no measurements")
    inputs = await db.fetch(_INPUTS.format(key=key), internal)
    missing = [r[1] for r in inputs if r[2] is None]
    if missing:
        raise NotResolvable(f"inputs without a SHA-256: {', '.join(missing)}")
    jobs = [
        ExportJob(r[0], r[1], json.loads(r[2]) if isinstance(r[2], str) else dict(r[2]), r[3])
        for r in await db.fetch(_JOBS.format(key=key), internal)
    ]
    return write_export(
        out_dir,
        target_kind=kind,
        target_id=rows[0]["target_id"],
        rows=rows,
        jobs=jobs,
        inputs=[InputFile(r[0], r[1], r[2]) for r in inputs],
        created_at=created_at or datetime.now(UTC),
    )
