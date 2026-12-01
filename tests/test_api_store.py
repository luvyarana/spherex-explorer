"""Tests for API IDs and export provenance (task 29).

The unit tests need no database. The integration test runs when
SPHEREX_TEST_DATABASE_URL points to a disposable PostgreSQL database upgraded
to v2.2 and asyncpg is installed (see a2-persistence-contract.md).
"""

import asyncio
import os
import uuid

import pytest

from spherex_reduction.api_store import (
    KINDS,
    NotResolvable,
    UnknownKind,
    export_inputs,
    parse_public_id,
    resolve,
)

U = "12345678-1234-5678-1234-567812345678"


@pytest.mark.parametrize(
    "value", [1, "1", "42", "", "not-a-uuid", "{" + U + "}", "urn:uuid:" + U, None, 3.5]
)
def test_non_uuid_ids_are_refused(value):
    with pytest.raises(ValueError):
        parse_public_id(value)


def test_canonical_uuid_is_accepted_in_either_case():
    u = uuid.uuid4()
    assert parse_public_id(str(u)) == u
    assert parse_public_id(str(u).upper()) == u
    assert parse_public_id(u) == u


def test_unknown_kinds_are_refused_before_any_query():
    class NoDb:
        async def fetchval(self, *args):
            raise AssertionError("no query should run")

    for kind in ("residual", "difference_residual", "track_detection", "observation; DROP TABLE x"):
        with pytest.raises(UnknownKind):
            asyncio.run(resolve(NoDb(), kind, str(uuid.uuid4())))


def test_residuals_and_link_tables_are_not_api_kinds():
    tables = {table for table, _ in KINDS.values()}
    assert not {"difference_residual", "residual_detection", "track_detection"} & tables
    assert len(KINDS) == 8  # the eight tables with public_id (decision 4)


DSN = os.environ.get("SPHEREX_TEST_DATABASE_URL")


@pytest.mark.skipif(not DSN, reason="set SPHEREX_TEST_DATABASE_URL to a disposable v2.2 database")
def test_round_trips_distinct_kinds_and_export_hashes_against_postgres():
    asyncpg = pytest.importorskip("asyncpg")
    tag = uuid.uuid4().hex[:8]
    sha = {"a": "a" * 64, "b": "b" * 64}

    async def run():
        db = await asyncpg.connect(DSN)
        try:
            ids = await _scene(db, tag, sha)
            public = {
                kind: await db.fetchval(
                    f"SELECT public_id FROM {KINDS[kind][0]} WHERE {KINDS[kind][1]} = $1", ids[kind]
                )
                for kind in KINDS
            }
            # 1. round trips, and no cross-kind resolution
            for kind, pid in public.items():
                assert await resolve(db, kind, str(pid)) == ids[kind]
                for other in KINDS:
                    if other != kind:
                        assert await resolve(db, other, str(pid)) is None
            assert await resolve(db, "detection", str(uuid.uuid4())) is None

            # 2. every export resolves to both input files' hashes
            expected = [(f"level2_t29_{tag}_a", sha["a"]), (f"level2_t29_{tag}_b", sha["b"])]
            for kind in (
                "job",
                "artifact",
                "detection",
                "track",
                "review",
                "source",
                "measurement",
            ):
                files = await export_inputs(db, kind, str(public[kind]))
                assert [(f.archive_id, f.sha256) for f in files] == expected, kind
            (own,) = await export_inputs(db, "observation", str(public["observation"]))
            assert own.sha256 == sha["a"]

            # 3. residual evidence stays distinct: reached only through its artifact
            residual_artifact = await db.fetchval(
                "SELECT artifact_id FROM difference_residual WHERE residual_id = $1",
                ids["residual"],
            )
            assert residual_artifact == ids["artifact"]
            supported = await db.fetchval(
                "SELECT detection_id FROM residual_detection WHERE residual_id = $1",
                ids["residual"],
            )
            assert supported == ids["detection"]
            members = await db.fetch(
                "SELECT detection_id FROM track_detection WHERE track_id = $1", ids["track"]
            )
            assert {r[0] for r in members} == {ids["detection"], ids["detection_b"]}

            # 4. an input without a hash makes the export unresolvable
            await db.execute(
                "UPDATE observation SET sha256 = NULL WHERE observation_id = $1", ids["obs_b"]
            )
            with pytest.raises(NotResolvable, match=f"level2_t29_{tag}_b"):
                await export_inputs(db, "track", str(public["track"]))
            with pytest.raises(LookupError):
                await export_inputs(db, "track", str(uuid.uuid4()))
        finally:
            await _cleanup(db, tag)
            await db.close()

    asyncio.run(run())


async def _scene(db, tag, sha):
    """Two observations, a comparison with detections, a track with a review, a
    difference artifact with residual evidence, and a measured source."""
    ids = {}
    band = await db.fetchval(
        "INSERT INTO spectral_band (band_name, wavelength_min_um, wavelength_max_um) "
        "VALUES ($1, 1, 2) RETURNING band_id",
        f"t29-{tag}",
    )
    for key in ("a", "b"):
        ids[f"obs_{key}"] = await db.fetchval(
            "INSERT INTO observation (archive_id, band_id, observation_time, ra_center_deg, "
            "dec_center_deg, data_product, fits_uri, sha256) "
            "VALUES ($1, $2, now(), 10, 10, 'spectral_image', $3, $4) RETURNING observation_id",
            f"level2_t29_{tag}_{key}",
            band,
            f"/d/t29_{key}.fits",
            sha[key],
        )
    ids["observation"] = ids["obs_a"]
    for job_type, key in (("comparison", "job"), ("measurement", "mjob")):
        ids[key] = await db.fetchval(
            "INSERT INTO comparison_job (job_type, parameters) "
            "VALUES ($1, $2::jsonb) RETURNING job_id",
            job_type,
            f'{{"t29": "{tag}-{key}"}}',
        )
        for order, obs in enumerate(("obs_a", "obs_b"), start=1):
            await db.execute(
                "INSERT INTO comparison_input (job_id, observation_id, input_order) "
                "VALUES ($1, $2, $3)",
                ids[key],
                ids[obs],
                order,
            )
    for key, obs in (("detection", "obs_a"), ("detection_b", "obs_b")):
        ids[key] = await db.fetchval(
            "INSERT INTO detection (job_id, observation_id, x_pixel, y_pixel, flux, "
            "flux_uncertainty, positional_uncertainty) "
            "VALUES ($1, $2, 10, 10, 5, 1, 0.2) RETURNING detection_id",
            ids["job"],
            ids[obs],
        )
    ids["track"] = await db.fetchval(
        "INSERT INTO candidate_track DEFAULT VALUES RETURNING track_id"
    )
    for key, obs in (("detection", "obs_a"), ("detection_b", "obs_b")):
        await db.execute(
            "INSERT INTO track_detection (track_id, detection_id, observation_id) "
            "VALUES ($1, $2, $3)",
            ids["track"],
            ids[key],
            ids[obs],
        )
    ids["review"] = await db.fetchval(
        "INSERT INTO candidate_review (track_id, reviewer, decision, rationale) "
        "VALUES ($1, 'tester', 'inconclusive', 'task 29') RETURNING review_id",
        ids["track"],
    )
    ids["artifact"] = await db.fetchval(
        "INSERT INTO processing_artifact (job_id, artifact_type, storage_uri, sha256) "
        "VALUES ($1, 'difference_fits', $2, $3) RETURNING artifact_id",
        ids["job"],
        f"/o/t29_{tag}.fits",
        "c" * 64,
    )
    ids["residual"] = await db.fetchval(
        "INSERT INTO difference_residual (artifact_id, job_id, artifact_type, x_pixel, y_pixel, "
        "peak_z, npix) VALUES ($1, $2, 'difference_fits', 10, 10, 6.5, 9) RETURNING residual_id",
        ids["artifact"],
        ids["job"],
    )
    await db.execute(
        "INSERT INTO residual_detection (residual_id, detection_id, job_id) VALUES ($1, $2, $3)",
        ids["residual"],
        ids["detection"],
        ids["job"],
    )
    ids["source"] = await db.fetchval(
        "INSERT INTO source (ra_deg, dec_deg) VALUES (10, 10) RETURNING source_id"
    )
    ids["measurement"] = await db.fetchval(
        "INSERT INTO source_measurement (job_id, observation_id, source_id, method, ra_deg, "
        "dec_deg, flux, flux_uncertainty, flux_unit) "
        "VALUES ($1, $2, $3, 'aperture', 10, 10, 4.2, 0.5, 'uJy') RETURNING measurement_id",
        ids["mjob"],
        ids["obs_a"],
        ids["source"],
    )
    return ids


async def _cleanup(db, tag):
    jobs = await db.fetch(
        "SELECT job_id FROM comparison_job WHERE parameters->>'t29' LIKE $1", f"{tag}-%"
    )
    job_ids = [r[0] for r in jobs]
    tracks = await db.fetch(
        "SELECT DISTINCT td.track_id FROM track_detection td JOIN detection d USING (detection_id) "
        "WHERE d.job_id = ANY($1::bigint[])",
        job_ids,
    )
    track_ids = [r[0] for r in tracks]
    sources = await db.fetch(
        "SELECT DISTINCT source_id FROM source_measurement WHERE job_id = ANY($1::bigint[])",
        job_ids,
    )
    source_ids = [r[0] for r in sources]
    async with db.transaction():
        await db.execute("SET LOCAL session_replication_role = replica")  # reviews are append-only
        await db.execute(
            "DELETE FROM candidate_review WHERE track_id = ANY($1::bigint[])", track_ids
        )
        await db.execute("DELETE FROM source_measurement WHERE job_id = ANY($1::bigint[])", job_ids)
        await db.execute("DELETE FROM source WHERE source_id = ANY($1::bigint[])", source_ids)
        await db.execute(
            "DELETE FROM track_detection WHERE track_id = ANY($1::bigint[])", track_ids
        )
        await db.execute(
            "DELETE FROM candidate_track WHERE track_id = ANY($1::bigint[])", track_ids
        )
        await db.execute("DELETE FROM comparison_job WHERE job_id = ANY($1::bigint[])", job_ids)
        await db.execute("DELETE FROM observation WHERE archive_id LIKE $1", f"level2_t29_{tag}_%")
        await db.execute("DELETE FROM spectral_band WHERE band_name = $1", f"t29-{tag}")
