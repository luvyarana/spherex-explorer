-- =====================================================================
-- SPHEREx Explorer — schema v2.1 (PostgreSQL 13+, NO extensions)
-- Upgrade applied ON TOP of schema.sql + schema_v2_additions.sql.
-- Undo with schema_v21_rollback.sql. Tests: test_schema_v21.sql,
-- test_schema_v21_upgrade.sql and test_schema_v21_rollback.sql.
-- Implements decisions 1-5 and the track rule from
-- docs/database/assumptions.md ("Decisions on the open questions"):
--   1. SOURCE_MEASUREMENT.value_status: 'measured', 'masked' (quality
--      flags rejected the pixels) or 'no_coverage' (off the image), with
--      flux NULL when not measured. Together with NULL ("not computed
--      yet") and uncertainty_status = 'unavailable', this tells unknown,
--      masked and unavailable values apart (tracker task 7).
--   2. public_id uuid on every table the API exposes; the API reads and
--      returns only public_id, integer keys stay internal (tasks 29, 30,
--      A29). gen_random_uuid() is built into PostgreSQL 13+.
--   3. plane_selector is 'primary' or a FITS extension name with an
--      optional zero-based slice index: IMAGE, IMAGE[2].
--   4. A track holds at most one detection per observation.
--   5. Source flux density is stored in microjanskys: flux_unit = 'uJy'
--      (decision 2, agreed with Sainy on 1 December 2026).
--   6. observation.archive_id is the IRSA Level 2 product file name
--      without .fits, and data_release is the release in the archive
--      path, e.g. dr1 (decision 1; same patterns as archive.py, A5).
--
-- SAFETY: before changing anything, the upgrade checks every existing
-- row against the new rules and REFUSES, changing nothing, if any row
-- breaks one. The error lists each problem (table, value, row count);
-- assumptions.md ("Upgrading an existing v2 database to v2.1") says how
-- to fix each kind before retrying.
-- =====================================================================

BEGIN;

-- ---------------------------------------------------------------------
-- 0. Preflight. Lock out writers so no new row can slip in between the
--    check and the new constraints, then collect every row that breaks
--    a v2.1 rule and refuse with the full list.
-- ---------------------------------------------------------------------
LOCK TABLE observation, comparison_input, processing_artifact, detection,
           track_detection, source_measurement
    IN SHARE ROW EXCLUSIVE MODE;

DO $$
DECLARE
    plane_rule constant text := '^(primary|[A-Z][A-Z0-9_-]*(\[[0-9]+\])?)$';
    problems text[] := '{}';
    p text;
BEGIN
    -- rule 3: plane selectors (v2 allowed any non-empty text)
    FOR p IN
        SELECT format('%s.plane_selector %L (%s rows)', t, v, n) FROM (
            SELECT 'comparison_input' t, plane_selector v, count(*) n FROM comparison_input
             WHERE plane_selector !~ plane_rule GROUP BY 2
            UNION ALL
            SELECT 'processing_artifact', plane_selector, count(*) FROM processing_artifact
             WHERE plane_selector !~ plane_rule GROUP BY 2
            UNION ALL
            SELECT 'detection', plane_selector, count(*) FROM detection
             WHERE plane_selector !~ plane_rule GROUP BY 2
            UNION ALL
            SELECT 'source_measurement', plane_selector, count(*) FROM source_measurement
             WHERE plane_selector !~ plane_rule GROUP BY 2) bad
        ORDER BY t, v
    LOOP
        problems := problems || p;
    END LOOP;

    -- rule 4: a track holds at most one detection per observation
    FOR p IN
        SELECT format('track %s holds %s detections of observation %s', track_id, n, observation_id)
          FROM (SELECT td.track_id, d.observation_id, count(*) n
                  FROM track_detection td JOIN detection d USING (detection_id)
                 GROUP BY td.track_id, d.observation_id
                HAVING count(*) > 1) duplicates
         ORDER BY track_id, observation_id
    LOOP
        problems := problems || p;
    END LOOP;

    -- rule 5: flux unit
    FOR p IN
        SELECT format('source_measurement.flux_unit %L (%s rows)', flux_unit, count(*))
          FROM source_measurement WHERE flux_unit <> 'uJy'
         GROUP BY flux_unit ORDER BY flux_unit
    LOOP
        problems := problems || p;
    END LOOP;

    -- rule 6: archive identifiers (first 10 shown, then the total)
    FOR p IN
        SELECT format('observation.archive_id %L', archive_id) FROM observation
         WHERE archive_id !~ '^level2_[A-Za-z0-9_-]+$' ORDER BY archive_id LIMIT 10
    LOOP
        problems := problems || p;
    END LOOP;
    IF (SELECT count(*) FROM observation WHERE archive_id !~ '^level2_[A-Za-z0-9_-]+$') > 10 THEN
        problems := problems || format('... %s observation.archive_id values in all',
            (SELECT count(*) FROM observation WHERE archive_id !~ '^level2_[A-Za-z0-9_-]+$'));
    END IF;
    FOR p IN
        SELECT format('observation.data_release %L (%s rows)', data_release, count(*))
          FROM observation WHERE data_release !~ '^[a-z0-9_-]+$'
         GROUP BY data_release ORDER BY data_release
    LOOP
        problems := problems || p;
    END LOOP;

    IF cardinality(problems) > 0 THEN
        RAISE EXCEPTION 'schema v2.1 upgrade refused, nothing changed. % problem(s): %',
            cardinality(problems), array_to_string(problems, '; ')
            USING HINT = 'Fix these rows as described in docs/database/assumptions.md, "Upgrading an existing v2 database to v2.1", then rerun the upgrade.';
    END IF;
END $$;

-- ---------------------------------------------------------------------
-- 1. SOURCE_MEASUREMENT.value_status — "masked" becomes its own state.
--    A masked or no-coverage row records that a measurement was
--    attempted at that epoch and position, so a light curve shows the
--    gap explicitly (tracker A21: gaps remain unfilled). It carries no
--    flux, no uncertainty and no upper limit.
-- ---------------------------------------------------------------------
ALTER TABLE source_measurement
    ADD COLUMN value_status text NOT NULL DEFAULT 'measured',
    ALTER COLUMN flux DROP NOT NULL,
    ADD CONSTRAINT ck_measurement_value_status CHECK (value_status IN
        ('measured', 'masked', 'no_coverage')),
    -- a flux exists exactly when something was measured
    ADD CONSTRAINT ck_measurement_flux_iff_measured
        CHECK ((value_status = 'measured') = (flux IS NOT NULL)),
    -- an unmeasured value has no uncertainty and is not an upper limit
    ADD CONSTRAINT ck_measurement_unmeasured_is_empty
        CHECK (value_status = 'measured'
               OR (flux_uncertainty IS NULL AND uncertainty_status = 'unavailable'
                   AND NOT is_upper_limit));

-- ---------------------------------------------------------------------
-- 2. public_id — opaque, unguessable identifiers for the API.
-- ---------------------------------------------------------------------
ALTER TABLE observation
    ADD COLUMN public_id uuid NOT NULL DEFAULT gen_random_uuid(),
    ADD CONSTRAINT uq_observation_public_id UNIQUE (public_id);
ALTER TABLE comparison_job
    ADD COLUMN public_id uuid NOT NULL DEFAULT gen_random_uuid(),
    ADD CONSTRAINT uq_job_public_id UNIQUE (public_id);
ALTER TABLE processing_artifact
    ADD COLUMN public_id uuid NOT NULL DEFAULT gen_random_uuid(),
    ADD CONSTRAINT uq_artifact_public_id UNIQUE (public_id);
ALTER TABLE detection
    ADD COLUMN public_id uuid NOT NULL DEFAULT gen_random_uuid(),
    ADD CONSTRAINT uq_detection_public_id UNIQUE (public_id);
ALTER TABLE candidate_track
    ADD COLUMN public_id uuid NOT NULL DEFAULT gen_random_uuid(),
    ADD CONSTRAINT uq_track_public_id UNIQUE (public_id);
ALTER TABLE candidate_review
    ADD COLUMN public_id uuid NOT NULL DEFAULT gen_random_uuid(),
    ADD CONSTRAINT uq_review_public_id UNIQUE (public_id);
ALTER TABLE source
    ADD COLUMN public_id uuid NOT NULL DEFAULT gen_random_uuid(),
    ADD CONSTRAINT uq_source_public_id UNIQUE (public_id);
ALTER TABLE source_measurement
    ADD COLUMN public_id uuid NOT NULL DEFAULT gen_random_uuid(),
    ADD CONSTRAINT uq_measurement_public_id UNIQUE (public_id);

-- ---------------------------------------------------------------------
-- 3. plane_selector format, on every table that has one. v2 accepted any
--    non-empty text; the preflight (section 0) refused if a row breaks it.
-- ---------------------------------------------------------------------
ALTER TABLE comparison_input ADD CONSTRAINT ck_input_plane_format
    CHECK (plane_selector ~ '^(primary|[A-Z][A-Z0-9_-]*(\[[0-9]+\])?)$');
ALTER TABLE processing_artifact ADD CONSTRAINT ck_artifact_plane_format
    CHECK (plane_selector ~ '^(primary|[A-Z][A-Z0-9_-]*(\[[0-9]+\])?)$');
ALTER TABLE detection ADD CONSTRAINT ck_detection_plane_format
    CHECK (plane_selector ~ '^(primary|[A-Z][A-Z0-9_-]*(\[[0-9]+\])?)$');
ALTER TABLE source_measurement ADD CONSTRAINT ck_measurement_plane_format
    CHECK (plane_selector ~ '^(primary|[A-Z][A-Z0-9_-]*(\[[0-9]+\])?)$');

-- ---------------------------------------------------------------------
-- 4. TRACK_DETECTION — at most one detection per observation per track.
--    The link carries a copy of the detection's observation_id. A
--    composite foreign key keeps the copy equal to the detection's own
--    value, and a unique key forbids a second detection from the same
--    observation in one track (same technique as the PR #2 residual and
--    measurement links; see SPHEREx_ER_Design.md section 15.3).
--    The preflight (section 0) has already refused the upgrade if a
--    track holds two detections of one observation.
-- ---------------------------------------------------------------------
ALTER TABLE detection
    ADD CONSTRAINT uq_detection_observation UNIQUE (detection_id, observation_id);

ALTER TABLE track_detection ADD COLUMN observation_id bigint;
UPDATE track_detection td
   SET observation_id = d.observation_id
  FROM detection d
 WHERE d.detection_id = td.detection_id;
ALTER TABLE track_detection
    ALTER COLUMN observation_id SET NOT NULL,
    DROP CONSTRAINT track_detection_detection_id_fkey,
    ADD CONSTRAINT fk_track_detection_detection
        FOREIGN KEY (detection_id, observation_id)
        REFERENCES detection (detection_id, observation_id) ON DELETE RESTRICT,
    ADD CONSTRAINT uq_track_one_per_observation UNIQUE (track_id, observation_id);

-- ---------------------------------------------------------------------
-- 5. Flux density in microjanskys (decision 2). The image itself stays
--    in its native MJy/sr; a flux is the background-subtracted aperture
--    sum times the local pixel solid angle from the WCS. detection has
--    no unit column, so its rule is recorded in the catalog as a column
--    comment and enforced by the detection code (tasks 19, A12).
-- ---------------------------------------------------------------------
ALTER TABLE source_measurement
    ADD CONSTRAINT ck_measurement_flux_unit_ujy CHECK (flux_unit = 'uJy');
COMMENT ON COLUMN detection.flux IS
    'Flux density in microjansky (uJy): background-subtracted aperture sum (MJy/sr) times the local pixel solid angle from the WCS';
COMMENT ON COLUMN detection.flux_uncertainty IS
    '1-sigma uncertainty of flux, in microjansky (uJy)';

-- ---------------------------------------------------------------------
-- 6. Archive identifiers (decision 1). archive_id is the IRSA Level 2
--    product file name without .fits, for example
--    level2_2025W31_2A_0552_1D2_spx_l2b-v27-2026-225; data_release is
--    the release directory in the archive path, for example dr1. These
--    are the patterns workers/reduction/spherex_reduction/archive.py
--    derives them with, so ingest and database agree.
-- ---------------------------------------------------------------------
ALTER TABLE observation
    ADD CONSTRAINT ck_observation_archive_id_format
        CHECK (archive_id ~ '^level2_[A-Za-z0-9_-]+$'),
    ADD CONSTRAINT ck_observation_data_release_format
        CHECK (data_release IS NULL OR data_release ~ '^[a-z0-9_-]+$');

COMMIT;

-- ---------------------------------------------------------------------
-- The v1 audit query "Tracks holding two detections from the same
-- observation" (end of schema.sql) is now enforced by
-- uq_track_one_per_observation and always returns zero rows.
-- ---------------------------------------------------------------------
