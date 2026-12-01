-- Upgrade test for schema_v21_additions.sql. Run on an EMPTY scratch
-- database, from docs/database (it starts a second psql there to capture
-- the refusal message). It applies schema.sql and schema_v2_additions.sql
-- itself and fills them with rows that v2 accepts but v2.1 forbids:
-- lower-case plane selectors, a track holding two detections of one
-- observation, a flux in mJy, and archive identifiers that are not IRSA
-- product names. It checks that the upgrade refuses, names every problem
-- and changes nothing; that the fixes documented in assumptions.md
-- ("Upgrading an existing v2 database to v2.1") clear them; and that the
-- upgrade then succeeds and keeps existing measurements intact.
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

-- v2-valid data -------------------------------------------------------
INSERT INTO spectral_band(band_name,wavelength_min_um,wavelength_max_um) VALUES ('UB',1,2);
INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri,data_release)
  SELECT x, band_id, now(), 1, 1, 'spectral_image', '/d/'||x, 'DR1' FROM spectral_band, unnest(ARRAY['U_O1','U_O2']) x;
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

-- a legacy lower-case plane selector on an input, an artifact, a detection
-- and a measurement (v2 only required a non-empty selector)
INSERT INTO comparison_input(job_id,observation_id,input_order,plane_selector)
  SELECT job_id, observation_id, 3, 'image' FROM comparison_job, observation WHERE archive_id='U_O2';
INSERT INTO processing_artifact(job_id,observation_id,plane_selector,artifact_type,storage_uri)
  SELECT job_id, observation_id, 'image', 'variance_fits', '/o/u_var.fits' FROM comparison_input WHERE plane_selector='image';
INSERT INTO detection(job_id,observation_id,plane_selector,x_pixel,y_pixel,flux,flux_uncertainty,positional_uncertainty)
  SELECT job_id, observation_id, 'image', 30, 30, 5, 1, 0.2 FROM comparison_input WHERE plane_selector='image';

-- two measurements: one already in uJy (followed through the upgrade),
-- one in mJy on the lower-case plane
INSERT INTO comparison_job(parameters, job_type) VALUES ('{"u":2}', 'measurement');
INSERT INTO comparison_input(job_id,observation_id,input_order,plane_selector)
  SELECT j.job_id, o.observation_id, 1, 'primary' FROM comparison_job j, observation o WHERE j.parameters='{"u":2}' AND o.archive_id='U_O1';
INSERT INTO comparison_input(job_id,observation_id,input_order,plane_selector)
  SELECT j.job_id, o.observation_id, 2, 'image' FROM comparison_job j, observation o WHERE j.parameters='{"u":2}' AND o.archive_id='U_O2';
INSERT INTO source(ra_deg,dec_deg) VALUES (1,1);
INSERT INTO source_measurement(job_id,observation_id,plane_selector,source_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit)
  SELECT ci.job_id, ci.observation_id, 'primary', s.source_id, 'aperture', 1, 1, 12.5, 0.5, 'uJy'
    FROM comparison_input ci JOIN comparison_job j USING (job_id), source s WHERE j.parameters='{"u":2}' AND ci.plane_selector='primary';
INSERT INTO source_measurement(job_id,observation_id,plane_selector,source_id,method,ra_deg,dec_deg,flux,flux_uncertainty,flux_unit)
  SELECT ci.job_id, ci.observation_id, 'image', s.source_id, 'forced_fixed', 1, 1, 0.004, 0.0005, 'mJy'
    FROM comparison_input ci JOIN comparison_job j USING (job_id), source s WHERE j.parameters='{"u":2}' AND ci.plane_selector='image';
CREATE TEMP TABLE m AS SELECT
  (SELECT measurement_id FROM source_measurement WHERE flux_unit='uJy') AS ujy,
  (SELECT measurement_id FROM source_measurement WHERE flux_unit='mJy') AS mjy;

-- 1. the upgrade refuses, names every problem and changes nothing -----
\set err `psql -X -q -v ON_ERROR_STOP=1 -h :'HOST' -p :'PORT' -U :'USER' -d :'DBNAME' -f schema_v21_additions.sql 2>&1`
CREATE TEMP TABLE e1 AS SELECT :'err'::text AS msg;
SELECT pg_temp.check('1a refused: no v2.1 column added', NOT pg_temp.has_col('track_detection','observation_id')
       AND NOT pg_temp.has_col('observation','public_id') AND NOT pg_temp.has_col('source_measurement','value_status'));
SELECT pg_temp.check('1b refusal message says nothing changed', (SELECT msg LIKE '%schema v2.1 upgrade refused, nothing changed%' FROM e1));
SELECT pg_temp.check('1c names the lower-case selector on each table', (SELECT
       msg LIKE '%comparison_input.plane_selector ''image'' (2 rows)%'
   AND msg LIKE '%processing_artifact.plane_selector ''image'' (1 rows)%'
   AND msg LIKE '%detection.plane_selector ''image'' (1 rows)%'
   AND msg LIKE '%source_measurement.plane_selector ''image'' (1 rows)%' FROM e1));
SELECT pg_temp.check('1d names the track with two detections of one observation', (SELECT msg ~ 'track [0-9]+ holds 2 detections of observation [0-9]+' FROM e1));
SELECT pg_temp.check('1e names the flux unit', (SELECT msg LIKE '%source_measurement.flux_unit ''mJy'' (1 rows)%' FROM e1));
SELECT pg_temp.check('1f names the archive identifiers and release', (SELECT
       msg LIKE '%observation.archive_id ''U_O1''%' AND msg LIKE '%observation.archive_id ''U_O2''%'
   AND msg LIKE '%observation.data_release ''DR1'' (2 rows)%' FROM e1));
SELECT pg_temp.check('1g points to the fix instructions', (SELECT msg LIKE '%Upgrading an existing v2 database to v2.1%' FROM e1));
SELECT pg_temp.check('1h the offending rows are intact', (SELECT count(*) FROM track_detection) = 3
   AND (SELECT count(*) FROM comparison_input WHERE plane_selector='image') = 2
   AND (SELECT flux_unit FROM source_measurement WHERE measurement_id=(SELECT mjy FROM m)) = 'mJy');

-- 2. apply the documented fixes, except the archive identifiers --------
-- 2a. selectors: one statement, so the composite foreign keys between
--     the four tables are checked only after all of them have changed
WITH i AS (UPDATE comparison_input SET plane_selector = upper(plane_selector)
            WHERE plane_selector <> 'primary' AND plane_selector <> upper(plane_selector)),
     a AS (UPDATE processing_artifact SET plane_selector = upper(plane_selector)
            WHERE plane_selector <> 'primary' AND plane_selector <> upper(plane_selector)),
     d AS (UPDATE detection SET plane_selector = upper(plane_selector)
            WHERE plane_selector <> 'primary' AND plane_selector <> upper(plane_selector))
UPDATE source_measurement SET plane_selector = upper(plane_selector)
 WHERE plane_selector <> 'primary' AND plane_selector <> upper(plane_selector);
-- 2b. track: keep one detection of U_O1 in the track
DELETE FROM track_detection WHERE detection_id = (
  SELECT max(d.detection_id) FROM detection d JOIN observation o USING (observation_id) WHERE o.archive_id='U_O1');
-- 2c. flux: convert mJy to uJy (value, uncertainty and unit together)
UPDATE source_measurement SET flux = flux * 1000, flux_uncertainty = flux_uncertainty * 1000, flux_unit = 'uJy'
 WHERE flux_unit = 'mJy';
-- 2d. release: lower case
UPDATE observation SET data_release = lower(data_release) WHERE data_release <> lower(data_release);

\set err `psql -X -q -v ON_ERROR_STOP=1 -h :'HOST' -p :'PORT' -U :'USER' -d :'DBNAME' -f schema_v21_additions.sql 2>&1`
CREATE TEMP TABLE e2 AS SELECT :'err'::text AS msg;
SELECT pg_temp.check('2a still refused while archive identifiers are wrong', NOT pg_temp.has_col('observation','public_id'));
SELECT pg_temp.check('2b only the archive identifiers are left', (SELECT msg LIKE '%2 problem(s)%'
   AND msg LIKE '%observation.archive_id%' AND msg NOT LIKE '%plane_selector%'
   AND msg NOT LIKE '%holds%' AND msg NOT LIKE '%flux_unit%' AND msg NOT LIKE '%data_release%' FROM e2));
SELECT pg_temp.check('2c the selector fix kept every link', (SELECT count(*) FROM comparison_input WHERE plane_selector='IMAGE') = 2
   AND (SELECT plane_selector FROM processing_artifact) = 'IMAGE'
   AND (SELECT count(*) FROM detection WHERE plane_selector='IMAGE') = 1
   AND (SELECT plane_selector FROM source_measurement WHERE measurement_id=(SELECT mjy FROM m)) = 'IMAGE');

-- 3. rename to the IRSA product names; the upgrade now succeeds --------
UPDATE observation SET archive_id = CASE archive_id
  WHEN 'U_O1' THEN 'level2_2025W31_2A_0552_1D2_spx_l2b-v27-2026-225'
  WHEN 'U_O2' THEN 'level2_2025W31_2A_0552_2D2_spx_l2b-v27-2026-225' END;
\ir schema_v21_additions.sql
SELECT pg_temp.check('3a upgrade succeeds once the data is fixed', pg_temp.has_col('track_detection','observation_id'));
SELECT pg_temp.check('3b observation_id copied from each detection', NOT EXISTS (
  SELECT 1 FROM track_detection td JOIN detection d USING (detection_id) WHERE td.observation_id <> d.observation_id));
SELECT pg_temp.check('3c existing rows got public_ids', NOT EXISTS (SELECT 1 FROM observation WHERE public_id IS NULL)
       AND (SELECT count(DISTINCT public_id) FROM detection) = (SELECT count(*) FROM detection));
SELECT pg_temp.check('3d the existing uJy measurement kept its flux and uncertainty',
       (SELECT flux = 12.5 AND flux_uncertainty = 0.5 AND flux_unit = 'uJy' FROM source_measurement WHERE measurement_id=(SELECT ujy FROM m)));
SELECT pg_temp.check('3e and is now measured, with a public_id',
       (SELECT value_status = 'measured' AND public_id IS NOT NULL FROM source_measurement WHERE measurement_id=(SELECT ujy FROM m)));
SELECT pg_temp.check('3f the converted measurement holds 4 uJy',
       (SELECT abs(flux - 4) < 1e-9 AND abs(flux_uncertainty - 0.5) < 1e-9 AND value_status = 'measured' FROM source_measurement WHERE measurement_id=(SELECT mjy FROM m)));
SELECT pg_temp.check('3g measurements have distinct public_ids', (SELECT count(DISTINCT public_id) FROM source_measurement) = 2);

SELECT CASE WHEN ok THEN 'PASS' ELSE 'FAIL' END AS r, name FROM results ORDER BY 1 DESC, 2;
SELECT count(*) FILTER (WHERE ok) AS passed, count(*) FILTER (WHERE NOT ok) AS failed FROM results;
DO $$ BEGIN IF EXISTS (SELECT 1 FROM results WHERE NOT ok) THEN
  RAISE EXCEPTION 'TEST SUITE FAILED: % test(s) failed', (SELECT count(*) FROM results WHERE NOT ok); END IF; END $$;
