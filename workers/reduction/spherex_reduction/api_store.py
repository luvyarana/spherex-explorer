"""Database access for the API: opaque IDs and export provenance (task 29).

* **Opaque IDs.** The API only ever sees ``public_id`` UUIDs (schema decision 4).
  ``resolve`` turns a public ID into the internal key for one named KIND of
  record, and ``public_id_of`` goes the other way. A UUID of one kind never
  resolves as another, and integers or malformed strings are refused before
  any query.
* **Distinct kinds.** Residual evidence (``difference_residual``), epoch
  detections, track membership and calibrated measurements are different
  tables and stay different here. Residuals have no public ID and are never
  exported on their own; they are reached only through their artifact.
* **Export provenance.** ``export_inputs`` resolves any exported record to the
  observations it was derived from, each with its archive ID and SHA-256. An
  export is refused if any input lacks a SHA-256, so every export names
  immutable inputs.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol

#: API kind -> (table, internal key column). Only these are exposed.
KINDS: dict[str, tuple[str, str]] = {
    "observation": ("observation", "observation_id"),
    "job": ("comparison_job", "job_id"),
    "artifact": ("processing_artifact", "artifact_id"),
    "detection": ("detection", "detection_id"),
    "track": ("candidate_track", "track_id"),
    "review": ("candidate_review", "review_id"),
    "source": ("source", "source_id"),
    "measurement": ("source_measurement", "measurement_id"),
}

# The jobs each kind of record was derived from (internal key = $1).
_JOBS: dict[str, str] = {
    "observation": "SELECT NULL::bigint WHERE false",
    "job": "SELECT $1::bigint",
    "artifact": "SELECT job_id FROM processing_artifact WHERE artifact_id = $1",
    "detection": "SELECT job_id FROM detection WHERE detection_id = $1",
    "track": "SELECT d.job_id FROM track_detection td JOIN detection d USING (detection_id) "
    "WHERE td.track_id = $1",
    "review": "SELECT d.job_id FROM candidate_review r JOIN track_detection td USING (track_id) "
    "JOIN detection d USING (detection_id) WHERE r.review_id = $1",
    "source": "SELECT job_id FROM source_measurement WHERE source_id = $1",
    "measurement": "SELECT job_id FROM source_measurement WHERE measurement_id = $1",
}


class ApiConnection(Protocol):
    """The subset of an asyncpg connection used here."""

    async def fetchval(self, query: str, *args: object): ...

    async def fetch(self, query: str, *args: object) -> list: ...


class UnknownKind(ValueError):
    """The API does not expose this kind of record."""


class NotResolvable(ValueError):
    """An export's inputs cannot all be named by an immutable hash."""


@dataclass(frozen=True)
class InputFile:
    public_id: uuid.UUID
    archive_id: str
    sha256: str


def _table(kind: str) -> tuple[str, str]:
    try:
        return KINDS[kind]
    except KeyError:
        raise UnknownKind(f"not an API kind: {kind!r}") from None


def parse_public_id(value: object) -> uuid.UUID:
    """A UUID from the API, refusing integers, row numbers and malformed text."""
    if isinstance(value, uuid.UUID):
        return value
    if not isinstance(value, str):
        raise ValueError("a public ID must be a UUID string")
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        raise ValueError(f"not a UUID: {value!r}") from None
    if str(parsed) != value.lower():  # canonical form only (no braces or URN prefix)
        raise ValueError(f"not a canonical UUID: {value!r}")
    return parsed


async def resolve(db: ApiConnection, kind: str, public_id: object) -> int | None:
    """Internal key of the ``kind`` record with this public ID, or None."""
    table, key = _table(kind)
    return await db.fetchval(
        f"SELECT {key} FROM {table} WHERE public_id = $1", parse_public_id(public_id)
    )


async def public_id_of(db: ApiConnection, kind: str, internal_id: int) -> uuid.UUID | None:
    """Public ID of a record, for building API responses."""
    table, key = _table(kind)
    return await db.fetchval(f"SELECT public_id FROM {table} WHERE {key} = $1", internal_id)


async def export_inputs(db: ApiConnection, kind: str, public_id: object) -> list[InputFile]:
    """The input observations of an exported record, each with its SHA-256.

    Raises ``LookupError`` if the record does not exist and ``NotResolvable``
    if any input has no SHA-256 (or the record has no inputs at all).
    """
    internal = await resolve(db, kind, public_id)
    if internal is None:
        raise LookupError(f"no {kind} with public ID {public_id}")
    if kind == "observation":
        where = "o.observation_id = $1"
    else:
        where = (
            "o.observation_id IN (SELECT ci.observation_id FROM comparison_input ci "
            f"WHERE ci.job_id IN ({_JOBS[kind]}))"
        )
    rows = await db.fetch(
        f"SELECT DISTINCT o.public_id, o.archive_id, o.sha256 FROM observation o WHERE {where} "
        "ORDER BY o.archive_id",
        internal,
    )
    if not rows:
        raise NotResolvable(f"{kind} {public_id} has no input observations")
    missing = [r[1] for r in rows if r[2] is None]
    if missing:
        raise NotResolvable(f"inputs without a SHA-256: {', '.join(missing)}")
    return [InputFile(r[0], r[1], r[2]) for r in rows]
