-- Upgrade tests for schema_v2_additions.sql on data that v1 allows but v2
-- constrains. Run on an EMPTY scratch database: this file applies
-- schema.sql, inserts legacy v1 rows, runs the upgrade itself, then checks
-- how the rows were converted. psql must run with ON_ERROR_STOP=1, so a
-- failed upgrade fails the run.
CREATE TEMP TABLE results(name text, ok boolean);
CREATE OR REPLACE FUNCTION pg_temp.check(n text, cond boolean) RETURNS void AS $$
  INSERT INTO results VALUES (n, coalesce(cond, false));
$$ LANGUAGE sql;

\ir schema.sql

-- legacy v1 rows
INSERT INTO comparison_job(parameters) VALUES ('{"up":"pending"}');
INSERT INTO comparison_job(parameters, status) VALUES ('{"up":"failed-no-text"}', 'failed');
INSERT INTO comparison_job(parameters, status, error_message) VALUES ('{"up":"failed-with-text"}', 'failed', 'disk full');
INSERT INTO comparison_job(parameters, status) VALUES ('{"up":"succeeded"}', 'succeeded');

\ir schema_v2_additions.sql

SELECT pg_temp.check('upgrade completed (v2 columns exist)',
  EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'comparison_job' AND column_name = 'reason_code'));
SELECT pg_temp.check('pending job became queued',
  (SELECT status FROM comparison_job WHERE parameters = '{"up":"pending"}') = 'queued');
SELECT pg_temp.check('failed job with no error text got the legacy reason code',
  (SELECT reason_code FROM comparison_job WHERE parameters = '{"up":"failed-no-text"}') = 'LEGACY_V1_FAILED_NO_DETAIL');
SELECT pg_temp.check('failed job with error text kept it and got no reason code',
  (SELECT error_message || '|' || coalesce(reason_code, 'none') FROM comparison_job WHERE parameters = '{"up":"failed-with-text"}') = 'disk full|none');
SELECT pg_temp.check('succeeded job unchanged',
  (SELECT status || '|' || coalesce(reason_code, 'none') FROM comparison_job WHERE parameters = '{"up":"succeeded"}') = 'succeeded|none');
SELECT pg_temp.check('reason-required check is in place after the upgrade',
  EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_job_reason_required'));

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
