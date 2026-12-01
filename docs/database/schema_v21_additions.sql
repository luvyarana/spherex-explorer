-- =====================================================================
-- SPHEREx Explorer — schema v2.1, part one (PostgreSQL 13+, NO extensions)
-- Upgrade applied ON TOP of schema.sql + schema_v2_additions.sql.
-- Undo with schema_v21_rollback.sql. Tests: test_schema_v21.sql,
-- test_schema_v21_upgrade.sql and test_schema_v21_rollback.sql.
-- Implements decisions 3, 4 and 5 and the track rule from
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
-- Part two (archive_id format, microjansky flux unit) follows once Sainy
-- confirms decisions 1 and 2.
-- =====================================================================

BEGIN;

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
-- 3. plane_selector format, on every table that has one.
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
--    Existing links are checked first: the upgrade refuses, changing
--    nothing, if a track already holds two detections of one observation.
-- ---------------------------------------------------------------------
LOCK TABLE track_detection, detection IN SHARE ROW EXCLUSIVE MODE;

DO $$
DECLARE
    bad text;
BEGIN
    SELECT string_agg(format('track %s, observation %s', track_id, observation_id), '; ')
      INTO bad
      FROM (SELECT td.track_id, d.observation_id
              FROM track_detection td JOIN detection d USING (detection_id)
             GROUP BY td.track_id, d.observation_id
            HAVING count(*) > 1) duplicates;
    IF bad IS NOT NULL THEN
        RAISE EXCEPTION 'schema v2.1 upgrade refused: tracks with two detections of one observation: %', bad;
    END IF;
END $$;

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

COMMIT;

-- ---------------------------------------------------------------------
-- The v1 audit query "Tracks holding two detections from the same
-- observation" (end of schema.sql) is now enforced by
-- uq_track_one_per_observation and always returns zero rows.
-- ---------------------------------------------------------------------
