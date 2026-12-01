-- =====================================================================
-- SPHEREx Explorer — roll back schema v2.1 to schema v2.
-- Reverses schema_v21_additions.sql in one transaction.
-- SAFETY: locks the affected tables, then REFUSES, changing nothing, if a
-- measurement is 'masked' or 'no_coverage' (v2 cannot store a
-- measurement without a flux). To roll back anyway, export and delete
-- those rows first.
-- public_id values are dropped: nothing outside the database may rely on
-- them while v2.1 is unreleased, and a later upgrade issues new ones.
-- track_detection.observation_id is a copy of detection.observation_id,
-- so dropping it loses nothing. The unit and archive_id rules are only
-- checks and column comments, so dropping them loses no data either.
-- =====================================================================

BEGIN;

LOCK TABLE source_measurement, track_detection, detection, observation,
           comparison_job, processing_artifact, candidate_track,
           candidate_review, source, comparison_input
    IN ACCESS EXCLUSIVE MODE;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM source_measurement WHERE value_status <> 'measured') THEN
        RAISE EXCEPTION 'schema v2.1 rollback refused: % masked or no-coverage measurement(s); v2 cannot store a measurement without a flux',
            (SELECT count(*) FROM source_measurement WHERE value_status <> 'measured');
    END IF;
END $$;

-- 6. archive identifier formats
ALTER TABLE observation
    DROP CONSTRAINT ck_observation_data_release_format,
    DROP CONSTRAINT ck_observation_archive_id_format;

-- 5. microjansky flux unit
COMMENT ON COLUMN detection.flux_uncertainty IS NULL;
COMMENT ON COLUMN detection.flux IS NULL;
ALTER TABLE source_measurement DROP CONSTRAINT ck_measurement_flux_unit_ujy;

-- 4. track_detection back to a single-column detection FK
ALTER TABLE track_detection
    DROP CONSTRAINT uq_track_one_per_observation,
    DROP CONSTRAINT fk_track_detection_detection,
    DROP COLUMN observation_id,
    ADD CONSTRAINT track_detection_detection_id_fkey
        FOREIGN KEY (detection_id) REFERENCES detection (detection_id) ON DELETE RESTRICT;
ALTER TABLE detection DROP CONSTRAINT uq_detection_observation;

-- 3. plane_selector format checks
ALTER TABLE comparison_input    DROP CONSTRAINT ck_input_plane_format;
ALTER TABLE processing_artifact DROP CONSTRAINT ck_artifact_plane_format;
ALTER TABLE detection           DROP CONSTRAINT ck_detection_plane_format;
ALTER TABLE source_measurement  DROP CONSTRAINT ck_measurement_plane_format;

-- 2. public_id (the unique constraints go with the columns)
ALTER TABLE observation         DROP COLUMN public_id;
ALTER TABLE comparison_job      DROP COLUMN public_id;
ALTER TABLE processing_artifact DROP COLUMN public_id;
ALTER TABLE detection           DROP COLUMN public_id;
ALTER TABLE candidate_track     DROP COLUMN public_id;
ALTER TABLE candidate_review    DROP COLUMN public_id;
ALTER TABLE source              DROP COLUMN public_id;
ALTER TABLE source_measurement  DROP COLUMN public_id;

-- 1. value_status (every remaining row is 'measured' and has a flux)
ALTER TABLE source_measurement
    DROP CONSTRAINT ck_measurement_unmeasured_is_empty,
    DROP CONSTRAINT ck_measurement_flux_iff_measured,
    DROP CONSTRAINT ck_measurement_value_status,
    DROP COLUMN value_status,
    ALTER COLUMN flux SET NOT NULL;

COMMIT;
