-- Rollback test for schema_v21_rollback.sql. Run on a scratch database
-- that has schema.sql, schema_v2_additions.sql and schema_v21_additions.sql
-- applied and nothing else.
\set ON_ERROR_STOP on
CREATE TEMP TABLE results(name text, ok boolean);
CREATE FUNCTION pg_temp.check(n text, cond boolean) RETURNS void AS $$
  INSERT INTO results VALUES (n, coalesce(cond, false));
$$ LANGUAGE sql;
CREATE FUNCTION pg_temp.has_col(t text, c text) RETURNS boolean AS $$
  SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name=t AND column_name=c);
$$ LANGUAGE sql;

INSERT INTO spectral_band(band_name,wavelength_min_um,wavelength_max_um) VALUES ('RB21',1,2);
INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri)
  SELECT 'level2_R21_O1', band_id, now(), 1, 1, 'spectral_image', '/d/r21' FROM spectral_band WHERE band_name='RB21';
INSERT INTO comparison_job(parameters, job_type) VALUES ('{"r21":1}', 'measurement');
INSERT INTO comparison_input(job_id,observation_id,input_order)
  SELECT job_id, observation_id, 1 FROM comparison_job, observation WHERE parameters='{"r21":1}';
INSERT INTO source(ra_deg,dec_deg) VALUES (1,1);
INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit)
  SELECT ci.job_id, ci.observation_id, s.source_id, 'aperture', 1, 1, 2.5, 0.4, 'uJy' FROM comparison_input ci, source s;
INSERT INTO source_measurement(job_id,observation_id,source_id,method,ra_deg,dec_deg,flux_unit,uncertainty_status,value_status)
  SELECT ci.job_id, ci.observation_id, s.source_id, 'forced_fixed', 1, 1, 'uJy', 'unavailable', 'masked' FROM comparison_input ci, source s;

-- 1. a masked measurement blocks the rollback
\set ON_ERROR_STOP off
\ir schema_v21_rollback.sql
\set ON_ERROR_STOP on
SELECT pg_temp.check('refused while a masked measurement exists (schema unchanged)', pg_temp.has_col('source_measurement','value_status') AND pg_temp.has_col('observation','public_id'));
SELECT pg_temp.check('both measurements intact', (SELECT count(*) FROM source_measurement) = 2);

-- 2. without it, roll back for real
DELETE FROM source_measurement WHERE value_status = 'masked';
\ir schema_v21_rollback.sql
SELECT pg_temp.check('v2.1 columns gone', NOT pg_temp.has_col('source_measurement','value_status')
       AND NOT pg_temp.has_col('observation','public_id') AND NOT pg_temp.has_col('track_detection','observation_id'));
SELECT pg_temp.check('the measured row kept its flux', (SELECT flux FROM source_measurement) = 2.5);
SELECT pg_temp.check('flux is NOT NULL again (v2)', (SELECT is_nullable FROM information_schema.columns WHERE table_name='source_measurement' AND column_name='flux') = 'NO');
SELECT pg_temp.check('unit and archive_id checks gone', NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname IN
       ('ck_measurement_flux_unit_ujy','ck_observation_archive_id_format','ck_observation_data_release_format')));
SELECT pg_temp.check('detection flux comments gone', col_description('detection'::regclass,
       (SELECT attnum FROM pg_attribute WHERE attrelid='detection'::regclass AND attname='flux')) IS NULL);
SELECT pg_temp.check('track_detection FK back to detection_id alone', EXISTS (SELECT 1 FROM pg_constraint WHERE conname='track_detection_detection_id_fkey'));

SELECT CASE WHEN ok THEN 'PASS' ELSE 'FAIL' END AS r, name FROM results ORDER BY 1 DESC, 2;
SELECT count(*) FILTER (WHERE ok) AS passed, count(*) FILTER (WHERE NOT ok) AS failed FROM results;
DO $$ BEGIN IF EXISTS (SELECT 1 FROM results WHERE NOT ok) THEN
  RAISE EXCEPTION 'TEST SUITE FAILED: % test(s) failed', (SELECT count(*) FROM results WHERE NOT ok); END IF; END $$;
