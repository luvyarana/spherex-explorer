-- Upgrade test for schema_v21_additions.sql. Run on an EMPTY scratch
-- database: it applies schema.sql and schema_v2_additions.sql itself,
-- adds rows the v2.1 track rule forbids, and checks that the upgrade
-- refuses without changing anything, then succeeds once the data is fixed.
\set ON_ERROR_STOP on
\ir schema.sql
\ir schema_v2_additions.sql
CREATE TEMP TABLE results(name text, ok boolean);
CREATE FUNCTION pg_temp.check(n text, cond boolean) RETURNS void AS $$
  INSERT INTO results VALUES (n, coalesce(cond, false));
$$ LANGUAGE sql;
CREATE FUNCTION pg_temp.has_col(t text, c text) RETURNS boolean AS $$
  SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name=t AND column_name=c);
$$ LANGUAGE sql;

INSERT INTO spectral_band(band_name,wavelength_min_um,wavelength_max_um) VALUES ('UB',1,2);
INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri)
  SELECT x, band_id, now(), 1, 1, 'spectral_image', '/d/'||x FROM spectral_band, unnest(ARRAY['U_O1','U_O2']) x;
INSERT INTO comparison_job(parameters) VALUES ('{"u":1}');
INSERT INTO comparison_input(job_id,observation_id,input_order)
  SELECT job_id, observation_id, row_number() OVER (ORDER BY archive_id) FROM comparison_job, observation;
INSERT INTO detection(job_id,observation_id,x_pixel,y_pixel,flux,flux_uncertainty,positional_uncertainty)
  SELECT job_id, observation_id, 10 + n, 10, 5, 1, 0.2 FROM comparison_input, generate_series(0, 1) n;
INSERT INTO candidate_track DEFAULT VALUES;
-- a track holding BOTH detections of observation U_O1 (forbidden in v2.1)
INSERT INTO track_detection(track_id,detection_id)
  SELECT t.track_id, d.detection_id FROM candidate_track t, detection d
  JOIN observation o USING (observation_id) WHERE o.archive_id='U_O1';
-- and one detection of U_O2
INSERT INTO track_detection(track_id,detection_id)
  SELECT t.track_id, min(d.detection_id) FROM candidate_track t, detection d
  JOIN observation o USING (observation_id) WHERE o.archive_id='U_O2' GROUP BY t.track_id;

\set ON_ERROR_STOP off
\ir schema_v21_additions.sql
\set ON_ERROR_STOP on
SELECT pg_temp.check('upgrade refused while a track holds two detections of one observation', NOT pg_temp.has_col('track_detection','observation_id'));
SELECT pg_temp.check('nothing else changed: no public_id, no value_status', NOT pg_temp.has_col('observation','public_id') AND NOT pg_temp.has_col('source_measurement','value_status'));
SELECT pg_temp.check('the offending links are intact', (SELECT count(*) FROM track_detection) = 3);

-- fix the data: keep one detection of U_O1 in the track
DELETE FROM track_detection WHERE detection_id = (
  SELECT max(d.detection_id) FROM detection d JOIN observation o USING (observation_id) WHERE o.archive_id='U_O1');
\ir schema_v21_additions.sql
SELECT pg_temp.check('upgrade succeeds once the data is fixed', pg_temp.has_col('track_detection','observation_id'));
SELECT pg_temp.check('observation_id copied from each detection', NOT EXISTS (
  SELECT 1 FROM track_detection td JOIN detection d USING (detection_id) WHERE td.observation_id <> d.observation_id));
SELECT pg_temp.check('existing rows got public_ids', NOT EXISTS (SELECT 1 FROM observation WHERE public_id IS NULL)
       AND (SELECT count(DISTINCT public_id) FROM detection) = (SELECT count(*) FROM detection));
SELECT pg_temp.check('existing measurements are measured (none here)', NOT EXISTS (SELECT 1 FROM source_measurement WHERE value_status <> 'measured'));

SELECT CASE WHEN ok THEN 'PASS' ELSE 'FAIL' END AS r, name FROM results ORDER BY 1 DESC, 2;
SELECT count(*) FILTER (WHERE ok) AS passed, count(*) FILTER (WHERE NOT ok) AS failed FROM results;
DO $$ BEGIN IF EXISTS (SELECT 1 FROM results WHERE NOT ok) THEN
  RAISE EXCEPTION 'TEST SUITE FAILED: % test(s) failed', (SELECT count(*) FROM results WHERE NOT ok); END IF; END $$;
