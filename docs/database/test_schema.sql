-- Structural tests for schema.sql (run on a scratch database). Each expect_fail must raise.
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

INSERT INTO spectral_band(band_name,wavelength_min_um,wavelength_max_um) VALUES ('B1',0.75,1.1),('B2',1.1,1.6);
INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri)
 VALUES ('level2_A1',1,now(),10,20,'spectral_image','/d/a1.fits'),('level2_A2',1,now(),10.1,20.1,'spectral_image','/d/a1.fits'),('level2_A3',1,now(),10.2,20.2,'spectral_image','/d/a3.fits');
INSERT INTO comparison_job DEFAULT VALUES;
INSERT INTO comparison_job DEFAULT VALUES;

SELECT pg_temp.expect_ok('fits_uri duplicates allowed (not unique)', $$INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri) VALUES ('level2_A_dup_uri',1,now(),10.3,20.3,'spectral_image','/d/a1.fits')$$);
SELECT pg_temp.expect_fail('duplicate archive_id rejected', $$INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri) VALUES ('level2_A1',1,now(),1,1,'x','y')$$);
SELECT pg_temp.expect_fail('observation without band rejected', $$INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri) VALUES ('level2_A9',NULL,now(),1,1,'x','y')$$);
SELECT pg_temp.expect_fail('dec out of range rejected', $$INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri) VALUES ('level2_A8',1,now(),1,91,'x','y')$$);
SELECT pg_temp.expect_fail('band min>=max rejected', $$INSERT INTO spectral_band(band_name,wavelength_min_um,wavelength_max_um) VALUES ('bad',2,1)$$);

-- inputs: same input_order allowed in different jobs, not within one job
SELECT pg_temp.expect_ok('input job1 obs1 order1', $$INSERT INTO comparison_input VALUES (1,1,1)$$);
SELECT pg_temp.expect_ok('input job1 obs2 order2', $$INSERT INTO comparison_input VALUES (1,2,2)$$);
SELECT pg_temp.expect_ok('input_order not globally unique (job2 order1)', $$INSERT INTO comparison_input VALUES (2,1,1)$$);
SELECT pg_temp.expect_fail('duplicate input_order within job rejected', $$INSERT INTO comparison_input VALUES (1,3,2)$$);
SELECT pg_temp.expect_fail('same observation twice in one job rejected', $$INSERT INTO comparison_input VALUES (1,1,3)$$);
SELECT pg_temp.expect_fail('input_order 0 rejected', $$INSERT INTO comparison_input VALUES (2,2,0)$$);
SELECT pg_temp.expect_fail('input with unknown observation rejected', $$INSERT INTO comparison_input VALUES (2,999,2)$$);

-- detection composite FK
SELECT pg_temp.expect_ok('detection on a real input', $$INSERT INTO detection(job_id,observation_id,x_pixel,y_pixel,flux,flux_uncertainty,positional_uncertainty) VALUES (1,2,100.5,200.25,5,1,0.3)$$);
SELECT pg_temp.expect_ok('second detection', $$INSERT INTO detection(job_id,observation_id,x_pixel,y_pixel,flux,flux_uncertainty,positional_uncertainty) VALUES (1,1,100.5,200.25,5,1,0.3)$$);
SELECT pg_temp.expect_fail('detection on observation not an input of job rejected (composite FK)', $$INSERT INTO detection(job_id,observation_id,x_pixel,y_pixel,flux,flux_uncertainty,positional_uncertainty) VALUES (2,3,1,1,1,1,1)$$);
SELECT pg_temp.expect_fail('duplicate centroid in same job/input rejected', $$INSERT INTO detection(job_id,observation_id,x_pixel,y_pixel,flux,flux_uncertainty,positional_uncertainty) VALUES (1,2,100.5,200.25,9,1,0.3)$$);
SELECT pg_temp.expect_fail('flux_uncertainty <= 0 rejected', $$INSERT INTO detection(job_id,observation_id,x_pixel,y_pixel,flux,flux_uncertainty,positional_uncertainty) VALUES (1,2,5,5,1,0,1)$$);
SELECT pg_temp.expect_ok('significance via view', $$SELECT 1/(count(*) FILTER (WHERE significance = 5))::int FROM detection_significance$$);

-- artifacts: nullable composite FK
SELECT pg_temp.expect_ok('artifact with NULL observation (job-level)', $$INSERT INTO processing_artifact(job_id,artifact_type,storage_uri) VALUES (1,'difference_fits','/o/d.fits')$$);
SELECT pg_temp.expect_ok('artifact scoped to real input', $$INSERT INTO processing_artifact(job_id,observation_id,artifact_type,storage_uri) VALUES (1,2,'reprojected_fits','/o/r2.fits')$$);
SELECT pg_temp.expect_fail('artifact scoped to non-input rejected', $$INSERT INTO processing_artifact(job_id,observation_id,artifact_type,storage_uri) VALUES (1,3,'reprojected_fits','/o/r3.fits')$$);
SELECT pg_temp.expect_fail('duplicate storage_uri rejected', $$INSERT INTO processing_artifact(job_id,artifact_type,storage_uri) VALUES (1,'other','/o/d.fits')$$);
SELECT pg_temp.expect_fail('bad artifact_type rejected', $$INSERT INTO processing_artifact(job_id,artifact_type,storage_uri) VALUES (1,'exe','/o/x')$$);

-- footprint
SELECT pg_temp.expect_ok('footprint polygon', $$INSERT INTO spatial_footprint(observation_id,sky_region) VALUES (1,'((10,20),(10.1,20),(10.1,20.1),(10,20.1))')$$);
SELECT pg_temp.expect_fail('second footprint for same observation rejected', $$INSERT INTO spatial_footprint(observation_id,sky_region) VALUES (1,'((0,0),(1,0),(1,1))')$$);

-- job status/error
SELECT pg_temp.expect_fail('error_message on non-failed job rejected', $$UPDATE comparison_job SET error_message='boom' WHERE job_id=1$$);
SELECT pg_temp.expect_ok('error_message on failed job ok', $$UPDATE comparison_job SET status='failed', error_message='boom' WHERE job_id=2$$);
SELECT pg_temp.expect_fail('bad status rejected', $$UPDATE comparison_job SET status='done' WHERE job_id=1$$);
SELECT pg_temp.expect_fail('non-object parameters rejected', $$UPDATE comparison_job SET parameters='[1,2]' WHERE job_id=1$$);

-- tracks: detection in several competing tracks, cross-job allowed, restrict on delete
INSERT INTO candidate_track DEFAULT VALUES; INSERT INTO candidate_track DEFAULT VALUES;
SELECT pg_temp.expect_ok('detection in track 1', $$INSERT INTO track_detection(track_id,detection_id,match_distance) VALUES (1,1,0.5)$$);
SELECT pg_temp.expect_ok('same detection in competing track 2', $$INSERT INTO track_detection(track_id,detection_id) VALUES (2,1)$$);
SELECT pg_temp.expect_fail('duplicate (track,detection) rejected', $$INSERT INTO track_detection(track_id,detection_id) VALUES (1,1)$$);
SELECT pg_temp.expect_fail('negative match_distance rejected', $$INSERT INTO track_detection(track_id,detection_id,match_distance) VALUES (1,2,-1)$$);
SELECT pg_temp.expect_fail('motion pair half-null rejected', $$UPDATE candidate_track SET estimated_motion_ra=1 WHERE track_id=1$$);
SELECT pg_temp.expect_fail('bad classification rejected', $$UPDATE candidate_track SET classification='confirmed_asteroid' WHERE track_id=1$$);
SELECT pg_temp.expect_fail('delete detection used by a track blocked', $$DELETE FROM detection WHERE detection_id=1$$);
SELECT pg_temp.expect_fail('delete observation used as input blocked', $$DELETE FROM observation WHERE observation_id=2$$);
SELECT pg_temp.expect_ok('delete track cascades to links', $$DELETE FROM candidate_track WHERE track_id=2$$);
-- documented gap: minimum cardinalities are NOT enforced by SQL
SELECT pg_temp.expect_ok('GAP: job with <2 inputs is accepted by SQL (app rule)', $$INSERT INTO comparison_job DEFAULT VALUES$$);
SELECT pg_temp.expect_ok('GAP: track with 1 detection accepted by SQL (app rule)', $q$DO $gap$ DECLARE tid bigint; BEGIN INSERT INTO candidate_track DEFAULT VALUES RETURNING track_id INTO tid; INSERT INTO track_detection(track_id, detection_id) VALUES (tid, 1); END $gap$$q$);

SELECT CASE WHEN ok THEN 'PASS' ELSE 'FAIL' END AS r, name FROM results ORDER BY 1 DESC, 2;
SELECT count(*) FILTER (WHERE ok) AS passed, count(*) FILTER (WHERE NOT ok) AS failed FROM results;

-- Ensure non-zero exit status if any test failed under \set ON_ERROR_STOP on
DO $$
DECLARE
    v_failed integer;
BEGIN
    SELECT count(*) INTO v_failed FROM results WHERE NOT ok;
    IF v_failed > 0 THEN
        RAISE EXCEPTION 'TEST SUITE FAILED: % test(s) failed out of %', v_failed, (SELECT count(*) FROM results);
    END IF;
END $$;

