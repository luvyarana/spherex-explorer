"""Tests for writing footprints to the v2.2 database (decision 8).

The unit tests use a fake connection. The integration test runs when
SPHEREX_TEST_DATABASE_URL points to a disposable PostgreSQL database already
upgraded to v2.2, and asyncpg is installed (see a2-persistence-contract.md).
"""

import asyncio
import os
from datetime import UTC, datetime
from uuid import uuid4

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from spherex_reduction.footprint import FootprintIndex, footprint_from_row, overlap
from spherex_reduction.footprint_store import regenerate_footprints, save_footprint
from spherex_reduction.observation_index import index_fits


def write_product(directory, name, ra, dec, n=256, scale=6.15 / 3600.0 * 2040 / 256):
    """A Level 2 product with a TAN WCS. The default is 256 x 256 pixels as
    large as SPHEREx's 2040 x 2040, so the footprint covers the same 3.5 degrees."""
    w = WCS(naxis=2)
    w.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    w.wcs.crval = [ra, dec]
    w.wcs.crpix = [(n + 1) / 2, (n + 1) / 2]
    w.wcs.cdelt = [-scale, scale]
    w.wcs.radesys = "ICRS"
    header = w.to_header()
    header["DATE-AVG"] = "2025-08-03T06:28:00.796"
    header["TIMESYS"] = "UTC"
    path = directory / f"{name}.fits"
    image = fits.ImageHDU(np.zeros((n, n), dtype=np.uint8), header=header, name="IMAGE")
    fits.HDUList([fits.PrimaryHDU(), image]).writeto(path)
    return path


class FakeDb:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.executed = []

    async def fetch(self, query, *args):
        return self.rows

    async def execute(self, query, *args):
        self.executed.append((query, args))
        return "OK"


def test_save_footprint_writes_all_seven_columns(tmp_path):
    record = index_fits(write_product(tmp_path, "level2_store_a", 10.0, 20.0, n=64))
    # the whole 64-pixel image (0.875 degrees across), not one pixel
    assert record.footprint.radius_deg == pytest.approx(0.875 / 2**0.5, rel=1e-2)
    db = FakeDb()
    asyncio.run(save_footprint(db, 7, record.footprint))
    ((query, args),) = db.executed
    assert query.startswith("INSERT INTO spatial_footprint (observation_id, vertex_ra_deg")
    assert args[0] == 7
    assert len(args) == 8
    assert len(args[1]) == len(args[2]) == 64
    assert args[7] == 16


def test_regeneration_skips_missing_files_and_reports_failures(tmp_path):
    good = write_product(tmp_path, "level2_good", 30.0, 0.0, n=64)
    broken = tmp_path / "level2_broken.fits"
    fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(np.zeros((4, 4)), name="IMAGE")]).writeto(broken)
    db = FakeDb(
        [
            (1, "level2_good", str(good)),
            (2, "level2_gone", str(tmp_path / "level2_gone.fits")),
            (3, "level2_broken", str(broken)),
        ]
    )
    report = asyncio.run(regenerate_footprints(db))
    assert report.regenerated == [1]
    assert report.missing_file == [(2, str(tmp_path / "level2_gone.fits"))]
    assert [i for i, _ in report.failed] == [3]
    ((query, args),) = db.executed
    assert "WHERE observation_id = $1 AND vertex_ra_deg IS NULL" in query
    assert args[0] == 1


def test_regeneration_keeps_the_stored_archive_id(tmp_path):
    renamed = write_product(tmp_path, "local-copy", 30.0, 0.0, n=64)
    db = FakeDb([(5, "level2_real_name", str(renamed))])
    report = asyncio.run(regenerate_footprints(db))
    assert report.regenerated == [5]


DSN = os.environ.get("SPHEREX_TEST_DATABASE_URL")


@pytest.mark.skipif(not DSN, reason="set SPHEREX_TEST_DATABASE_URL to a disposable v2.2 database")
def test_regenerated_footprints_and_sql_shortlist_against_postgres(tmp_path):
    asyncpg = pytest.importorskip("asyncpg")
    tag = uuid4().hex[:8]
    # pairs across RA 0, across the north pole, an ordinary pair, and a loner
    places = {
        "wrap_a": (359.0, 0.0),
        "wrap_b": (1.0, 0.0),
        "pole_a": (0.0, 89.0),
        "pole_b": (180.0, 89.0),
        "mid_a": (150.0, 30.0),
        "mid_b": (151.5, 30.5),
        "alone": (250.0, -40.0),
    }

    async def run():
        db = await asyncpg.connect(DSN)
        try:
            band = await db.fetchval(
                "INSERT INTO spectral_band (band_name, wavelength_min_um, wavelength_max_um) "
                "VALUES ($1, 1, 2) RETURNING band_id",
                f"fp-{tag}",
            )
            ids = {}
            for key, (ra, dec) in places.items():
                name = f"level2_fp_{tag}_{key}"
                path = write_product(tmp_path, name, ra, dec)
                ids[key] = await db.fetchval(
                    "INSERT INTO observation (archive_id, band_id, observation_time, "
                    "ra_center_deg, dec_center_deg, data_product, fits_uri) "
                    "VALUES ($1, $2, $3, $4, $5, 'spectral_image', $6) RETURNING observation_id",
                    name,
                    band,
                    datetime(2025, 8, 3, tzinfo=UTC),
                    ra,
                    dec,
                    str(path),
                )
                # a footprint stored before v2.2: flat sky_region only
                await db.execute(
                    "INSERT INTO spatial_footprint (observation_id, sky_region) "
                    "VALUES ($1, '((0,0),(1,0),(1,1))')",
                    ids[key],
                )
            mine = list(ids.values())
            first = await regenerate_footprints(db)
            assert set(mine) <= set(first.regenerated)
            again = await regenerate_footprints(db)
            assert not set(mine) & set(again.regenerated)  # nothing left to do

            rows = await db.fetch(
                "SELECT * FROM spatial_footprint WHERE observation_id = ANY($1::bigint[])", mine
            )
            index = FootprintIndex()
            for row in rows:
                index.add(row["observation_id"], footprint_from_row(row))
            exact = {frozenset((a, b)) for a, b, _ in index.pairs()}
            shortlist = {
                frozenset((r["observation_a"], r["observation_b"]))
                for r in await db.fetch("SELECT * FROM footprint_candidate_pairs()")
                if r["observation_a"] in mine and r["observation_b"] in mine
            }
            expected = {
                frozenset((ids["wrap_a"], ids["wrap_b"])),
                frozenset((ids["pole_a"], ids["pole_b"])),
                frozenset((ids["mid_a"], ids["mid_b"])),
            }
            assert exact == expected
            assert exact <= shortlist  # SQL never misses a real overlap
            stored = footprint_from_row(
                next(r for r in rows if r["observation_id"] == ids["wrap_a"])
            )
            direct = index_fits(tmp_path / f"level2_fp_{tag}_wrap_a.fits").footprint
            assert overlap(stored, direct).fraction_of_a == pytest.approx(1.0, abs=1e-9)
        finally:
            await db.execute(
                "DELETE FROM observation WHERE archive_id LIKE $1", f"level2_fp_{tag}_%"
            )
            await db.execute("DELETE FROM spectral_band WHERE band_name = $1", f"fp-{tag}")
            await db.close()

    asyncio.run(run())
