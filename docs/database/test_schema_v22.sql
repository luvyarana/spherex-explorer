-- Tests for schema_v22_additions.sql. Run on a scratch database after
-- schema.sql + v2 + v2.1 + v2.2. Fixture rows are created here and looked
-- up by name, so the file also works on a database other tests have
-- filled. Each expect_fail must raise.
\set ON_ERROR_STOP on
CREATE TEMP TABLE results(name text, ok boolean);
CREATE OR REPLACE FUNCTION pg_temp.expect_fail(n text, stmt text) RETURNS void AS $$
BEGIN
  BEGIN EXECUTE stmt; INSERT INTO results VALUES (n, false);
  EXCEPTION WHEN OTHERS THEN INSERT INTO results VALUES (n, true); END;
END $$ LANGUAGE plpgsql;
CREATE OR REPLACE FUNCTION pg_temp.expect_ok(n text, stmt text) RETURNS void AS $$
BEGIN
  BEGIN EXECUTE stmt; INSERT INTO results VALUES (n, true);
  EXCEPTION WHEN OTHERS THEN INSERT INTO results VALUES (n||' ['||SQLERRM||']', false); END;
END $$ LANGUAGE plpgsql;
CREATE FUNCTION pg_temp.check(n text, cond boolean) RETURNS void AS $$
  INSERT INTO results VALUES (n, coalesce(cond, false));
$$ LANGUAGE sql;

-- fixtures: one observation per footprint, named by where it is
INSERT INTO spectral_band(band_name,wavelength_min_um,wavelength_max_um) VALUES ('V22B',1.0,1.2);
INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri)
 SELECT 'level2_v22_'||x, (SELECT band_id FROM spectral_band WHERE band_name='V22B'), now(), 0, 0, 'spectral_image', '/d/'||x||'.fits'
 FROM unnest(ARRAY['ok','legacy','bad','wrapA','wrapB','far','poleA','poleB','south']) x;
CREATE FUNCTION pg_temp.obs(name text) RETURNS bigint AS $$
  SELECT observation_id FROM observation WHERE archive_id = 'level2_v22_' || name;
$$ LANGUAGE sql;
-- a valid spherical footprint centred at (ra, dec) with cap radius r: four
-- vertices (samples_per_edge = 1) and the centre as a unit vector
CREATE FUNCTION pg_temp.put(name text, p_ra double precision, p_dec double precision, p_r double precision) RETURNS void AS $$
  INSERT INTO spatial_footprint(observation_id, vertex_ra_deg, vertex_dec_deg, centre_x, centre_y, centre_z, cap_radius_deg, samples_per_edge)
  VALUES (pg_temp.obs(name),
          ARRAY[mod((p_ra - 1)::numeric + 360, 360)::float8, mod((p_ra + 1)::numeric + 360, 360)::float8,
                mod((p_ra + 1)::numeric + 360, 360)::float8, mod((p_ra - 1)::numeric + 360, 360)::float8],
          ARRAY[greatest(-90, p_dec - 1), greatest(-90, p_dec - 1), least(90, p_dec + 1), least(90, p_dec + 1)],
          cos(radians(p_dec)) * cos(radians(p_ra)), cos(radians(p_dec)) * sin(radians(p_ra)), sin(radians(p_dec)), p_r, 1);
$$ LANGUAGE sql;
-- the same with one column replaced, for the rejection tests
CREATE FUNCTION pg_temp.bad(col text, val text) RETURNS text AS $$
  SELECT format($f$INSERT INTO spatial_footprint(observation_id, vertex_ra_deg, vertex_dec_deg, centre_x, centre_y, centre_z, cap_radius_deg, samples_per_edge)
    SELECT pg_temp.obs('bad'), %s, %s, %s, %s, %s, %s, %s$f$,
    CASE col WHEN 'ra'  THEN val ELSE $v$ARRAY[1,2,2,1]::float8[]$v$ END,
    CASE col WHEN 'dec' THEN val ELSE $v$ARRAY[0,0,1,1]::float8[]$v$ END,
    CASE col WHEN 'x'   THEN val ELSE '1' END,
    CASE col WHEN 'y'   THEN val ELSE '0' END,
    CASE col WHEN 'z'   THEN val ELSE '0' END,
    CASE col WHEN 'r'   THEN val ELSE '2.5' END,
    CASE col WHEN 'k'   THEN val ELSE '1' END);
$$ LANGUAGE sql;

-- 1. what a footprint may hold
SELECT pg_temp.expect_ok('spherical outline without sky_region', $$SELECT pg_temp.put('ok', 150, 30, 2.5)$$);
SELECT pg_temp.expect_ok('legacy row: sky_region only (needs regeneration)', $$INSERT INTO spatial_footprint(observation_id, sky_region) SELECT pg_temp.obs('legacy'), '((10,20),(11,20),(11,21))'$$);
SELECT pg_temp.expect_fail('no outline at all rejected', $$INSERT INTO spatial_footprint(observation_id) SELECT pg_temp.obs('bad')$$);
SELECT pg_temp.expect_fail('partial outline rejected (no centre_z)', $$INSERT INTO spatial_footprint(observation_id, vertex_ra_deg, vertex_dec_deg, centre_x, centre_y, cap_radius_deg, samples_per_edge) SELECT pg_temp.obs('bad'), ARRAY[1,2,2,1], ARRAY[0,0,1,1], 1, 0, 1.5, 1$$);
SELECT pg_temp.expect_ok('the rejection template itself is valid', pg_temp.bad('none', '') || '; DELETE FROM spatial_footprint WHERE observation_id = pg_temp.obs(''bad'')');

-- 2. vertex arrays
SELECT pg_temp.expect_fail('RA of 360 rejected', pg_temp.bad('ra', 'ARRAY[1,2,360,1]::float8[]'));
SELECT pg_temp.expect_fail('negative RA rejected', pg_temp.bad('ra', 'ARRAY[-1,2,2,1]::float8[]'));
SELECT pg_temp.expect_fail('Dec above 90 rejected', pg_temp.bad('dec', 'ARRAY[0,0,1,91]::float8[]'));
SELECT pg_temp.expect_fail('NaN vertex rejected', pg_temp.bad('ra', $$ARRAY[1,2,'NaN',1]::float8[]$$));
SELECT pg_temp.expect_fail('infinite vertex rejected', pg_temp.bad('dec', $$ARRAY[0,0,'Infinity',1]::float8[]$$));
SELECT pg_temp.expect_fail('missing vertex value rejected', pg_temp.bad('ra', 'ARRAY[1,2,NULL,1]::float8[]'));
SELECT pg_temp.expect_fail('two-dimensional array rejected', pg_temp.bad('ra', 'ARRAY[[1,2],[2,1]]::float8[]'));
SELECT pg_temp.expect_fail('RA and Dec of different lengths rejected', pg_temp.bad('dec', 'ARRAY[0,0,1]::float8[]'));
SELECT pg_temp.expect_fail('vertex count not 4 x samples_per_edge rejected', pg_temp.bad('k', '2'));

-- 3. centre and cap
SELECT pg_temp.expect_fail('centre that is not a unit vector rejected', pg_temp.bad('x', '0.9'));
SELECT pg_temp.expect_fail('NaN centre rejected', pg_temp.bad('z', $$'NaN'::float8$$));
SELECT pg_temp.expect_fail('zero cap radius rejected', pg_temp.bad('r', '0'));
SELECT pg_temp.expect_fail('cap radius of 60 degrees rejected', pg_temp.bad('r', '60'));
SELECT pg_temp.expect_fail('zero samples per edge rejected', pg_temp.bad('k', '0'));
SELECT pg_temp.expect_fail('second footprint for one observation still rejected', $$SELECT pg_temp.put('ok', 150, 30, 2.5)$$);

-- 3b. the cap must enclose the outline (Sainy, PR #11): an undersized cap
-- would hide the footprint from the SQL shortlist. The template's farthest
-- vertex, (2, 1), is 2.23598 degrees from the centre (1, 0, 0) = RA 0, Dec 0.
SELECT pg_temp.expect_fail('cap smaller than the outline rejected (2 deg vs 0.01 deg)', $$INSERT INTO spatial_footprint(observation_id, vertex_ra_deg, vertex_dec_deg, centre_x, centre_y, centre_z, cap_radius_deg, samples_per_edge) SELECT pg_temp.obs('bad'), ARRAY[359,1,1,359], ARRAY[-1,-1,1,1], 1, 0, 0, 0.01, 1$$);
SELECT pg_temp.expect_fail('cap just short of the farthest vertex rejected', pg_temp.bad('r', '2.2359'));
SELECT pg_temp.expect_ok('cap just enclosing the farthest vertex accepted', pg_temp.bad('r', '2.2360') || '; DELETE FROM spatial_footprint WHERE observation_id = pg_temp.obs(''bad'')');
SELECT pg_temp.expect_fail('shrinking an existing cap below its outline rejected', $$UPDATE spatial_footprint SET cap_radius_deg = 0.5 WHERE observation_id = pg_temp.obs('ok')$$);

-- 4. candidate search across RA 0 and the poles
SELECT pg_temp.put('wrapA', 359.0, 0, 2.5);
SELECT pg_temp.put('wrapB', 1.0, 0, 2.5);
SELECT pg_temp.put('far', 180.0, 0, 2.5);
SELECT pg_temp.put('poleA', 0, 88.5, 2.5);
SELECT pg_temp.put('poleB', 180, 88.5, 2.5);
SELECT pg_temp.put('south', 77, -89.5, 2.5);
SELECT pg_temp.check('a point at RA 0 finds both footprints across the seam',
  ARRAY(SELECT observation_id FROM footprint_candidates(1, 0, 0, 0) WHERE observation_id IN (SELECT pg_temp.obs(x) FROM unnest(ARRAY['wrapA','wrapB','far']) x))
  = ARRAY[pg_temp.obs('wrapA'), pg_temp.obs('wrapB')]);
SELECT pg_temp.check('the north pole finds both footprints on either side of it',
  ARRAY(SELECT observation_id FROM footprint_candidates(0, 0, 1, 0) WHERE observation_id IN (SELECT pg_temp.obs(x) FROM unnest(ARRAY['poleA','poleB','south']) x))
  = ARRAY[pg_temp.obs('poleA'), pg_temp.obs('poleB')]);
SELECT pg_temp.check('the south pole finds only the southern footprint',
  ARRAY(SELECT observation_id FROM footprint_candidates(0, 0, -1, 0) WHERE observation_id IN (SELECT pg_temp.obs(x) FROM unnest(ARRAY['poleA','poleB','south','wrapA']) x))
  = ARRAY[pg_temp.obs('south')]);
SELECT pg_temp.check('the query vector need not be normalised',
  ARRAY(SELECT * FROM footprint_candidates(5, 0, 0, 0)) = ARRAY(SELECT * FROM footprint_candidates(1, 0, 0, 0)));
SELECT pg_temp.check('a wider query radius reaches further', NOT EXISTS (
  SELECT 1 FROM footprint_candidates(0, 1, 0, 0) WHERE observation_id = pg_temp.obs('wrapB'))
  AND EXISTS (SELECT 1 FROM footprint_candidates(0, 1, 0, 87) WHERE observation_id = pg_temp.obs('wrapB')));
SELECT pg_temp.check('a zero vector finds nothing', NOT EXISTS (SELECT 1 FROM footprint_candidates(0, 0, 0, 10)));
SELECT pg_temp.check('candidate pairs: across RA 0 and across the pole, each once',
  (SELECT count(*) FROM footprint_candidate_pairs() WHERE (observation_a, observation_b) IN
     ((least(pg_temp.obs('wrapA'), pg_temp.obs('wrapB')), greatest(pg_temp.obs('wrapA'), pg_temp.obs('wrapB'))),
      (least(pg_temp.obs('poleA'), pg_temp.obs('poleB')), greatest(pg_temp.obs('poleA'), pg_temp.obs('poleB'))))) = 2);
SELECT pg_temp.check('candidate pairs exclude far footprints and legacy rows', NOT EXISTS (
  SELECT 1 FROM footprint_candidate_pairs() WHERE pg_temp.obs('far') IN (observation_a, observation_b)
                                              OR pg_temp.obs('legacy') IN (observation_a, observation_b)));
SELECT pg_temp.check('legacy rows are listed as needing regeneration', EXISTS (
  SELECT 1 FROM spatial_footprint WHERE vertex_ra_deg IS NULL AND observation_id = pg_temp.obs('legacy')));

SELECT CASE WHEN ok THEN 'PASS' ELSE 'FAIL' END AS r, name FROM results ORDER BY 1 DESC, 2;
SELECT count(*) FILTER (WHERE ok) AS passed, count(*) FILTER (WHERE NOT ok) AS failed FROM results;
DO $$ BEGIN IF EXISTS (SELECT 1 FROM results WHERE NOT ok) THEN
  RAISE EXCEPTION 'TEST SUITE FAILED: % test(s) failed', (SELECT count(*) FROM results WHERE NOT ok); END IF; END $$;
