import asyncio
import hashlib
import os
from dataclasses import replace
from datetime import UTC, datetime
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from spherex_reduction import archive
from spherex_reduction.ingest import persist_archive_product


def test_downloaded_fits_and_manifest_round_trip(monkeypatch, tmp_path):
    dsn = os.environ.get("SPHEREX_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("set SPHEREX_TEST_DATABASE_URL to a disposable PostgreSQL v2.2 database")
    import asyncpg

    name = f"level2_{uuid4().hex}"
    url = f"https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/{name}.fits"
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [120, 30]
    wcs.wcs.crpix = [3, 2]
    wcs.wcs.cdelt = [-0.002, 0.002]
    header = wcs.to_header()
    header["DATE-AVG"] = "2025-08-03T06:28:00"
    header["TIMESYS"] = "UTC"
    buffer = BytesIO()
    fits.HDUList(
        [fits.PrimaryHDU(), fits.ImageHDU(np.ones((3, 5)), header=header, name="IMAGE")]
    ).writeto(buffer)
    payload = buffer.getvalue()
    response = BytesIO(payload)
    response.headers = {"Content-Length": str(len(payload))}
    opener = MagicMock()
    opener.open.return_value = response
    monkeypatch.setattr(archive, "build_opener", lambda handler: opener)
    target = tmp_path / "local-copy.fits"
    manifest = archive.download_product(url, target, max_bytes=len(payload))
    assert target.read_bytes() == payload

    async def verify():
        db = await asyncpg.connect(dsn)
        try:
            transaction = db.transaction()
            await transaction.start()
            try:
                band_id = await db.fetchval(
                    """
                    INSERT INTO spectral_band (band_name, wavelength_min_um, wavelength_max_um)
                    VALUES ($1, 1, 2) RETURNING band_id
                    """,
                    name,
                )
                observation_id = await persist_archive_product(db, manifest, band_id=band_id)
                row = await db.fetchrow(
                    "SELECT * FROM observation WHERE observation_id = $1", observation_id
                )
                assert row["archive_id"] == name
                assert row["data_release"] == "dr1"
                assert row["fits_uri"] == str(target)
                assert row["sha256"] == hashlib.sha256(payload).hexdigest()
                assert row["retrieved_at"] == datetime.fromisoformat(manifest.retrieved_at)
                assert row["observation_time"] == datetime(2025, 8, 3, 6, 28, tzinfo=UTC)
                assert row["native_time"] == header["DATE-AVG"]
                assert row["native_time_scale"] == "utc"
                assert row["ra_center_deg"] == pytest.approx(120)
                assert row["dec_center_deg"] == pytest.approx(30)
                assert row["band_id"] == band_id
                footprint = await db.fetchrow(
                    "SELECT * FROM spatial_footprint WHERE observation_id = $1", observation_id
                )
                assert len(footprint["vertex_ra_deg"]) == 4 * footprint["samples_per_edge"]
                assert len(footprint["vertex_dec_deg"]) == len(footprint["vertex_ra_deg"])
                assert footprint["cap_radius_deg"] > 0

                failing_manifest = replace(manifest, archive_id=f"{name}_rollback")
                with monkeypatch.context() as patch:
                    patch.setattr(
                        "spherex_reduction.ingest.save_footprint",
                        AsyncMock(side_effect=RuntimeError("footprint write failed")),
                    )
                    with pytest.raises(RuntimeError, match="footprint write failed"):
                        await persist_archive_product(db, failing_manifest, band_id=band_id)
                assert not await db.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM observation WHERE archive_id = $1)",
                    failing_manifest.archive_id,
                )
            finally:
                await transaction.rollback()
        finally:
            await db.close()

    asyncio.run(verify())
