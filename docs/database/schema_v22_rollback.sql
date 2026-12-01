-- =====================================================================
-- SPHEREx Explorer — roll back schema v2.2 to schema v2.1.
-- Reverses schema_v22_additions.sql in one transaction.
-- SAFETY: locks spatial_footprint, then REFUSES, changing nothing, if a
-- footprint has no sky_region: v2.1 requires one, and a flat polygon
-- cannot be made from a spherical outline without losing what v2.2 was
-- added to fix. Export and delete those rows (or give them a sky_region)
-- first. The spherical columns of other rows are dropped; they can be
-- regenerated from the FITS WCS after a later upgrade.
-- =====================================================================

BEGIN;

LOCK TABLE spatial_footprint IN ACCESS EXCLUSIVE MODE;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM spatial_footprint WHERE sky_region IS NULL) THEN
        RAISE EXCEPTION 'schema v2.2 rollback refused: % footprint(s) have no sky_region; v2.1 requires one',
            (SELECT count(*) FROM spatial_footprint WHERE sky_region IS NULL);
    END IF;
END $$;

DROP FUNCTION footprint_candidate_pairs();
DROP FUNCTION footprint_candidates(double precision, double precision, double precision, double precision);
DROP INDEX ix_footprint_centre_z;

ALTER TABLE spatial_footprint
    DROP CONSTRAINT ck_footprint_cap_encloses_outline,
    DROP CONSTRAINT ck_footprint_samples,
    DROP CONSTRAINT ck_footprint_cap_radius,
    DROP CONSTRAINT ck_footprint_centre_unit,
    DROP CONSTRAINT ck_footprint_vertex_range,
    DROP CONSTRAINT ck_footprint_vertex_shape,
    DROP CONSTRAINT ck_footprint_has_outline,
    DROP CONSTRAINT ck_footprint_sphere_all_or_none,
    DROP COLUMN samples_per_edge,
    DROP COLUMN cap_radius_deg,
    DROP COLUMN centre_z,
    DROP COLUMN centre_y,
    DROP COLUMN centre_x,
    DROP COLUMN vertex_dec_deg,
    DROP COLUMN vertex_ra_deg,
    ALTER COLUMN sky_region SET NOT NULL;

DROP FUNCTION footprint_cap_encloses(double precision[], double precision[], double precision,
                                    double precision, double precision, double precision);

COMMIT;
