-- =====================================================================
-- SPHEREx Explorer — schema v2.2 (PostgreSQL 13+, NO extensions)
-- Upgrade applied ON TOP of schema.sql + schema_v2_additions.sql +
-- schema_v21_additions.sql. Undo with schema_v22_rollback.sql.
-- Implements decision 8 in docs/database/assumptions.md, agreed with
-- Sainy on 1 December 2026: footprints are stored on the sphere.
--
-- spatial_footprint.sky_region is a flat (RA, Dec) polygon: it breaks for
-- images crossing RA 0/360 and near the poles. v2.2 adds:
--   * the outline vertices, in order, as RA and Dec arrays (degrees);
--   * the outline centre as a unit vector (centre_x, centre_y, centre_z);
--   * the bounding-cap radius (largest centre-to-vertex angle, degrees);
--   * samples_per_edge, recording how the outline was sampled.
-- These are exactly the fields workers/reduction/spherex_reduction/
-- footprint.py computes (task A10). SQL shortlists candidate overlaps
-- with the cap test (footprint_candidates, footprint_candidate_pairs);
-- footprint.py decides the exact overlap.
--
-- Existing rows keep their sky_region and get NULL new columns: their
-- outline can only be rebuilt from the FITS WCS, so the upgrade does not
-- guess. Such rows "need regeneration" (see the query at the end).
-- sky_region becomes optional and is retired in a later version, once
-- every footprint is regenerated and nothing reads it.
-- =====================================================================

BEGIN;

LOCK TABLE spatial_footprint IN SHARE ROW EXCLUSIVE MODE;

-- True when every vertex lies within cap_radius_deg of the centre (with
-- 1e-9 degree of rounding slack). The SQL shortlist trusts the cap: an
-- undersized cap would hide real overlaps from it. With caps under 60
-- degrees (a convex region), enclosing every vertex also encloses the
-- great-circle edges and the whole outline. Used by a CHECK below, so the
-- rule holds for every write, not only those made through footprint.py.
CREATE FUNCTION footprint_cap_encloses(p_ra double precision[], p_dec double precision[],
                                       p_x double precision, p_y double precision,
                                       p_z double precision, p_radius_deg double precision)
RETURNS boolean
LANGUAGE sql IMMUTABLE AS $$
    SELECT bool_and(
               cos(radians(v.d)) * cos(radians(v.r)) * p_x
             + cos(radians(v.d)) * sin(radians(v.r)) * p_y
             + sin(radians(v.d)) * p_z
             >= cos(radians(p_radius_deg + 1e-9)))
      FROM unnest(p_ra, p_dec) AS v(r, d)
$$;

ALTER TABLE spatial_footprint
    ALTER COLUMN sky_region DROP NOT NULL,
    ADD COLUMN vertex_ra_deg    double precision[],
    ADD COLUMN vertex_dec_deg   double precision[],
    ADD COLUMN centre_x         double precision,
    ADD COLUMN centre_y         double precision,
    ADD COLUMN centre_z         double precision,
    ADD COLUMN cap_radius_deg   double precision,
    ADD COLUMN samples_per_edge integer,
    -- the spherical outline is complete or absent, never partial
    ADD CONSTRAINT ck_footprint_sphere_all_or_none CHECK (
        num_nonnulls(vertex_ra_deg, vertex_dec_deg, centre_x, centre_y, centre_z,
                     cap_radius_deg, samples_per_edge) IN (0, 7)),
    -- every footprint has some outline
    ADD CONSTRAINT ck_footprint_has_outline CHECK (
        vertex_ra_deg IS NOT NULL OR sky_region IS NOT NULL),
    -- one-dimensional, equal length, no missing values; four sides
    ADD CONSTRAINT ck_footprint_vertex_shape CHECK (
        vertex_ra_deg IS NULL OR (
            array_ndims(vertex_ra_deg) = 1 AND array_ndims(vertex_dec_deg) = 1
            AND cardinality(vertex_ra_deg) = cardinality(vertex_dec_deg)
            AND cardinality(vertex_ra_deg) = 4 * samples_per_edge
            AND array_position(vertex_ra_deg, NULL) IS NULL
            AND array_position(vertex_dec_deg, NULL) IS NULL)),
    -- RA in [0, 360), Dec in [-90, 90]; NaN and infinities fail these
    ADD CONSTRAINT ck_footprint_vertex_range CHECK (
        vertex_ra_deg IS NULL OR (
            0 <= ALL (vertex_ra_deg) AND 360 > ALL (vertex_ra_deg)
            AND -90 <= ALL (vertex_dec_deg) AND 90 >= ALL (vertex_dec_deg))),
    ADD CONSTRAINT ck_footprint_centre_unit CHECK (
        centre_x IS NULL OR
        abs(centre_x * centre_x + centre_y * centre_y + centre_z * centre_z - 1) <= 1e-9),
    -- footprint.py refuses caps of 60 degrees or more
    ADD CONSTRAINT ck_footprint_cap_radius CHECK (
        cap_radius_deg IS NULL OR (cap_radius_deg > 0 AND cap_radius_deg < 60)),
    ADD CONSTRAINT ck_footprint_samples CHECK (
        samples_per_edge IS NULL OR samples_per_edge >= 1),
    -- the bounding cap must contain the whole outline (Sainy, PR #11)
    ADD CONSTRAINT ck_footprint_cap_encloses_outline CHECK (
        vertex_ra_deg IS NULL OR footprint_cap_encloses(
            vertex_ra_deg, vertex_dec_deg, centre_x, centre_y, centre_z, cap_radius_deg));

-- Declination-band prefilter: z = sin(dec), so a B-tree range on centre_z
-- is a range in declination, and it works at the poles too.
CREATE INDEX ix_footprint_centre_z ON spatial_footprint (centre_z);

-- Observations whose bounding cap meets the cap of radius p_radius_deg
-- around (p_x, p_y, p_z). A superset of the exact overlaps: footprint.py
-- decides those. The vector need not be normalised.
CREATE FUNCTION footprint_candidates(p_x double precision, p_y double precision,
                                     p_z double precision, p_radius_deg double precision)
RETURNS TABLE (observation_id bigint)
LANGUAGE sql STABLE AS $$
    WITH q AS (
        SELECT p_x / n AS x, p_y / n AS y, p_z / n AS z,
               degrees(asin(least(1, greatest(-1, p_z / n)))) AS dec,
               p_radius_deg + coalesce((SELECT max(cap_radius_deg) FROM spatial_footprint), 0) AS reach
          FROM (SELECT nullif(sqrt(p_x * p_x + p_y * p_y + p_z * p_z), 0) AS n) norm
         WHERE n IS NOT NULL  -- a zero vector names no direction: no candidates
    )
    SELECT f.observation_id
      FROM spatial_footprint f, q
     WHERE f.centre_z BETWEEN sin(radians(greatest(-90, q.dec - q.reach - 1e-6)))
                          AND sin(radians(least(90, q.dec + q.reach + 1e-6)))
       AND f.centre_x * q.x + f.centre_y * q.y + f.centre_z * q.z
           >= cos(radians(least(180, f.cap_radius_deg + p_radius_deg + 1e-6)))
     ORDER BY f.observation_id
$$;

-- Every pair of observations whose bounding caps meet, each pair once
-- (first id < second id).
CREATE FUNCTION footprint_candidate_pairs()
RETURNS TABLE (observation_a bigint, observation_b bigint)
LANGUAGE sql STABLE AS $$
    SELECT a.observation_id, b.observation_id
      FROM spatial_footprint a
      JOIN spatial_footprint b ON a.observation_id < b.observation_id
     WHERE a.centre_x IS NOT NULL AND b.centre_x IS NOT NULL
       AND a.centre_x * b.centre_x + a.centre_y * b.centre_y + a.centre_z * b.centre_z
           >= cos(radians(least(180, a.cap_radius_deg + b.cap_radius_deg + 1e-6)))
     ORDER BY 1, 2
$$;

COMMIT;

-- ---------------------------------------------------------------------
-- Footprints that still need regeneration from their FITS WCS:
--   SELECT f.observation_id, o.fits_uri
--     FROM spatial_footprint f JOIN observation o USING (observation_id)
--    WHERE f.vertex_ra_deg IS NULL;
-- ---------------------------------------------------------------------
