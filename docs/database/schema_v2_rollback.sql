-- =====================================================================
-- SPHEREx Explorer — roll back schema v2 to schema v1 (schema.sql).
-- Reverses schema_v2_additions.sql in one transaction.
-- SAFETY: the rollback REFUSES to run, and changes nothing, if any data
-- exists that v1 cannot hold. It never silently deletes data. It refuses
-- when there are:
--   * rows in candidate_review, source, source_measurement,
--     difference_residual or residual_detection;
--   * populated v2 job fields: a job type other than 'comparison', an
--     attempt count, an execution signature, a lease (work in flight),
--     or a job in the 'retrying' state;
--   * populated v2 columns elsewhere: observation release, checksum,
--     retrieval time or native time; detection sky position or its
--     uncertainty; track motion uncertainty, fit quality or flags;
--     artifact checksum;
--   * a plane selector other than 'primary' on any input, detection or
--     artifact;
--   * an artifact type that v1 does not allow.
-- Data it CAN keep is converted, not lost: 'queued' -> 'pending';
-- 'rejected' -> 'failed'; a reason code is kept in error_message (as
-- "REASON: text" when the job also has error text).
-- To roll back anyway, export and clear the reported data first.
-- It locks the affected tables first, so it waits for writes in
-- progress and checks them too (see test_schema_v2_rollback_concurrency.sh).
-- =====================================================================

BEGIN;

-- Lock every table the checks read and the rollback changes BEFORE the
-- checks run. ACCESS EXCLUSIVE waits for transactions that are still
-- writing to these tables and blocks new ones until the rollback ends, so
-- a row committed by another session just before the checks is seen by
-- them, and no row can arrive between the checks and the DROPs. (Without
-- this, an INSERT into source that was still uncommitted when the checks
-- ran committed afterwards and was dropped with the table.)
LOCK TABLE comparison_job, comparison_input, observation, detection,
           candidate_track, processing_artifact, candidate_review, source,
           source_measurement, difference_residual, residual_detection
    IN ACCESS EXCLUSIVE MODE;

DO $$
DECLARE
    problems text := '';
BEGIN
    -- v2-only tables
    IF EXISTS (SELECT 1 FROM candidate_review)    THEN problems := problems || ' candidate_review has rows;'; END IF;
    IF EXISTS (SELECT 1 FROM source)              THEN problems := problems || ' source has rows;'; END IF;
    IF EXISTS (SELECT 1 FROM source_measurement)  THEN problems := problems || ' source_measurement has rows;'; END IF;
    IF EXISTS (SELECT 1 FROM difference_residual) THEN problems := problems || ' difference_residual has rows;'; END IF;
    IF EXISTS (SELECT 1 FROM residual_detection)  THEN problems := problems || ' residual_detection has rows;'; END IF;
    -- v2 job fields
    IF EXISTS (SELECT 1 FROM comparison_job WHERE job_type <> 'comparison')
        THEN problems := problems || ' jobs with a v2 job type;'; END IF;
    IF EXISTS (SELECT 1 FROM comparison_job WHERE attempt_count <> 0)
        THEN problems := problems || ' jobs with an attempt count;'; END IF;
    IF EXISTS (SELECT 1 FROM comparison_job WHERE execution_signature IS NOT NULL)
        THEN problems := problems || ' jobs with an execution signature;'; END IF;
    IF EXISTS (SELECT 1 FROM comparison_job WHERE lease_token IS NOT NULL)
        THEN problems := problems || ' jobs holding a lease (work in flight);'; END IF;
    IF EXISTS (SELECT 1 FROM comparison_job WHERE status = 'retrying')
        THEN problems := problems || ' jobs in retrying state;'; END IF;
    -- v2 columns on v1 tables
    IF EXISTS (SELECT 1 FROM observation WHERE data_release IS NOT NULL OR sha256 IS NOT NULL
               OR retrieved_at IS NOT NULL OR native_time IS NOT NULL)
        THEN problems := problems || ' observations with release, checksum, retrieval or native time;'; END IF;
    IF EXISTS (SELECT 1 FROM detection WHERE ra_deg IS NOT NULL OR sigma_ra_arcsec IS NOT NULL
               OR ra_dec_corr IS NOT NULL)
        THEN problems := problems || ' detections with a sky position or its uncertainty;'; END IF;
    IF EXISTS (SELECT 1 FROM candidate_track WHERE motion_sigma_ra IS NOT NULL
               OR fit_reduced_chi2 IS NOT NULL OR quality_flags <> 0)
        THEN problems := problems || ' tracks with motion uncertainty, fit quality or flags;'; END IF;
    IF EXISTS (SELECT 1 FROM processing_artifact WHERE sha256 IS NOT NULL)
        THEN problems := problems || ' artifacts with a checksum;'; END IF;
    -- plane selectors and artifact types
    IF EXISTS (SELECT 1 FROM comparison_input WHERE plane_selector <> 'primary')
        THEN problems := problems || ' non-primary plane selectors in comparison_input;'; END IF;
    IF EXISTS (SELECT 1 FROM detection WHERE plane_selector <> 'primary')
        THEN problems := problems || ' non-primary plane selectors in detection;'; END IF;
    IF EXISTS (SELECT 1 FROM processing_artifact WHERE plane_selector <> 'primary')
        THEN problems := problems || ' non-primary plane selectors in processing_artifact;'; END IF;
    IF EXISTS (SELECT 1 FROM processing_artifact WHERE artifact_type NOT IN
               ('reprojected_fits', 'difference_fits', 'difference_preview', 'diagnostic_image', 'other'))
        THEN problems := problems || ' artifact types unknown to v1;'; END IF;
    IF problems <> '' THEN
        RAISE EXCEPTION 'schema v2 rollback refused:%', problems;
    END IF;
END $$;

-- new tables and their functions
DROP TABLE source_measurement;
DROP TABLE residual_detection;
DROP TABLE difference_residual;
DROP TABLE source;
DROP TABLE candidate_review;
DROP FUNCTION candidate_review_append_only();
-- unique keys that only the residual foreign keys used
ALTER TABLE processing_artifact DROP CONSTRAINT uq_artifact_job_type;
ALTER TABLE detection           DROP CONSTRAINT uq_detection_job;
ALTER TABLE detection           DROP CONSTRAINT uq_detection_image;

-- candidate_track
ALTER TABLE candidate_track
    DROP COLUMN motion_sigma_ra,
    DROP COLUMN motion_sigma_dec,
    DROP COLUMN fit_reduced_chi2,
    DROP COLUMN quality_flags;

-- detection: sky columns, then the plane-aware key
ALTER TABLE detection
    DROP COLUMN ra_deg,
    DROP COLUMN dec_deg,
    DROP COLUMN sigma_ra_arcsec,
    DROP COLUMN sigma_dec_arcsec,
    DROP COLUMN ra_dec_corr;

-- processing_artifact: checksum and artifact types
ALTER TABLE processing_artifact
    DROP CONSTRAINT ck_artifact_type,
    DROP COLUMN sha256,
    ADD CONSTRAINT ck_artifact_type CHECK (artifact_type IN
        ('reprojected_fits', 'difference_fits', 'difference_preview',
         'diagnostic_image', 'other'));

-- comparison_input key back to (job_id, observation_id)
ALTER TABLE processing_artifact DROP CONSTRAINT fk_artifact_input;
ALTER TABLE detection           DROP CONSTRAINT fk_detection_input;
ALTER TABLE detection           DROP CONSTRAINT uq_detection_position;
ALTER TABLE comparison_input    DROP CONSTRAINT comparison_input_pkey;
DROP INDEX ix_artifact_input;
ALTER TABLE processing_artifact DROP COLUMN plane_selector;
ALTER TABLE detection           DROP COLUMN plane_selector;
ALTER TABLE comparison_input    DROP COLUMN plane_selector;
ALTER TABLE comparison_input
    ADD CONSTRAINT comparison_input_pkey PRIMARY KEY (job_id, observation_id);
ALTER TABLE processing_artifact
    ADD CONSTRAINT fk_artifact_input
        FOREIGN KEY (job_id, observation_id)
        REFERENCES comparison_input (job_id, observation_id) ON DELETE CASCADE;
CREATE INDEX ix_artifact_input ON processing_artifact (job_id, observation_id);
ALTER TABLE detection
    ADD CONSTRAINT fk_detection_input
        FOREIGN KEY (job_id, observation_id)
        REFERENCES comparison_input (job_id, observation_id) ON DELETE CASCADE,
    ADD CONSTRAINT uq_detection_position
        UNIQUE (job_id, observation_id, x_pixel, y_pixel);

-- observation
DROP INDEX ix_observation_time;
ALTER TABLE observation
    DROP COLUMN data_release,
    DROP COLUMN sha256,
    DROP COLUMN retrieved_at,
    DROP COLUMN native_time,
    DROP COLUMN native_time_scale;

-- comparison_job: convert states, then restore v1 columns and checks
DROP INDEX uq_job_signature_succeeded;
DROP INDEX ix_job_status;
ALTER TABLE comparison_job
    DROP CONSTRAINT ck_job_status,
    DROP CONSTRAINT ck_job_error_only_if_unsuccessful,
    DROP CONSTRAINT ck_job_reason_only_if_unsuccessful,
    DROP CONSTRAINT ck_job_reason_required,
    DROP CONSTRAINT ck_job_lease_only_running;
UPDATE comparison_job SET status = 'pending' WHERE status = 'queued';
UPDATE comparison_job SET status = 'failed' WHERE status = 'rejected';
-- keep the reason code in error_message, combined with any error text
UPDATE comparison_job
    SET error_message = CASE WHEN error_message IS NULL THEN reason_code
                             ELSE reason_code || ': ' || error_message END
    WHERE status = 'failed' AND reason_code IS NOT NULL;
ALTER TABLE comparison_job
    ALTER COLUMN status SET DEFAULT 'pending',
    DROP COLUMN job_type,
    DROP COLUMN reason_code,
    DROP COLUMN attempt_count,
    DROP COLUMN lease_token,
    DROP COLUMN lease_expires_at,
    DROP COLUMN execution_signature,
    ADD CONSTRAINT ck_job_status
        CHECK (status IN ('pending', 'running', 'succeeded', 'failed')),
    ADD CONSTRAINT ck_job_error_only_if_failed
        CHECK (error_message IS NULL OR status = 'failed');

COMMIT;
