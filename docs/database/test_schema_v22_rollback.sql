-- Rollback test for schema_v22_rollback.sql. Run on a scratch database
-- after schema.sql + v2 + v2.1 + v2.2. A footprint stored only on the
-- sphere (no sky_region) must block the rollback, changing nothing; once
-- it is gone, the rollback restores v2.1 and keeps the other footprints.
\set ON_ERROR_STOP on
CREATE TEMP TABLE results(name text, ok boolean);
CREATE FUNCTION pg_temp.check(n text, cond boolean) RETURNS void AS $$
  INSERT INTO results VALUES (n, coalesce(cond, false));
$$ LANGUAGE sql;
CREATE FUNCTION pg_temp.has_col(t text, c text) RETURNS boolean AS $$
  SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name=t AND column_name=c);
$$ LANGUAGE sql;

INSERT INTO spectral_band(band_name,wavelength_min_um,wavelength_max_um) VALUES ('R22',1,2);
INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri)
  SELECT 'level2_r22_'||x, band_id, now(), 1, 1, 'spectral_image', '/d/'||x||'.fits' FROM spectral_band, unnest(ARRAY['both','sphere']) x WHERE band_name='R22';
INSERT INTO spatial_footprint(observation_id, sky_region, vertex_ra_deg, vertex_dec_deg, centre_x, centre_y, centre_z, cap_radius_deg, samples_per_edge)
  SELECT observation_id, '((0,0),(1,0),(1,1))', ARRAY[359.5,0.5,0.5,359.5], ARRAY[-0.5,-0.5,0.5,0.5], 1, 0, 0, 0.71, 1
    FROM observation WHERE archive_id = 'level2_r22_both';
INSERT INTO spatial_footprint(observation_id, vertex_ra_deg, vertex_dec_deg, centre_x, centre_y, centre_z, cap_radius_deg, samples_per_edge)
  SELECT observation_id, ARRAY[359.5,0.5,0.5,359.5], ARRAY[-0.5,-0.5,0.5,0.5], 1, 0, 0, 0.71, 1
    FROM observation WHERE archive_id = 'level2_r22_sphere';

-- 1. a sphere-only footprint blocks the rollback
\set ON_ERROR_STOP off
\ir schema_v22_rollback.sql
\set ON_ERROR_STOP on
SELECT pg_temp.check('refused while a footprint has no sky_region (schema unchanged)',
  pg_temp.has_col('spatial_footprint','centre_x') AND EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'footprint_candidates'));
SELECT pg_temp.check('both footprints intact', (SELECT count(*) FROM spatial_footprint
  WHERE observation_id IN (SELECT observation_id FROM observation WHERE archive_id LIKE 'level2_r22_%')) = 2);

-- 2. without it, roll back for real
DELETE FROM spatial_footprint WHERE sky_region IS NULL;
\ir schema_v22_rollback.sql
SELECT pg_temp.check('v2.2 columns, index and functions gone', NOT pg_temp.has_col('spatial_footprint','vertex_ra_deg')
  AND NOT pg_temp.has_col('spatial_footprint','centre_x')
  AND NOT EXISTS (SELECT 1 FROM pg_proc WHERE proname IN ('footprint_candidates','footprint_candidate_pairs'))
  AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relname = 'ix_footprint_centre_z'));
SELECT pg_temp.check('the other footprint kept its sky_region', (SELECT sky_region::text FROM spatial_footprint
  WHERE observation_id = (SELECT observation_id FROM observation WHERE archive_id = 'level2_r22_both')) = '((0,0),(1,0),(1,1))');
SELECT pg_temp.check('sky_region is required again (v2.1)', (SELECT is_nullable FROM information_schema.columns
  WHERE table_name = 'spatial_footprint' AND column_name = 'sky_region') = 'NO');

SELECT CASE WHEN ok THEN 'PASS' ELSE 'FAIL' END AS r, name FROM results ORDER BY 1 DESC, 2;
SELECT count(*) FILTER (WHERE ok) AS passed, count(*) FILTER (WHERE NOT ok) AS failed FROM results;
DO $$ BEGIN IF EXISTS (SELECT 1 FROM results WHERE NOT ok) THEN
  RAISE EXCEPTION 'TEST SUITE FAILED: % test(s) failed', (SELECT count(*) FROM results WHERE NOT ok); END IF; END $$;
