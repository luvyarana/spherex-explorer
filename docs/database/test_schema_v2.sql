-- Structural tests for schema_v2_additions.sql. Run on a scratch database
-- after schema.sql + schema_v2_additions.sql (fresh or upgraded). The
-- fixture rows below are created here, so it does not depend on
-- test_schema.sql having run. Each expect_fail must raise.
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

-- fixtures (ids looked up by name so the file works on a non-empty database)
INSERT INTO spectral_band(band_name,wavelength_min_um,wavelength_max_um) VALUES ('V2B',2.0,2.4);
INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri)
 SELECT x, (SELECT band_id FROM spectral_band WHERE band_name='V2B'), now(), 50, -10, 'spectral_image', '/d/'||x||'.fits'
 FROM unnest(ARRAY['level2_V2_O1','level2_V2_O2']) x;
CREATE TEMP TABLE ids AS SELECT
  (SELECT observation_id FROM observation WHERE archive_id='level2_V2_O1') AS o1,
  (SELECT observation_id FROM observation WHERE archive_id='level2_V2_O2') AS o2;
INSERT INTO comparison_job(parameters) VALUES ('{"v2":1}');
INSERT INTO comparison_job(parameters, job_type) VALUES ('{"v2":2}', 'measurement');
ALTER TABLE ids ADD COLUMN j1 bigint, ADD COLUMN j2 bigint;
UPDATE ids SET j1=(SELECT job_id FROM comparison_job WHERE parameters='{"v2":1}'),
               j2=(SELECT job_id FROM comparison_job WHERE parameters='{"v2":2}');
INSERT INTO comparison_input SELECT j1,o1,1 FROM ids;
INSERT INTO comparison_input SELECT j1,o2,2 FROM ids;
INSERT INTO comparison_input SELECT j2,o2,1 FROM ids;
INSERT INTO detection(job_id,observation_id,x_pixel,y_pixel,flux,flux_uncertainty,positional_uncertainty)
 SELECT j1,o2,10,10,5,1,0.2 FROM ids;
INSERT INTO candidate_track DEFAULT VALUES;
CREATE TEMP TABLE t AS SELECT max(track_id) AS tr, (SELECT max(detection_id) FROM detection) AS det FROM candidate_track;
INSERT INTO source(ra_deg,dec_deg) VALUES (50,-10);
CREATE TEMP TABLE s AS SELECT max(source_id) AS src FROM source;
-- helpers so tests read simply
CREATE FUNCTION pg_temp.v(n text) RETURNS bigint AS $$
  SELECT CASE n WHEN 'o1' THEN o1 WHEN 'o2' THEN o2 WHEN 'j1' THEN j1 WHEN 'j2' THEN j2 END FROM ids
$$ LANGUAGE sql;

-- 1. job states, types, reason codes
SELECT pg_temp.expect_ok('new job defaults to queued', $q$DO $x$ BEGIN IF (SELECT status FROM comparison_job WHERE job_id=pg_temp.v('j1'))<>'queued' THEN RAISE EXCEPTION 'not queued'; END IF; END $x$$q$);
SELECT pg_temp.expect_ok('no pending jobs remain after upgrade', $q$DO $x$ BEGIN IF EXISTS (SELECT 1 FROM comparison_job WHERE status='pending') THEN RAISE EXCEPTION 'pending left'; END IF; END $x$$q$);
SELECT pg_temp.expect_fail('old pending state rejected', $$UPDATE comparison_job SET status='pending' WHERE job_id=pg_temp.v('j1')$$);
SELECT pg_temp.expect_fail('unknown job_type rejected', $$UPDATE comparison_job SET job_type='export' WHERE job_id=pg_temp.v('j1')$$);
SELECT pg_temp.expect_fail('rejected job without reason rejected', $$UPDATE comparison_job SET status='rejected' WHERE job_id=pg_temp.v('j1')$$);
SELECT pg_temp.expect_ok('rejected job with reason code', $$UPDATE comparison_job SET status='rejected', reason_code='BAND_POLICY_MISMATCH' WHERE job_id=pg_temp.v('j1')$$);
SELECT pg_temp.expect_fail('reason code on succeeded job rejected', $$UPDATE comparison_job SET status='succeeded' WHERE job_id=pg_temp.v('j1')$$);
SELECT pg_temp.expect_ok('retrying job may carry error text', $$UPDATE comparison_job SET status='retrying', reason_code='BROKER_TIMEOUT', error_message='timeout', attempt_count=1 WHERE job_id=pg_temp.v('j1')$$);
SELECT pg_temp.expect_fail('negative attempt_count rejected', $$UPDATE comparison_job SET attempt_count=-1 WHERE job_id=pg_temp.v('j1')$$);

-- 2. leases and execution signature
SELECT pg_temp.expect_fail('lease on non-running job rejected', $$UPDATE comparison_job SET lease_token='00000000-0000-0000-0000-000000000001', lease_expires_at=now() WHERE job_id=pg_temp.v('j1')$$);
SELECT pg_temp.expect_ok('lease on running job', $$UPDATE comparison_job SET status='running', reason_code=NULL, error_message=NULL, lease_token='00000000-0000-0000-0000-000000000001', lease_expires_at=now()+interval '5 min' WHERE job_id=pg_temp.v('j1')$$);
SELECT pg_temp.expect_fail('lease token without expiry rejected', $$UPDATE comparison_job SET lease_expires_at=NULL WHERE job_id=pg_temp.v('j1')$$);
SELECT pg_temp.expect_ok('first succeeded job with signature', $$UPDATE comparison_job SET status='succeeded', lease_token=NULL, lease_expires_at=NULL, execution_signature='sig-A' WHERE job_id=pg_temp.v('j1')$$);
SELECT pg_temp.expect_ok('failed attempt may reuse signature', $$INSERT INTO comparison_job(status, reason_code, execution_signature) VALUES ('failed','WORKER_KILLED','sig-A')$$);
SELECT pg_temp.expect_fail('second succeeded job with same signature rejected', $$INSERT INTO comparison_job(status, execution_signature) VALUES ('succeeded','sig-A')$$);
SELECT pg_temp.expect_ok('ingest job with no inputs accepted', $$INSERT INTO comparison_job(job_type) VALUES ('ingest')$$);

-- 3. observation manifest fields
SELECT pg_temp.expect_ok('valid sha256, release and native time', $$UPDATE observation SET sha256=repeat('a',64), data_release='qr1', retrieved_at=now(), native_time='60500.25', native_time_scale='tdb' WHERE observation_id=pg_temp.v('o1')$$);
SELECT pg_temp.expect_fail('malformed sha256 rejected', $$UPDATE observation SET sha256='ABC' WHERE observation_id=pg_temp.v('o1')$$);
SELECT pg_temp.expect_fail('native time without scale rejected', $$UPDATE observation SET native_time='60500.5', native_time_scale=NULL WHERE observation_id=pg_temp.v('o1')$$);

-- 4. artifacts
SELECT pg_temp.expect_ok('new artifact kinds accepted', $$INSERT INTO processing_artifact(job_id,artifact_type,storage_uri,sha256) VALUES (pg_temp.v('j1'),'variance_fits','/o/v2var.fits',repeat('b',64)), (pg_temp.v('j1'),'run_manifest','/o/v2man.json',NULL), (pg_temp.v('j1'),'display_tile','/o/v2tile.png',NULL)$$);
SELECT pg_temp.expect_ok('v1 artifact kinds still accepted', $$INSERT INTO processing_artifact(job_id,artifact_type,storage_uri) VALUES (pg_temp.v('j1'),'difference_fits','/o/v2diff.fits')$$);
SELECT pg_temp.expect_fail('unknown artifact kind still rejected', $$INSERT INTO processing_artifact(job_id,artifact_type,storage_uri) VALUES (pg_temp.v('j1'),'exe','/o/v2x')$$);

-- 5. detection sky position
SELECT pg_temp.expect_ok('detection with ICRS position and covariance', $$UPDATE detection SET ra_deg=50.001, dec_deg=-10.001, sigma_ra_arcsec=0.4, sigma_dec_arcsec=0.5, ra_dec_corr=0.1 WHERE detection_id=(SELECT det FROM t)$$);
SELECT pg_temp.expect_ok('RA just below 360 accepted (wrap side)', $$UPDATE detection SET ra_deg=359.9999 WHERE detection_id=(SELECT det FROM t)$$);
SELECT pg_temp.expect_fail('RA of 360 rejected', $$UPDATE detection SET ra_deg=360 WHERE detection_id=(SELECT det FROM t)$$);
SELECT pg_temp.expect_fail('ra without dec rejected', $$UPDATE detection SET dec_deg=NULL WHERE detection_id=(SELECT det FROM t)$$);
SELECT pg_temp.expect_fail('correlation outside [-1,1] rejected', $$UPDATE detection SET ra_dec_corr=1.5 WHERE detection_id=(SELECT det FROM t)$$);
SELECT pg_temp.expect_ok('v1-style detection without sky position still accepted', $$INSERT INTO detection(job_id,observation_id,x_pixel,y_pixel,flux,flux_uncertainty,positional_uncertainty) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),20,20,3,1,0.3)$$);

-- 6. track fit quality
SELECT pg_temp.expect_fail('motion sigma without motion fit rejected', $$UPDATE candidate_track SET motion_sigma_ra=1, motion_sigma_dec=1 WHERE track_id=(SELECT tr FROM t)$$);
SELECT pg_temp.expect_ok('motion fit with sigma, chi2 and flags', $$UPDATE candidate_track SET estimated_motion_ra=10, estimated_motion_dec=-3, motion_sigma_ra=0.5, motion_sigma_dec=0.6, fit_reduced_chi2=1.1, quality_flags=4 WHERE track_id=(SELECT tr FROM t)$$);
SELECT pg_temp.expect_fail('negative quality flags rejected', $$UPDATE candidate_track SET quality_flags=-1 WHERE track_id=(SELECT tr FROM t)$$);

-- 7. append-only reviews
SELECT pg_temp.expect_ok('append a review', $$INSERT INTO candidate_review(track_id,reviewer,decision,rationale,evidence_uri) VALUES ((SELECT tr FROM t),'Sainy','inconclusive','two epochs only','/o/v2man.json')$$);
SELECT pg_temp.expect_ok('append a second review', $$INSERT INTO candidate_review(track_id,reviewer,decision,rationale) VALUES ((SELECT tr FROM t),'Luvya','confirm','third epoch matches fit')$$);
SELECT pg_temp.expect_fail('editing a review rejected', $$UPDATE candidate_review SET decision='reject' WHERE track_id=(SELECT tr FROM t)$$);
SELECT pg_temp.expect_fail('deleting a review rejected', $$DELETE FROM candidate_review WHERE track_id=(SELECT tr FROM t)$$);
SELECT pg_temp.expect_fail('review without rationale rejected', $$INSERT INTO candidate_review(track_id,reviewer,decision,rationale) VALUES ((SELECT tr FROM t),'Sainy','reject','')$$);
SELECT pg_temp.expect_fail('unknown decision rejected', $$INSERT INTO candidate_review(track_id,reviewer,decision,rationale) VALUES ((SELECT tr FROM t),'Sainy','discovery','x')$$);
SELECT pg_temp.expect_fail('deleting a reviewed track blocked', $$DELETE FROM candidate_track WHERE track_id=(SELECT tr FROM t)$$);

-- 8. measurements
SELECT pg_temp.expect_ok('aperture measurement of a source', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,aperture_radius_pix,flux,flux_uncertainty,flux_unit,wavelength_source,effective_wavelength_um) VALUES (pg_temp.v('j2'),pg_temp.v('o2'),(SELECT src FROM s),'aperture',50,-10,3,12.5,0.8,'uJy','local_response',2.2)$$);
SELECT pg_temp.expect_ok('negative low-SNR forced flux kept', $$INSERT INTO source_measurement(job_id,observation_id,track_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),(SELECT tr FROM t),'forced_track',50,-10,-0.3,0.9,'uJy')$$);
SELECT pg_temp.expect_ok('3-sigma upper limit', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit,is_upper_limit,limit_sigma) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),(SELECT src FROM s),'forced_fixed',50,-10,2.7,0.9,'uJy',true,3)$$);
SELECT pg_temp.expect_fail('upper limit without confidence rejected', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit,is_upper_limit) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),(SELECT src FROM s),'forced_fixed',50,-10,2.7,0.9,'uJy',true)$$);
-- PR #2 review: a measurement has exactly one target
SELECT pg_temp.expect_fail('measurement naming both a source and a track rejected', $$INSERT INTO source_measurement(job_id,observation_id,source_id,track_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),(SELECT src FROM s),(SELECT tr FROM t),'aperture',50,-10,4,1,'uJy')$$);
SELECT pg_temp.expect_fail('measurement naming no target rejected', $$INSERT INTO source_measurement(job_id,observation_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),'aperture',50,-10,4,1,'uJy')$$);
SELECT pg_temp.expect_ok('measurement of a track only', $$INSERT INTO source_measurement(job_id,observation_id,track_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),(SELECT tr FROM t),'psf',50,-10,4,1,'uJy')$$);
SELECT pg_temp.expect_fail('fixed-position forced photometry on a track rejected', $$INSERT INTO source_measurement(job_id,observation_id,track_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),(SELECT tr FROM t),'forced_fixed',50,-10,4,1,'uJy')$$);
SELECT pg_temp.expect_fail('measurement with neither source nor track rejected', $$INSERT INTO source_measurement(job_id,observation_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),'aperture',50,-10,1,1,'uJy')$$);
SELECT pg_temp.expect_fail('forced_track without track rejected', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),(SELECT src FROM s),'forced_track',50,-10,1,1,'uJy')$$);
SELECT pg_temp.expect_fail('measurement on non-input observation rejected', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit) VALUES (pg_temp.v('j2'),pg_temp.v('o1'),(SELECT src FROM s),'aperture',50,-10,1,1,'uJy')$$);
SELECT pg_temp.expect_fail('zero flux uncertainty rejected', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),(SELECT src FROM s),'aperture',50,-10,1,0,'uJy')$$);
SELECT pg_temp.expect_fail('deleting a measured source blocked', $$DELETE FROM source WHERE source_id=(SELECT src FROM s)$$);
SELECT pg_temp.expect_ok('light curve query groups by band via observation', $$SELECT o.band_id, o.observation_time, m.flux FROM source_measurement m JOIN observation o USING (observation_id) WHERE m.source_id=(SELECT src FROM s) ORDER BY 1,2$$);
SELECT pg_temp.expect_ok('deleting a job cascades to its measurements', $$DELETE FROM comparison_job WHERE job_id=pg_temp.v('j2')$$);


-- 9. plane selectors (same observation twice in one job, different planes)
INSERT INTO comparison_job(parameters) VALUES ('{"v2":3}');
ALTER TABLE ids ADD COLUMN j3 bigint;
UPDATE ids SET j3=(SELECT job_id FROM comparison_job WHERE parameters='{"v2":3}');
CREATE OR REPLACE FUNCTION pg_temp.v(n text) RETURNS bigint AS $$
  SELECT CASE n WHEN 'o1' THEN o1 WHEN 'o2' THEN o2 WHEN 'j1' THEN j1 WHEN 'j2' THEN j2 WHEN 'j3' THEN j3 END FROM ids
$$ LANGUAGE sql;
SELECT pg_temp.expect_ok('existing inputs default to primary plane', $q$DO $x$ BEGIN IF EXISTS (SELECT 1 FROM comparison_input WHERE plane_selector IS DISTINCT FROM 'primary') THEN RAISE EXCEPTION 'non-primary'; END IF; END $x$$q$);
SELECT pg_temp.expect_ok('plane A of an observation as input 1', $$INSERT INTO comparison_input(job_id,observation_id,input_order,plane_selector) VALUES (pg_temp.v('j3'),pg_temp.v('o1'),1,'IMAGE[1]')$$);
SELECT pg_temp.expect_ok('plane B of the same observation as input 2', $$INSERT INTO comparison_input(job_id,observation_id,input_order,plane_selector) VALUES (pg_temp.v('j3'),pg_temp.v('o1'),2,'IMAGE[2]')$$);
SELECT pg_temp.expect_fail('same plane twice in one job rejected', $$INSERT INTO comparison_input(job_id,observation_id,input_order,plane_selector) VALUES (pg_temp.v('j3'),pg_temp.v('o1'),3,'IMAGE[1]')$$);
SELECT pg_temp.expect_fail('empty plane selector rejected', $$INSERT INTO comparison_input(job_id,observation_id,input_order,plane_selector) VALUES (pg_temp.v('j3'),pg_temp.v('o2'),3,'')$$);
SELECT pg_temp.expect_ok('detection on plane B', $$INSERT INTO detection(job_id,observation_id,plane_selector,x_pixel,y_pixel,flux,flux_uncertainty,positional_uncertainty) VALUES (pg_temp.v('j3'),pg_temp.v('o1'),'IMAGE[2]',5,5,2,1,0.2)$$);
SELECT pg_temp.expect_ok('same pixel on plane A is a different detection', $$INSERT INTO detection(job_id,observation_id,plane_selector,x_pixel,y_pixel,flux,flux_uncertainty,positional_uncertainty) VALUES (pg_temp.v('j3'),pg_temp.v('o1'),'IMAGE[1]',5,5,2,1,0.2)$$);
SELECT pg_temp.expect_fail('detection on a plane that is not an input rejected', $$INSERT INTO detection(job_id,observation_id,plane_selector,x_pixel,y_pixel,flux,flux_uncertainty,positional_uncertainty) VALUES (pg_temp.v('j3'),pg_temp.v('o1'),'IMAGE[9]',5,5,2,1,0.2)$$);
SELECT pg_temp.expect_fail('artifact scoped to a non-input plane rejected', $$INSERT INTO processing_artifact(job_id,observation_id,plane_selector,artifact_type,storage_uri) VALUES (pg_temp.v('j3'),pg_temp.v('o1'),'IMAGE[9]','reprojected_fits','/o/v2p9.fits')$$);
SELECT pg_temp.expect_ok('measurement on plane B', $$INSERT INTO source_measurement(job_id,observation_id,plane_selector,source_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit) VALUES (pg_temp.v('j3'),pg_temp.v('o1'),'IMAGE[2]',(SELECT src FROM s),'aperture',50,-10,4,1,'uJy')$$);

-- 10. difference residuals, separate from epoch detections
INSERT INTO processing_artifact(job_id,artifact_type,storage_uri) VALUES (pg_temp.v('j3'),'difference_fits','/o/v2j3diff.fits'), (pg_temp.v('j3'),'run_manifest','/o/v2j3man.json');
CREATE TEMP TABLE art AS SELECT
  (SELECT artifact_id FROM processing_artifact WHERE storage_uri='/o/v2j3diff.fits') AS diff,
  (SELECT artifact_id FROM processing_artifact WHERE storage_uri='/o/v2j3man.json') AS man,
  (SELECT detection_id FROM detection WHERE job_id=(SELECT j3 FROM ids) AND plane_selector='IMAGE[2]') AS det3;
SELECT pg_temp.expect_ok('signed negative residual on a difference artifact', $$INSERT INTO difference_residual(artifact_id,job_id,artifact_type,x_pixel,y_pixel,peak_z,signed_flux,flux_uncertainty,npix) VALUES ((SELECT diff FROM art),pg_temp.v('j3'),'difference_fits',12.5,8.25,-6.2,-3.1,0.5,7)$$);
SELECT pg_temp.expect_fail('residual on a non-difference artifact rejected (type check)', $$INSERT INTO difference_residual(artifact_id,job_id,artifact_type,x_pixel,y_pixel,peak_z,npix) VALUES ((SELECT man FROM art),pg_temp.v('j3'),'run_manifest',1,1,5,3)$$);
SELECT pg_temp.expect_fail('residual misstating its artifact type rejected (FK)', $$INSERT INTO difference_residual(artifact_id,job_id,artifact_type,x_pixel,y_pixel,peak_z,npix) VALUES ((SELECT man FROM art),pg_temp.v('j3'),'difference_fits',1,1,5,3)$$);
SELECT pg_temp.expect_fail('residual misstating its job rejected (FK)', $$INSERT INTO difference_residual(artifact_id,job_id,artifact_type,x_pixel,y_pixel,peak_z,npix) VALUES ((SELECT diff FROM art),pg_temp.v('j1'),'difference_fits',1,1,5,3)$$);
SELECT pg_temp.expect_fail('residual with zero footprint rejected', $$INSERT INTO difference_residual(artifact_id,job_id,artifact_type,x_pixel,y_pixel,peak_z,npix) VALUES ((SELECT diff FROM art),pg_temp.v('j3'),'difference_fits',2,2,5,0)$$);
SELECT pg_temp.expect_fail('residual uncertainty without flux rejected', $$INSERT INTO difference_residual(artifact_id,job_id,artifact_type,x_pixel,y_pixel,peak_z,flux_uncertainty,npix) VALUES ((SELECT diff FROM art),pg_temp.v('j3'),'difference_fits',3,3,5,0.5,4)$$);
SELECT pg_temp.expect_fail('duplicate residual position on one artifact rejected', $$INSERT INTO difference_residual(artifact_id,job_id,artifact_type,x_pixel,y_pixel,peak_z,npix) VALUES ((SELECT diff FROM art),pg_temp.v('j3'),'difference_fits',12.5,8.25,6,4)$$);
SELECT pg_temp.expect_ok('link residual to its supporting epoch detection', $$INSERT INTO residual_detection(residual_id,detection_id,job_id) SELECT residual_id,(SELECT det3 FROM art),pg_temp.v('j3') FROM difference_residual WHERE artifact_id=(SELECT diff FROM art)$$);
-- PR #2 review: a residual must not cite a detection from another job
SELECT pg_temp.expect_fail('link to a detection from another job rejected (detection FK, at commit)', $q$DO $x$ BEGIN INSERT INTO residual_detection(residual_id,detection_id,job_id) SELECT residual_id,(SELECT det FROM t),pg_temp.v('j3') FROM difference_residual WHERE artifact_id=(SELECT diff FROM art); SET CONSTRAINTS ALL IMMEDIATE; END $x$$q$);
SELECT pg_temp.expect_fail('link to a detection from another job rejected (residual FK)', $$INSERT INTO residual_detection(residual_id,detection_id,job_id) SELECT residual_id,(SELECT det FROM t),pg_temp.v('j1') FROM difference_residual WHERE artifact_id=(SELECT diff FROM art)$$);
SELECT pg_temp.expect_fail('deleting a detection that supports a residual blocked (at commit)', $q$DO $x$ BEGIN DELETE FROM residual_detection WHERE false; DELETE FROM source_measurement WHERE false; DELETE FROM detection WHERE detection_id=(SELECT det3 FROM art); SET CONSTRAINTS ALL IMMEDIATE; END $x$$q$);

-- 11. explicit unavailable uncertainty and wavelength source
SELECT pg_temp.expect_ok('measurement with unavailable uncertainty', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_unit,uncertainty_status) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),(SELECT src FROM s),'aperture',50,-10,7,'uJy','unavailable')$$);
SELECT pg_temp.expect_fail('unavailable uncertainty with a value rejected', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit,uncertainty_status) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),(SELECT src FROM s),'aperture',50,-10,7,1,'uJy','unavailable')$$);
SELECT pg_temp.expect_fail('measured uncertainty missing its value rejected', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_unit) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),(SELECT src FROM s),'aperture',50,-10,7,'uJy')$$);
SELECT pg_temp.expect_fail('upper limit without a measured uncertainty rejected', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_unit,uncertainty_status,is_upper_limit,limit_sigma) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),(SELECT src FROM s),'forced_fixed',50,-10,2,'uJy','unavailable',true,3)$$);
SELECT pg_temp.expect_ok('nominal band wavelength accepted', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit,wavelength_source,effective_wavelength_um) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),(SELECT src FROM s),'psf',50,-10,7,1,'uJy','nominal_band',2.2)$$);
SELECT pg_temp.expect_fail('local response without a wavelength rejected', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit,wavelength_source) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),(SELECT src FROM s),'psf',50,-10,7,1,'uJy','local_response')$$);
SELECT pg_temp.expect_fail('wavelength given while marked unavailable rejected', $$INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit,effective_wavelength_um) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),(SELECT src FROM s),'psf',50,-10,7,1,'uJy',2.2)$$);

-- 12. deleting a job that owns linked residuals, detections and measurements
SELECT pg_temp.expect_ok('measurement linked to a detection in the same job', $$INSERT INTO source_measurement(job_id,observation_id,plane_selector,source_id,detection_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit) VALUES (pg_temp.v('j3'),pg_temp.v('o1'),'IMAGE[2]',(SELECT src FROM s),(SELECT det3 FROM art),'psf',50,-10,4,1,'uJy')$$);
-- PR #2 decision (option A): detection_id is a detection on the measured image
SELECT pg_temp.expect_fail('measurement citing a detection on another plane rejected (at commit)', $q$DO $x$ BEGIN INSERT INTO source_measurement(job_id,observation_id,plane_selector,source_id,detection_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit) VALUES (pg_temp.v('j3'),pg_temp.v('o1'),'IMAGE[1]',(SELECT src FROM s),(SELECT det3 FROM art),'psf',50,-10,4,1,'uJy'); SET CONSTRAINTS ALL IMMEDIATE; END $x$$q$);
SELECT pg_temp.expect_fail('measurement citing a detection on another observation rejected (at commit)', $q$DO $x$ BEGIN INSERT INTO source_measurement(job_id,observation_id,source_id,detection_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit) VALUES (pg_temp.v('j1'),pg_temp.v('o1'),(SELECT src FROM s),(SELECT det FROM t),'psf',50,-10,4,1,'uJy'); SET CONSTRAINTS ALL IMMEDIATE; END $x$$q$);
SELECT pg_temp.expect_ok('separate measurement job may cite an earlier job''s detection on the same image', $q$DO $x$ DECLARE jm bigint; BEGIN INSERT INTO comparison_job(parameters, job_type) VALUES ('{"v2":6}', 'measurement') RETURNING job_id INTO jm; INSERT INTO comparison_input(job_id,observation_id,input_order) VALUES (jm, pg_temp.v('o2'), 1); INSERT INTO source_measurement(job_id,observation_id,source_id,detection_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit) VALUES (jm,pg_temp.v('o2'),(SELECT src FROM s),(SELECT det FROM t),'psf',50,-10,4,1,'uJy'); SET CONSTRAINTS ALL IMMEDIATE; END $x$$q$);
SELECT pg_temp.expect_ok('the cited detection belongs to another job on the same image', $q$DO $x$ BEGIN IF NOT EXISTS (SELECT 1 FROM source_measurement m JOIN detection d USING (detection_id) WHERE m.job_id <> d.job_id AND m.observation_id = d.observation_id AND m.plane_selector = d.plane_selector) THEN RAISE EXCEPTION 'no cross-job same-image link'; END IF; END $x$$q$);
SELECT pg_temp.expect_ok('forced photometry from another image leaves detection_id empty', $$INSERT INTO source_measurement(job_id,observation_id,plane_selector,track_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit,is_upper_limit,limit_sigma) VALUES (pg_temp.v('j3'),pg_temp.v('o1'),'IMAGE[1]',(SELECT tr FROM t),'forced_track',50,-10,0.5,1,'uJy',true,3)$$);
SELECT pg_temp.expect_fail('deleting a detection used by a measurement blocked (at commit)', $q$DO $x$ BEGIN DELETE FROM residual_detection WHERE detection_id=(SELECT det3 FROM art); DELETE FROM detection WHERE detection_id=(SELECT det3 FROM art); SET CONSTRAINTS ALL IMMEDIATE; END $x$$q$);
SELECT pg_temp.expect_ok('deleting that job cascades through residuals, links, detections and measurements', $$DELETE FROM comparison_job WHERE job_id=pg_temp.v('j3')$$);
SELECT pg_temp.expect_ok('nothing of the deleted job remains', $q$DO $x$ BEGIN IF EXISTS (SELECT 1 FROM comparison_input WHERE job_id=(SELECT j3 FROM ids)) OR EXISTS (SELECT 1 FROM difference_residual WHERE artifact_id=(SELECT diff FROM art)) THEN RAISE EXCEPTION 'leftovers'; END IF; END $x$$q$);


-- 13. artifact rules found in review (PR #2)
INSERT INTO comparison_job(parameters) VALUES ('{"v2":4}');
INSERT INTO processing_artifact(job_id,artifact_type,storage_uri)
  SELECT job_id,'difference_fits','/o/v2j4diff.fits' FROM comparison_job WHERE parameters='{"v2":4}';
INSERT INTO processing_artifact(job_id,artifact_type,storage_uri)
  SELECT job_id,'diagnostic_image','/o/v2j4diag.png' FROM comparison_job WHERE parameters='{"v2":4}';
INSERT INTO difference_residual(artifact_id,job_id,artifact_type,x_pixel,y_pixel,peak_z,npix)
  SELECT artifact_id,job_id,artifact_type,4,4,6,5 FROM processing_artifact WHERE storage_uri='/o/v2j4diff.fits';
SELECT pg_temp.expect_fail('artifact carrying residuals cannot be retyped to a non-difference type', $$UPDATE processing_artifact SET artifact_type='run_manifest' WHERE storage_uri='/o/v2j4diff.fits'$$);
SELECT pg_temp.expect_ok('artifact carrying residuals may become significance_fits', $$UPDATE processing_artifact SET artifact_type='significance_fits' WHERE storage_uri='/o/v2j4diff.fits'$$);
SELECT pg_temp.expect_ok('the residual copy of the type follows the retype', $q$DO $x$ BEGIN IF (SELECT r.artifact_type FROM difference_residual r JOIN processing_artifact a USING (artifact_id) WHERE a.storage_uri='/o/v2j4diff.fits') <> 'significance_fits' THEN RAISE EXCEPTION 'type copy stale'; END IF; END $x$$q$);
SELECT pg_temp.expect_fail('residual type copy cannot be changed on its own', $$UPDATE difference_residual SET artifact_type='difference_fits' WHERE artifact_id=(SELECT artifact_id FROM processing_artifact WHERE storage_uri='/o/v2j4diff.fits')$$);
SELECT pg_temp.expect_ok('artifact without residuals can be retyped freely', $$UPDATE processing_artifact SET artifact_type='other' WHERE storage_uri='/o/v2j4diag.png'$$);
SELECT pg_temp.expect_fail('job-level artifact on a non-primary plane rejected', $$INSERT INTO processing_artifact(job_id,plane_selector,artifact_type,storage_uri) SELECT job_id,'IMAGE[2]','difference_fits','/o/v2j4p2.fits' FROM comparison_job WHERE parameters='{"v2":4}'$$);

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
