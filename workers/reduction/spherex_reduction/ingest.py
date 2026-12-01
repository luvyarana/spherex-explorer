"""Persist a downloaded Level 2 archive product as a v2 observation."""

from datetime import UTC, datetime

from spherex_reduction.archive import IngestManifest
from spherex_reduction.fits_reader import read_observation
from spherex_reduction.persistence import DatabaseConnection, ObservationRecord, insert_observation
from spherex_reduction.wcs import celestial_wcs, observation_midpoint, pixel_to_sky


async def persist_archive_product(
    db: DatabaseConnection, manifest: IngestManifest, *, band_id: int
) -> int:
    """Read FITS metadata and store it with the downloader's provenance."""
    observation = read_observation(manifest.local_path)
    header = observation.science_header
    midpoint = observation_midpoint(header)
    height, width = observation.science.shape
    center = pixel_to_sky(celestial_wcs(header), (width - 1) / 2, (height - 1) / 2)
    return await insert_observation(
        db,
        ObservationRecord(
            archive_id=manifest.archive_id,
            band_id=band_id,
            observation_time=midpoint.utc.to_datetime(timezone=UTC),
            ra_center_deg=float(center.ra.deg),
            dec_center_deg=float(center.dec.deg),
            data_product="spectral_image",
            fits_uri=str(manifest.local_path),
            data_release=manifest.data_release,
            sha256=manifest.sha256,
            retrieved_at=datetime.fromisoformat(manifest.retrieved_at),
            native_time=header["DATE-AVG"],
            native_time_scale=midpoint.scale,
        ),
    )
