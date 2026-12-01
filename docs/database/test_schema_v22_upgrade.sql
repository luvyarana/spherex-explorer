-- Upgrade test for schema_v22_additions.sql. Run on an EMPTY scratch
-- database: it applies schema.sql, v2 and v2.1 itself, stores footprints
-- the v2.1 way (flat sky_region only), upgrades, and checks that every
-- existing footprint is kept unchanged and marked as needing regeneration.
\set ON_ERROR_STOP on
\ir schema.sql
\ir schema_v2_additions.sql
\ir schema_v21_additions.sql
CREATE TEMP TABLE results(name text, ok boolean);
CREATE FUNCTION pg_temp.check(n text, cond boolean) RETURNS void AS $$
  INSERT INTO results VALUES (n, coalesce(cond, false));
$$ LANGUAGE sql;

INSERT INTO spectral_band(band_name,wavelength_min_um,wavelength_max_um) VALUES ('U22',1,2);
INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri)
  SELECT 'level2_u22_'||x, band_id, now(), 1, 1, 'spectral_image', '/d/'||x||'.fits' FROM spectral_band, unnest(ARRAY['a','b','c']) x;
INSERT INTO spatial_footprint(observation_id, sky_region)
  SELECT observation_id, '((10,20),(11,20),(11,21),(10,21))' FROM observation;
CREATE TEMP TABLE before AS SELECT footprint_id, observation_id, sky_region::text AS region FROM spatial_footprint;

\ir schema_v22_additions.sql

SELECT pg_temp.check('existing footprints kept: same ids, same observations, same sky_region',
  (SELECT count(*) FROM spatial_footprint) = 3 AND NOT EXISTS (
    SELECT footprint_id, observation_id, sky_region::text FROM spatial_footprint
    EXCEPT SELECT * FROM before));
SELECT pg_temp.check('existing footprints need regeneration (no spherical outline)',
  (SELECT count(*) FROM spatial_footprint WHERE vertex_ra_deg IS NULL AND centre_x IS NULL) = 3);
SELECT pg_temp.check('they are never shortlisted until regenerated',
  NOT EXISTS (SELECT 1 FROM footprint_candidate_pairs())
  AND NOT EXISTS (SELECT 1 FROM footprint_candidates(1, 0, 0, 179)));
SELECT pg_temp.check('sky_region is now optional', (SELECT is_nullable FROM information_schema.columns
  WHERE table_name = 'spatial_footprint' AND column_name = 'sky_region') = 'YES');
-- regenerating one row (as footprint_store.regenerate_footprints does)
UPDATE spatial_footprint SET vertex_ra_deg = ARRAY[359.5,0.5,0.5,359.5], vertex_dec_deg = ARRAY[-0.5,-0.5,0.5,0.5],
  centre_x = 1, centre_y = 0, centre_z = 0, cap_radius_deg = 0.71, samples_per_edge = 1
 WHERE observation_id = (SELECT observation_id FROM observation WHERE archive_id = 'level2_u22_a');
SELECT pg_temp.check('a regenerated row is found and keeps its sky_region',
  (SELECT count(*) FROM footprint_candidates(1, 0, 0, 0)) = 1
  AND (SELECT sky_region IS NOT NULL FROM spatial_footprint WHERE vertex_ra_deg IS NOT NULL));

SELECT CASE WHEN ok THEN 'PASS' ELSE 'FAIL' END AS r, name FROM results ORDER BY 1 DESC, 2;
SELECT count(*) FILTER (WHERE ok) AS passed, count(*) FILTER (WHERE NOT ok) AS failed FROM results;
DO $$ BEGIN IF EXISTS (SELECT 1 FROM results WHERE NOT ok) THEN
  RAISE EXCEPTION 'TEST SUITE FAILED: % test(s) failed', (SELECT count(*) FROM results WHERE NOT ok); END IF; END $$;
