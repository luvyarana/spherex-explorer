"""Persist a downloaded Level 2 archive product as an observation."""

from datetime import datetime

from astropy.io import fits

from spherex_reduction.archive import IngestManifest
from spherex_reduction.footprint_store import FootprintConnection, save_footprint
from spherex_reduction.observation_index import record_from_header
from spherex_reduction.persistence import DatabaseConnection, ObservationRow, insert_observation


class IngestConnection(DatabaseConnection, FootprintConnection):
    """Database operations needed for atomic product ingest."""


async def persist_archive_product(
    db: IngestConnection, manifest: IngestManifest, *, band_id: int
) -> int:
    """Read the IMAGE header and store it with the downloader's provenance."""
    with fits.open(manifest.local_path, memmap=True, lazy_load_hdus=True) as hdus:
        header = hdus["IMAGE"].header.copy()
    # The destination can have a different name from the archive product.
    record = record_from_header(manifest.archive_id, header)
    row = ObservationRow(
        **record.observation_row(),
        band_id=band_id,
        data_product="spectral_image",
        fits_uri=str(manifest.local_path),
        data_release=manifest.data_release,
        sha256=manifest.sha256,
        retrieved_at=datetime.fromisoformat(manifest.retrieved_at),
    )
    async with db.transaction():
        observation_id = await insert_observation(db, row)
        await save_footprint(db, observation_id, record.footprint)
    return observation_id
