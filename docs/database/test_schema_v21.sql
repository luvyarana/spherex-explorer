-- Tests for schema_v21_additions.sql. Run on a scratch database after
-- schema.sql + schema_v2_additions.sql + schema_v21_additions.sql. The
-- fixture rows are created here (looked up by name), so the file also
-- works on a database other tests have filled. Each expect_fail must raise.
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

-- fixtures: one band, two observations, one measurement job with both as inputs
INSERT INTO spectral_band(band_name,wavelength_min_um,wavelength_max_um) VALUES ('V21B',1.0,1.2);
INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri)
 SELECT x, (SELECT band_id FROM spectral_band WHERE band_name='V21B'), now(), 30, 10, 'spectral_image', '/d/'||x||'.fits'
 FROM unnest(ARRAY['level2_V21_O1','level2_V21_O2']) x;
INSERT INTO comparison_job(parameters, job_type) VALUES ('{"v21":1}', 'measurement');
CREATE TEMP TABLE f AS SELECT
  (SELECT observation_id FROM observation WHERE archive_id='level2_V21_O1') AS o1,
  (SELECT observation_id FROM observation WHERE archive_id='level2_V21_O2') AS o2,
  (SELECT job_id FROM comparison_job WHERE parameters='{"v21":1}') AS j;
INSERT INTO comparison_input(job_id,observation_id,input_order) SELECT j,o1,1 FROM f;
INSERT INTO comparison_input(job_id,observation_id,input_order) SELECT j,o2,2 FROM f;
INSERT INTO source(ra_deg,dec_deg) VALUES (30,10);
INSERT INTO candidate_track DEFAULT VALUES;
ALTER TABLE f ADD COLUMN src bigint, ADD COLUMN tr bigint;
UPDATE f SET src=(SELECT max(source_id) FROM source), tr=(SELECT max(track_id) FROM candidate_track);
INSERT INTO detection(job_id,observation_id,x_pixel,y_pixel,flux,flux_uncertainty,positional_uncertainty)
 SELECT j,o1,10,10,5,1,0.2 FROM f UNION ALL SELECT j,o1,20,20,5,1,0.2 FROM f UNION ALL SELECT j,o2,10,10,5,1,0.2 FROM f;
ALTER TABLE f ADD COLUMN d1 bigint, ADD COLUMN d1b bigint, ADD COLUMN d2 bigint;
UPDATE f SET d1=(SELECT detection_id FROM detection WHERE job_id=f.j AND observation_id=f.o1 AND x_pixel=10),
             d1b=(SELECT detection_id FROM detection WHERE job_id=f.j AND observation_id=f.o1 AND x_pixel=20),
             d2=(SELECT detection_id FROM detection WHERE job_id=f.j AND observation_id=f.o2);

-- 1. value_status: unknown, masked and unavailable are three different states
SELECT pg_temp.expect_ok('measured value (default status)', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit) SELECT j,o1,src,'aperture',30,10,4.2,0.5,'uJy' FROM f$$);
SELECT pg_temp.expect_ok('masked value: no flux, no uncertainty', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux_unit,uncertainty_status,value_status) SELECT j,o2,src,'forced_fixed',30,10,'uJy','unavailable','masked' FROM f$$);
SELECT pg_temp.expect_ok('no-coverage value: no flux', $$INSERT INTO source_measurement(job_id,observation_id,track_id,method,ra_deg,dec_deg,flux_unit,uncertainty_status,value_status) SELECT j,o2,tr,'forced_track',30.5,10,'uJy','unavailable','no_coverage' FROM f$$);
SELECT pg_temp.expect_ok('measured value with unavailable uncertainty', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_unit,uncertainty_status) SELECT j,o1,src,'psf',30,10,3.9,'uJy','unavailable' FROM f$$);
SELECT pg_temp.expect_fail('masked value with a flux rejected', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_unit,uncertainty_status,value_status) SELECT j,o2,src,'aperture',30,10,1,'uJy','unavailable','masked' FROM f$$);
SELECT pg_temp.expect_fail('measured value without a flux rejected', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux_uncertainty,flux_unit) SELECT j,o1,src,'aperture',30,10,0.5,'uJy' FROM f$$);
SELECT pg_temp.expect_fail('masked value with an uncertainty rejected', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux_unit,flux_uncertainty,uncertainty_status,value_status) SELECT j,o2,src,'aperture',30,10,'uJy',0.5,'measured','masked' FROM f$$);
SELECT pg_temp.expect_fail('masked value as an upper limit rejected', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux_unit,uncertainty_status,value_status,is_upper_limit,limit_sigma) SELECT j,o2,src,'forced_fixed',30,10,'uJy','unavailable','masked',true,3 FROM f$$);
SELECT pg_temp.expect_fail('unknown value_status rejected', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux_unit,uncertainty_status,value_status) SELECT j,o2,src,'aperture',30,10,'uJy','unavailable','saturated' FROM f$$);
SELECT pg_temp.expect_ok('unknown (not computed), masked and unavailable are told apart', $q$DO $x$ BEGIN
  -- unknown: a result column still NULL because it has not been computed
  IF (SELECT ra_deg FROM detection WHERE detection_id=(SELECT d1 FROM f)) IS NOT NULL THEN RAISE EXCEPTION 'unknown'; END IF;
  -- masked: attempted, no value because of quality flags
  IF (SELECT count(*) FROM source_measurement WHERE job_id=(SELECT j FROM f) AND value_status='masked' AND flux IS NULL) <> 1 THEN RAISE EXCEPTION 'masked'; END IF;
  -- unavailable: a value exists, its uncertainty does not
  IF (SELECT count(*) FROM source_measurement WHERE job_id=(SELECT j FROM f) AND value_status='measured' AND flux IS NOT NULL AND uncertainty_status='unavailable') <> 1 THEN RAISE EXCEPTION 'unavailable'; END IF;
END $x$$q$);

-- 2. public_id
SELECT pg_temp.expect_ok('public_id generated for new rows', $q$DO $x$ BEGIN IF EXISTS (SELECT 1 FROM observation WHERE public_id IS NULL) OR EXISTS (SELECT 1 FROM source_measurement WHERE public_id IS NULL) THEN RAISE EXCEPTION 'missing'; END IF; END $x$$q$);
SELECT pg_temp.expect_ok('public_ids differ between rows', $q$DO $x$ BEGIN IF (SELECT count(DISTINCT public_id) FROM observation WHERE archive_id LIKE 'level2_V21_%') <> 2 THEN RAISE EXCEPTION 'same'; END IF; END $x$$q$);
SELECT pg_temp.expect_fail('duplicate public_id rejected', $$UPDATE observation SET public_id=(SELECT public_id FROM observation WHERE archive_id='level2_V21_O1') WHERE archive_id='level2_V21_O2'$$);
SELECT pg_temp.expect_fail('NULL public_id rejected', $$UPDATE detection SET public_id=NULL WHERE detection_id=(SELECT d1 FROM f)$$);
SELECT pg_temp.expect_ok('every API table has public_id', $q$DO $x$ BEGIN IF (SELECT count(*) FROM information_schema.columns WHERE table_schema='public' AND column_name='public_id' AND data_type='uuid' AND is_nullable='NO') <> 8 THEN RAISE EXCEPTION 'count'; END IF; END $x$$q$);
SELECT pg_temp.expect_ok('a review row can still be inserted (append-only table)', $$INSERT INTO candidate_review(track_id,reviewer,decision,rationale) SELECT tr,'tester','inconclusive','v2.1 public_id check' FROM f$$);

-- 3. plane_selector format
SELECT pg_temp.expect_ok('plane IMAGE accepted', $$INSERT INTO comparison_input(job_id,observation_id,input_order,plane_selector) SELECT j,o1,3,'IMAGE' FROM f$$);
SELECT pg_temp.expect_ok('plane IMAGE[2] accepted', $$INSERT INTO comparison_input(job_id,observation_id,input_order,plane_selector) SELECT j,o1,4,'IMAGE[2]' FROM f$$);
SELECT pg_temp.expect_ok('plane WCS-WAVE accepted', $$INSERT INTO comparison_input(job_id,observation_id,input_order,plane_selector) SELECT j,o1,5,'WCS-WAVE' FROM f$$);
SELECT pg_temp.expect_fail('lower-case plane rejected', $$INSERT INTO comparison_input(job_id,observation_id,input_order,plane_selector) SELECT j,o1,6,'image' FROM f$$);
SELECT pg_temp.expect_fail('empty slice index rejected', $$INSERT INTO comparison_input(job_id,observation_id,input_order,plane_selector) SELECT j,o1,7,'IMAGE[]' FROM f$$);
SELECT pg_temp.expect_fail('negative slice index rejected', $$INSERT INTO comparison_input(job_id,observation_id,input_order,plane_selector) SELECT j,o1,8,'IMAGE[-1]' FROM f$$);
SELECT pg_temp.expect_fail('bad plane on a detection rejected', $$UPDATE detection SET plane_selector='image' WHERE detection_id=(SELECT d1 FROM f)$$);

-- 4. one detection per observation per track
SELECT pg_temp.expect_ok('first detection of observation 1 in the track', $$INSERT INTO track_detection(track_id,detection_id,observation_id) SELECT tr,d1,o1 FROM f$$);
SELECT pg_temp.expect_ok('detection of observation 2 in the same track', $$INSERT INTO track_detection(track_id,detection_id,observation_id) SELECT tr,d2,o2 FROM f$$);
SELECT pg_temp.expect_fail('second detection of observation 1 in the same track rejected', $$INSERT INTO track_detection(track_id,detection_id,observation_id) SELECT tr,d1b,o1 FROM f$$);
SELECT pg_temp.expect_fail('link with a wrong observation copy rejected', $$INSERT INTO track_detection(track_id,detection_id,observation_id) SELECT tr,d1b,o2 FROM f$$);
SELECT pg_temp.expect_ok('the same detection may still join a competing track', $q$DO $x$ DECLARE t2 bigint; BEGIN INSERT INTO candidate_track DEFAULT VALUES RETURNING track_id INTO t2; INSERT INTO track_detection(track_id,detection_id,observation_id) SELECT t2,d1,o1 FROM f; END $x$$q$);
SELECT pg_temp.expect_fail('deleting a detection that is in a track still refused', $$DELETE FROM detection WHERE detection_id=(SELECT d1 FROM f)$$);

-- 5. flux density in microjanskys
SELECT pg_temp.expect_fail('flux in another unit rejected', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit) SELECT j,o1,src,'aperture',30,10,0.0042,0.0005,'mJy' FROM f$$);
SELECT pg_temp.expect_fail('surface brightness unit rejected as a flux unit', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit) SELECT j,o1,src,'aperture',30,10,0.22,0.02,'MJy/sr' FROM f$$);
SELECT pg_temp.expect_fail('a masked row also needs the unit uJy', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux_unit,uncertainty_status,value_status) SELECT j,o2,src,'forced_fixed',30,10,'Jy','unavailable','masked' FROM f$$);
SELECT pg_temp.expect_ok('detection flux columns document uJy', $q$DO $x$ BEGIN
  IF col_description('detection'::regclass, (SELECT attnum FROM pg_attribute WHERE attrelid='detection'::regclass AND attname='flux')) NOT LIKE '%microjansky (uJy)%'
  OR col_description('detection'::regclass, (SELECT attnum FROM pg_attribute WHERE attrelid='detection'::regclass AND attname='flux_uncertainty')) NOT LIKE '%microjansky (uJy)%'
  THEN RAISE EXCEPTION 'no unit comment'; END IF; END $x$$q$);

-- 6. archive identifiers
SELECT pg_temp.expect_ok('a real DR1 product name accepted', $$INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri,data_release) SELECT 'level2_2025W31_2A_0552_1D2_spx_l2b-v27-2026-225', band_id, now(), 30, 10, 'spectral_image', '/d/v21dr1.fits', 'dr1' FROM spectral_band WHERE band_name='V21B'$$);
SELECT pg_temp.expect_fail('archive_id with the .fits suffix rejected', $$INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri) SELECT 'level2_V21_X.fits', band_id, now(), 30, 10, 'spectral_image', '/d/x.fits' FROM spectral_band WHERE band_name='V21B'$$);
SELECT pg_temp.expect_fail('archive_id that is not a level 2 product rejected', $$INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri) SELECT 'OBSID-1234', band_id, now(), 30, 10, 'spectral_image', '/d/y.fits' FROM spectral_band WHERE band_name='V21B'$$);
SELECT pg_temp.expect_fail('archive_id that is a path rejected', $$INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri) SELECT 'level2_../etc', band_id, now(), 30, 10, 'spectral_image', '/d/z.fits' FROM spectral_band WHERE band_name='V21B'$$);
SELECT pg_temp.expect_fail('upper-case data_release rejected', $$UPDATE observation SET data_release='DR1' WHERE archive_id='level2_V21_O1'$$);
SELECT pg_temp.expect_ok('missing data_release still allowed', $$UPDATE observation SET data_release=NULL WHERE archive_id='level2_V21_O1'$$);

SELECT CASE WHEN ok THEN 'PASS' ELSE 'FAIL' END AS r, name FROM results ORDER BY 1 DESC, 2;
SELECT count(*) FILTER (WHERE ok) AS passed, count(*) FILTER (WHERE NOT ok) AS failed FROM results;
DO $$
DECLARE v_failed integer;
BEGIN
    SELECT count(*) INTO v_failed FROM results WHERE NOT ok;
    IF v_failed > 0 THEN
        RAISE EXCEPTION 'TEST SUITE FAILED: % test(s) failed out of %', v_failed, (SELECT count(*) FROM results);
    END IF;
END $$;
