-- =====================================================================
-- SPHEREx Explorer — roll back schema v2 to schema v1 (schema.sql).
-- Reverses schema_v2_additions.sql in one transaction.
-- SAFETY: the rollback REFUSES to run (and changes nothing) if any data
-- exists that v1 cannot hold, instead of silently deleting it:
--   * rows in candidate_review, source, source_measurement,
--     difference_residual or residual_detection;
--   * a plane_selector other than 'primary';
--   * an artifact type that v1 does not allow;
--   * a job that is 'retrying' (in-flight work).
-- Data it CAN keep is converted: 'queued' -> 'pending'; 'rejected' ->
-- 'failed' with its reason code copied into error_message; the reason
-- code of a 'failed' job is copied into error_message when that is empty.
-- Values in the dropped v2 columns (checksums, leases, sky positions,
-- motion uncertainties, ...) are discarded; export them first if needed.
-- =====================================================================

BEGIN;

DO $$
DECLARE
    problems text := '';
BEGIN
    IF EXISTS (SELECT 1 FROM candidate_review)   THEN problems := problems || ' candidate_review has rows;'; END IF;
    IF EXISTS (SELECT 1 FROM source)             THEN problems := problems || ' source has rows;'; END IF;
    IF EXISTS (SELECT 1 FROM source_measurement) THEN problems := problems || ' source_measurement has rows;'; END IF;
    IF EXISTS (SELECT 1 FROM difference_residual) THEN problems := problems || ' difference_residual has rows;'; END IF;
    IF EXISTS (SELECT 1 FROM residual_detection) THEN problems := problems || ' residual_detection has rows;'; END IF;
    IF EXISTS (SELECT 1 FROM comparison_input WHERE plane_selector <> 'primary')
        THEN problems := problems || ' non-primary plane selectors in comparison_input;'; END IF;
    IF EXISTS (SELECT 1 FROM processing_artifact WHERE artifact_type NOT IN
               ('reprojected_fits', 'difference_fits', 'difference_preview', 'diagnostic_image', 'other'))
        THEN problems := problems || ' artifact types unknown to v1;'; END IF;
    IF EXISTS (SELECT 1 FROM comparison_job WHERE status = 'retrying')
        THEN problems := problems || ' jobs in retrying state;'; END IF;
    IF problems <> '' THEN
        RAISE EXCEPTION 'schema v2 rollback refused:%', problems;
    END IF;
END $$;

-- new tables and their functions
DROP TABLE source_measurement;
DROP TABLE residual_detection;
DROP TABLE difference_residual;
DROP FUNCTION difference_residual_artifact_type();
DROP TABLE source;
DROP TABLE candidate_review;
DROP FUNCTION candidate_review_append_only();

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
UPDATE comparison_job SET error_message = reason_code
    WHERE status = 'failed' AND error_message IS NULL AND reason_code IS NOT NULL;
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
