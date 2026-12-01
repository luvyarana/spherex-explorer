-- Rollback tests for schema_v2_rollback.sql. Run on a scratch database
-- that has schema.sql + schema_v2_additions.sql applied and no v2-only
-- data. This file runs the rollback itself: first several times where it
-- must refuse (each time checking that the schema and the blocking row are
-- unchanged), then once for real, and then checks the result.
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
CREATE OR REPLACE FUNCTION pg_temp.check(n text, cond boolean) RETURNS void AS $$
  INSERT INTO results VALUES (n, coalesce(cond, false));
$$ LANGUAGE sql;
CREATE OR REPLACE FUNCTION pg_temp.has_col(t text, c text) RETURNS boolean AS $$
  SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = t AND column_name = c);
$$ LANGUAGE sql;

-- data the rollback can convert without losing anything
INSERT INTO comparison_job(parameters) VALUES ('{"rb":"queued"}');
INSERT INTO comparison_job(parameters, status, reason_code) VALUES ('{"rb":"rejected"}', 'rejected', 'BAND_POLICY_MISMATCH');
INSERT INTO comparison_job(parameters, status, reason_code) VALUES ('{"rb":"failed"}', 'failed', 'WORKER_KILLED');
INSERT INTO comparison_job(parameters, status, reason_code, error_message) VALUES ('{"rb":"failed-both"}', 'failed', 'ARCHIVE_TIMEOUT', 'IRSA did not answer');

-- 1. a row in a v2-only table blocks the rollback
INSERT INTO source(ra_deg, dec_deg) VALUES (1, 1);
\set ON_ERROR_STOP off
\ir schema_v2_rollback.sql
\set ON_ERROR_STOP on
SELECT pg_temp.check('refused while source has rows (schema unchanged)', to_regclass('source') IS NOT NULL AND pg_temp.has_col('comparison_job', 'job_type'));
SELECT pg_temp.check('refused rollback left job states unchanged', (SELECT status FROM comparison_job WHERE parameters='{"rb":"queued"}') = 'queued');
DELETE FROM source;

-- 2. populated v2 job fields block it (review: succeeded measurement job)
INSERT INTO comparison_job(parameters, status, job_type, attempt_count, execution_signature)
  VALUES ('{"rb":"measurement"}', 'succeeded', 'measurement', 2, 'sig-rollback-test');
\set ON_ERROR_STOP off
\ir schema_v2_rollback.sql
\set ON_ERROR_STOP on
SELECT pg_temp.check('refused with a v2 job type, attempt count and signature (schema unchanged)', pg_temp.has_col('comparison_job', 'execution_signature'));
SELECT pg_temp.check('that job row is unchanged',
  (SELECT job_type || '|' || attempt_count || '|' || execution_signature FROM comparison_job WHERE parameters='{"rb":"measurement"}') = 'measurement|2|sig-rollback-test');
DELETE FROM comparison_job WHERE parameters='{"rb":"measurement"}';

-- 3. a running job holding a lease blocks it (review: active leases)
INSERT INTO comparison_job(parameters, status, lease_token, lease_expires_at)
  VALUES ('{"rb":"leased"}', 'running', '00000000-0000-0000-0000-00000000000a', now() + interval '5 minutes');
\set ON_ERROR_STOP off
\ir schema_v2_rollback.sql
\set ON_ERROR_STOP on
SELECT pg_temp.check('refused while a job holds a lease (schema unchanged)', pg_temp.has_col('comparison_job', 'lease_token'));
SELECT pg_temp.check('the lease is intact', (SELECT lease_token FROM comparison_job WHERE parameters='{"rb":"leased"}') = '00000000-0000-0000-0000-00000000000a');
DELETE FROM comparison_job WHERE parameters='{"rb":"leased"}';

-- 4. a populated v2 column on a v1 table blocks it
INSERT INTO spectral_band(band_name, wavelength_min_um, wavelength_max_um) VALUES ('RB', 1, 2);
INSERT INTO observation(archive_id, band_id, observation_time, ra_center_deg, dec_center_deg, data_product, fits_uri, sha256)
  SELECT 'RB_O1', band_id, now(), 1, 1, 'spectral_image', '/d/rb1.fits', repeat('c', 64) FROM spectral_band WHERE band_name='RB';
\set ON_ERROR_STOP off
\ir schema_v2_rollback.sql
\set ON_ERROR_STOP on
SELECT pg_temp.check('refused while an observation has a checksum (schema unchanged)', pg_temp.has_col('observation', 'sha256'));
SELECT pg_temp.check('the checksum is intact', (SELECT sha256 FROM observation WHERE archive_id='RB_O1') = repeat('c', 64));
UPDATE observation SET sha256 = NULL WHERE archive_id='RB_O1';

-- 5. an artifact checksum blocks it (job-level artifacts cannot carry a
--    non-primary plane at all: test_schema_v2.sql section 13)
INSERT INTO processing_artifact(job_id, artifact_type, storage_uri, sha256)
  SELECT job_id, 'difference_fits', '/o/rb.fits', repeat('d', 64) FROM comparison_job WHERE parameters='{"rb":"queued"}';
\set ON_ERROR_STOP off
\ir schema_v2_rollback.sql
\set ON_ERROR_STOP on
SELECT pg_temp.check('refused while an artifact has a checksum (schema unchanged)', pg_temp.has_col('processing_artifact', 'sha256'));
UPDATE processing_artifact SET sha256 = NULL WHERE storage_uri='/o/rb.fits';

-- 6. nothing blocks it now: roll back for real
\ir schema_v2_rollback.sql
SELECT pg_temp.check('v2 tables gone', to_regclass('source') IS NULL AND to_regclass('candidate_review') IS NULL
       AND to_regclass('source_measurement') IS NULL AND to_regclass('difference_residual') IS NULL
       AND to_regclass('residual_detection') IS NULL);
SELECT pg_temp.check('v2 columns gone', NOT pg_temp.has_col('comparison_job', 'job_type')
       AND NOT pg_temp.has_col('comparison_input', 'plane_selector')
       AND NOT pg_temp.has_col('detection', 'ra_deg') AND NOT pg_temp.has_col('observation', 'sha256'));
SELECT pg_temp.check('v2 functions and triggers gone', NOT EXISTS (SELECT 1 FROM pg_proc WHERE proname IN
       ('candidate_review_append_only', 'difference_residual_artifact_type', 'processing_artifact_residual_type')));
SELECT pg_temp.check('queued became pending', (SELECT status FROM comparison_job WHERE parameters='{"rb":"queued"}') = 'pending');
SELECT pg_temp.check('rejected became failed with its reason kept', (SELECT status||':'||error_message FROM comparison_job WHERE parameters='{"rb":"rejected"}') = 'failed:BAND_POLICY_MISMATCH');
SELECT pg_temp.check('failed job keeps its reason as error text', (SELECT error_message FROM comparison_job WHERE parameters='{"rb":"failed"}') = 'WORKER_KILLED');
SELECT pg_temp.check('reason and error text are combined, not overwritten', (SELECT error_message FROM comparison_job WHERE parameters='{"rb":"failed-both"}') = 'ARCHIVE_TIMEOUT: IRSA did not answer');
SELECT pg_temp.check('no v2 job states remain', NOT EXISTS (SELECT 1 FROM comparison_job WHERE status NOT IN ('pending','running','succeeded','failed')));
SELECT pg_temp.expect_fail('v1 status check back (queued rejected)', $$INSERT INTO comparison_job(status) VALUES ('queued')$$);
SELECT pg_temp.expect_ok('v1 default status is pending again', $q$DO $x$ DECLARE s text; BEGIN INSERT INTO comparison_job DEFAULT VALUES RETURNING status INTO s; IF s <> 'pending' THEN RAISE EXCEPTION '%', s; END IF; END $x$$q$);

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
