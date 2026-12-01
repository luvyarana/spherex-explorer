"""Write sky footprints to the v2.2 ``spatial_footprint`` table (decision 8).

``save_footprint`` stores the footprint of a newly ingested observation; call it
in the same transaction as the observation insert. ``regenerate_footprints``
fills the spherical columns of footprints stored before v2.2, which only have
the flat ``sky_region``, by reading each product's IMAGE header again.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from astropy.io import fits

from .footprint import Footprint, footprint_row
from .observation_index import record_from_header

_COLUMNS = (
    "vertex_ra_deg",
    "vertex_dec_deg",
    "centre_x",
    "centre_y",
    "centre_z",
    "cap_radius_deg",
    "samples_per_edge",
)


class FootprintConnection(Protocol):
    """The subset of an asyncpg connection used here."""

    async def fetch(self, query: str, *args: object) -> list: ...

    async def execute(self, query: str, *args: object) -> str: ...


async def save_footprint(
    db: FootprintConnection, observation_id: int, footprint: Footprint
) -> None:
    """Insert the footprint of one observation. A second footprint for it fails."""
    row = footprint_row(footprint)
    placeholders = ", ".join(f"${i}" for i in range(2, len(_COLUMNS) + 2))
    await db.execute(
        f"INSERT INTO spatial_footprint (observation_id, {', '.join(_COLUMNS)}) "
        f"VALUES ($1, {placeholders})",
        observation_id,
        *(row[c] for c in _COLUMNS),
    )


def _read_image_header(path: str) -> fits.Header:
    with fits.open(path, memmap=True, lazy_load_hdus=True) as hdus:
        return hdus["IMAGE"].header.copy()


@dataclass
class RegenerationReport:
    regenerated: list[int] = field(default_factory=list)
    missing_file: list[tuple[int, str]] = field(default_factory=list)
    failed: list[tuple[int, str]] = field(default_factory=list)


async def regenerate_footprints(
    db: FootprintConnection,
    read_header: Callable[[str], fits.Header] = _read_image_header,
) -> RegenerationReport:
    """Fill the spherical columns of every footprint that lacks them.

    The outline is rebuilt from the product's FITS WCS, found through
    ``observation.fits_uri``. The stored ``archive_id`` is kept (a local file
    may have been renamed). Rows that already have an outline are never
    touched, so running this twice changes nothing the second time. Missing
    files and unreadable headers are reported, not raised, so one bad file
    does not stop the rest.
    """
    report = RegenerationReport()
    rows = await db.fetch(
        "SELECT f.observation_id, o.archive_id, o.fits_uri "
        "FROM spatial_footprint f JOIN observation o USING (observation_id) "
        "WHERE f.vertex_ra_deg IS NULL ORDER BY f.observation_id"
    )
    assignments = ", ".join(f"{c} = ${i}" for i, c in enumerate(_COLUMNS, start=2))
    for observation_id, archive_id, fits_uri in rows:
        if not Path(fits_uri).is_file():
            report.missing_file.append((observation_id, fits_uri))
            continue
        try:
            record = record_from_header(archive_id, read_header(fits_uri))
        except (OSError, KeyError, ValueError) as error:
            report.failed.append((observation_id, f"{type(error).__name__}: {error}"))
            continue
        row = footprint_row(record.footprint)
        await db.execute(
            f"UPDATE spatial_footprint SET {assignments} "
            "WHERE observation_id = $1 AND vertex_ra_deg IS NULL",
            observation_id,
            *(row[c] for c in _COLUMNS),
        )
        report.regenerated.append(observation_id)
    return report
