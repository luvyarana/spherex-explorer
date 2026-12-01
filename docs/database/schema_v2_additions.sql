-- =====================================================================
-- SPHEREx Explorer — schema v2 additions (PostgreSQL 13+, NO extensions)
-- Upgrade migration applied ON TOP of schema.sql (v1, nine entities).
-- Undo with schema_v2_rollback.sql. Tests: test_schema_v2_upgrade.sql,
-- test_schema_v2.sql and test_schema_v2_rollback.sql.
-- Purpose: hold what the Final Classical V1 Tracker and Implementation
-- Plan v1.3 (section 1.2) require that the nine-entity schema cannot
-- store. The nine v1 tables are kept. Changes are new tables, new
-- nullable/defaulted columns, widened CHECK lists, and one key change:
-- COMPARISON_INPUT is keyed by (job, observation, plane_selector) so one
-- job can use two planes of the same FITS product.
-- Behaviour changes: job states follow the tracker
-- (queued/running/retrying/succeeded/rejected/failed); 'pending' rows
-- are migrated to 'queued', and v1 failed jobs with no error text get the
-- reason code LEGACY_V1_FAILED_NO_DETAIL.
-- =====================================================================

BEGIN;

-- ---------------------------------------------------------------------
-- 1. COMPARISON_JOB — job kinds, tracker job states, reason codes,
--    worker claims and duplicate-publication guard.
--    Tasks: 31 (job lifecycle), A1 (stable reason codes), A5 (ingest
--    jobs), A17-A18 (measurement jobs), A24 (lease and attempt tokens),
--    A27 (at most one published result per execution signature).
-- ---------------------------------------------------------------------
ALTER TABLE comparison_job
    DROP CONSTRAINT ck_job_status,
    DROP CONSTRAINT ck_job_error_only_if_failed;

UPDATE comparison_job SET status = 'queued' WHERE status = 'pending';
-- v1 allowed a failed job with no error text; v2 requires a reason, so give
-- those legacy rows a stable reason code before the check is added.

ALTER TABLE comparison_job
    ALTER COLUMN status SET DEFAULT 'queued',
    ADD COLUMN job_type            text        NOT NULL DEFAULT 'comparison',
    ADD COLUMN reason_code         text,
    ADD COLUMN attempt_count       integer     NOT NULL DEFAULT 0,
    ADD COLUMN lease_token         uuid,
    ADD COLUMN lease_expires_at    timestamptz,
    ADD COLUMN execution_signature text,
    ADD CONSTRAINT ck_job_status CHECK (status IN
        ('queued', 'running', 'retrying', 'succeeded', 'rejected', 'failed')),
    ADD CONSTRAINT ck_job_type CHECK (job_type IN
        ('ingest', 'comparison', 'measurement')),
    -- error text and reason codes only on non-success outcomes
    ADD CONSTRAINT ck_job_error_only_if_unsuccessful
        CHECK (error_message IS NULL OR status IN ('retrying', 'rejected', 'failed')),
    ADD CONSTRAINT ck_job_reason_only_if_unsuccessful
        CHECK (reason_code IS NULL OR status IN ('retrying', 'rejected', 'failed')),
    ADD CONSTRAINT ck_job_reason_nonempty CHECK (reason_code IS NULL OR reason_code <> ''),
    ADD CONSTRAINT ck_job_attempts_nonneg CHECK (attempt_count >= 0),
    -- a lease is a token plus an expiry, held only while running
    ADD CONSTRAINT ck_job_lease_pair
        CHECK ((lease_token IS NULL) = (lease_expires_at IS NULL)),
    ADD CONSTRAINT ck_job_lease_only_running
        CHECK (lease_token IS NULL OR status = 'running'),
    ADD CONSTRAINT ck_job_signature_nonempty
        CHECK (execution_signature IS NULL OR execution_signature <> '');

-- v1 allowed a failed job with no error text, but v2 requires a reason for
-- failed and rejected jobs. Give those legacy rows a stable reason code
-- before the check is added, so the upgrade cannot fail on them.
UPDATE comparison_job SET reason_code = 'LEGACY_V1_FAILED_NO_DETAIL'
    WHERE status = 'failed' AND error_message IS NULL AND reason_code IS NULL;

ALTER TABLE comparison_job
    ADD CONSTRAINT ck_job_reason_required
        CHECK (status NOT IN ('rejected', 'failed') OR reason_code IS NOT NULL
               OR error_message IS NOT NULL);

-- At most one SUCCEEDED job per execution signature (hash of ordered
-- input checksums, normalized parameters, access scope and pipeline
-- version, computed by the application). Failed or rejected attempts with
-- the same signature are allowed, so retries stay possible.
CREATE UNIQUE INDEX uq_job_signature_succeeded
    ON comparison_job (execution_signature)
    WHERE status = 'succeeded' AND execution_signature IS NOT NULL;
CREATE INDEX ix_job_status ON comparison_job (status);

-- ---------------------------------------------------------------------
-- 2. OBSERVATION — ingest manifest fields and native time.
--    Tasks: A5 (source IDs, retrieval time, release, checksums),
--    A10 (normalized time plus recoverable native time and scale).
--    observation_time stays the normalized UTC mid-exposure time.
-- ---------------------------------------------------------------------
ALTER TABLE observation
    ADD COLUMN data_release      text,
    ADD COLUMN sha256            text,
    ADD COLUMN retrieved_at      timestamptz,
    ADD COLUMN native_time       text,   -- value exactly as in the FITS header
    ADD COLUMN native_time_scale text,   -- e.g. 'tdb', 'tt', 'utc'
    ADD CONSTRAINT ck_observation_sha256
        CHECK (sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'),
    ADD CONSTRAINT ck_observation_native_time_pair
        CHECK ((native_time IS NULL) = (native_time_scale IS NULL)),
    ADD CONSTRAINT ck_observation_release_nonempty
        CHECK (data_release IS NULL OR data_release <> '');
CREATE INDEX ix_observation_time ON observation (observation_time);

-- ---------------------------------------------------------------------
-- 3. COMPARISON_INPUT — plane selectors.
--    Plan v1.3 section 1.2: "record a product-specific plane selector in
--    input and measurement provenance"; the same observation may appear
--    twice in one job when two of its planes are used.
--    plane_selector = 'primary' for single-plane products (all existing
--    rows). The key becomes (job_id, observation_id, plane_selector), so
--    every composite FK to COMPARISON_INPUT gains plane_selector too.
--    The selector's meaning (extension name, slice index) is product-
--    specific and is verified against real FITS under task 4.
-- ---------------------------------------------------------------------
ALTER TABLE processing_artifact DROP CONSTRAINT fk_artifact_input;
ALTER TABLE detection           DROP CONSTRAINT fk_detection_input;
ALTER TABLE detection           DROP CONSTRAINT uq_detection_position;
ALTER TABLE comparison_input    DROP CONSTRAINT comparison_input_pkey;

ALTER TABLE comparison_input
    ADD COLUMN plane_selector text NOT NULL DEFAULT 'primary',
    ADD CONSTRAINT comparison_input_pkey PRIMARY KEY (job_id, observation_id, plane_selector),
    ADD CONSTRAINT ck_input_plane_nonempty CHECK (plane_selector <> '');

ALTER TABLE processing_artifact
    ADD COLUMN plane_selector text NOT NULL DEFAULT 'primary',
    ADD CONSTRAINT ck_artifact_plane_nonempty CHECK (plane_selector <> ''),
    -- a job-level artifact (no observation) belongs to no input plane
    ADD CONSTRAINT ck_artifact_plane_needs_observation
        CHECK (observation_id IS NOT NULL OR plane_selector = 'primary'),
    -- MATCH SIMPLE: not checked while observation_id IS NULL (job-level artifact)
    ADD CONSTRAINT fk_artifact_input
        FOREIGN KEY (job_id, observation_id, plane_selector)
        REFERENCES comparison_input (job_id, observation_id, plane_selector) ON DELETE CASCADE;
DROP INDEX ix_artifact_input;
CREATE INDEX ix_artifact_input ON processing_artifact (job_id, observation_id, plane_selector);

ALTER TABLE detection
    ADD COLUMN plane_selector text NOT NULL DEFAULT 'primary',
    ADD CONSTRAINT ck_detection_plane_nonempty CHECK (plane_selector <> ''),
    ADD CONSTRAINT fk_detection_input
        FOREIGN KEY (job_id, observation_id, plane_selector)
        REFERENCES comparison_input (job_id, observation_id, plane_selector) ON DELETE CASCADE,
    ADD CONSTRAINT uq_detection_position
        UNIQUE (job_id, observation_id, plane_selector, x_pixel, y_pixel);

-- ---------------------------------------------------------------------
-- 4. PROCESSING_ARTIFACT — more artifact kinds and a checksum.
--    Tasks: 16 (variance), 17 (significance), 9 (masks), A6 (display
--    tiles), A23 (exports and manifests), A24 (verify before publishing).
-- ---------------------------------------------------------------------
ALTER TABLE processing_artifact
    DROP CONSTRAINT ck_artifact_type,
    ADD COLUMN sha256 text,
    ADD CONSTRAINT ck_artifact_type CHECK (artifact_type IN
        ('reprojected_fits', 'difference_fits', 'difference_preview',
         'diagnostic_image', 'other',
         'variance_fits', 'mask_fits', 'significance_fits',
         'display_tile', 'export_csv', 'run_manifest')),
    ADD CONSTRAINT ck_artifact_sha256
        CHECK (sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$');

-- ---------------------------------------------------------------------
-- 5. DETECTION — stored sky position and its uncertainty.
--    Task: A12 (ICRS coordinates and covariance that survive the WCS
--    transform). Like the motion fit on CANDIDATE_TRACK, these are stored
--    results of a transform that needs the FITS WCS; they are nullable
--    until computed and must be recomputed if the WCS policy changes.
--    A DETECTION is an EPOCH detection on one input image; residuals on a
--    difference image are DIFFERENCE_RESIDUAL rows (section 9).
-- ---------------------------------------------------------------------
ALTER TABLE detection
    ADD COLUMN ra_deg           double precision,   -- ICRS
    ADD COLUMN dec_deg          double precision,   -- ICRS
    ADD COLUMN sigma_ra_arcsec  double precision,   -- 1-sigma, includes cos(dec)
    ADD COLUMN sigma_dec_arcsec double precision,   -- 1-sigma
    ADD COLUMN ra_dec_corr      double precision,   -- correlation coefficient
    ADD CONSTRAINT ck_detection_sky_pair
        CHECK ((ra_deg IS NULL) = (dec_deg IS NULL)),
    ADD CONSTRAINT ck_detection_sky_range
        CHECK (ra_deg IS NULL OR (ra_deg >= 0 AND ra_deg < 360 AND dec_deg BETWEEN -90 AND 90)),
    ADD CONSTRAINT ck_detection_sigma_pair
        CHECK ((sigma_ra_arcsec IS NULL) = (sigma_dec_arcsec IS NULL)),
    ADD CONSTRAINT ck_detection_sigma_needs_position
        CHECK (sigma_ra_arcsec IS NULL OR ra_deg IS NOT NULL),
    ADD CONSTRAINT ck_detection_sigma_positive
        CHECK (sigma_ra_arcsec IS NULL OR (sigma_ra_arcsec > 0 AND sigma_dec_arcsec > 0)),
    ADD CONSTRAINT ck_detection_corr_range
        CHECK (ra_dec_corr IS NULL OR (sigma_ra_arcsec IS NOT NULL AND ra_dec_corr BETWEEN -1 AND 1));

-- ---------------------------------------------------------------------
-- 6. CANDIDATE_TRACK — motion uncertainty, fit quality and flags.
--    Tasks: 22 (motion estimates and residuals), A13 (rule-based track
--    quality). "Two-epoch / provisional" is NOT stored: it follows from
--    the number of distinct observations in TRACK_DETECTION.
-- ---------------------------------------------------------------------
ALTER TABLE candidate_track
    ADD COLUMN motion_sigma_ra  double precision,   -- arcsec/hour, 1-sigma
    ADD COLUMN motion_sigma_dec double precision,   -- arcsec/hour, 1-sigma
    ADD COLUMN fit_reduced_chi2 double precision,
    ADD COLUMN quality_flags    integer NOT NULL DEFAULT 0,   -- bitmask, documented in code
    ADD CONSTRAINT ck_track_motion_sigma_pair
        CHECK ((motion_sigma_ra IS NULL) = (motion_sigma_dec IS NULL)),
    ADD CONSTRAINT ck_track_motion_sigma_needs_fit
        CHECK (motion_sigma_ra IS NULL OR estimated_motion_ra IS NOT NULL),
    ADD CONSTRAINT ck_track_motion_sigma_positive
        CHECK (motion_sigma_ra IS NULL OR (motion_sigma_ra > 0 AND motion_sigma_dec > 0)),
    ADD CONSTRAINT ck_track_chi2_nonneg
        CHECK (fit_reduced_chi2 IS NULL OR fit_reduced_chi2 >= 0),
    ADD CONSTRAINT ck_track_flags_nonneg CHECK (quality_flags >= 0);

-- ---------------------------------------------------------------------
-- 7. CANDIDATE_REVIEW (new) — append-only review audit trail.
--    Task: A16 (decisions appended with reviewer and evidence; prior
--    decisions remain intact), A29 (verified reviewer identity).
--    Rows can be inserted, never changed or deleted, and a reviewed track
--    cannot be deleted. candidate_track.candidate_status remains the
--    CURRENT workflow state; keeping it in step with the latest review is
--    an application rule.
-- ---------------------------------------------------------------------
CREATE TABLE candidate_review (
    review_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    track_id     bigint      NOT NULL
                 REFERENCES candidate_track (track_id) ON DELETE RESTRICT,
    reviewer     text        NOT NULL,   -- verified identity from A29
    decision     text        NOT NULL,
    rationale    text        NOT NULL,
    evidence_uri text,
    reviewed_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_review_decision CHECK (decision IN
        ('confirm', 'reject', 'inconclusive')),
    CONSTRAINT ck_review_text_nonempty CHECK (reviewer <> '' AND rationale <> '')
);
CREATE INDEX ix_review_track ON candidate_review (track_id, reviewed_at);

CREATE FUNCTION candidate_review_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'candidate_review is append-only (% not allowed)', TG_OP;
END $$ LANGUAGE plpgsql;

CREATE TRIGGER tr_candidate_review_append_only
    BEFORE UPDATE OR DELETE ON candidate_review
    FOR EACH ROW EXECUTE FUNCTION candidate_review_append_only();

-- ---------------------------------------------------------------------
-- 8. SOURCE (new) — a fixed sky position measured across epochs.
--    Tasks: A21-A22 (light curves and variability of static sources),
--    API /v1/sources. Moving objects use CANDIDATE_TRACK instead.
-- ---------------------------------------------------------------------
CREATE TABLE source (
    source_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ra_deg     double precision NOT NULL,   -- ICRS reference position
    dec_deg    double precision NOT NULL,
    created_at timestamptz      NOT NULL DEFAULT now(),
    CONSTRAINT ck_source_ra  CHECK (ra_deg >= 0 AND ra_deg < 360),
    CONSTRAINT ck_source_dec CHECK (dec_deg BETWEEN -90 AND 90)
);

-- ---------------------------------------------------------------------
-- 9. DIFFERENCE_RESIDUAL (new) and RESIDUAL_DETECTION (new link).
--    Plan v1.3 section 1.2 / tasks 17, 18, A12: a residual is a signed
--    feature measured on a DIFFERENCE (or significance) artifact, kept
--    separate from epoch detections. It may link to the epoch detections
--    that support it; only epoch detections enter TRACK_DETECTION.
--    The sign convention (B minus scaled A) is recorded in the job
--    parameters with the difference artifact.
-- ---------------------------------------------------------------------
-- Two cross-table rules are enforced with COMPOSITE FOREIGN KEYS, not
-- triggers, because PostgreSQL checks foreign keys safely when
-- transactions run concurrently (a trigger only sees committed rows, so
-- a residual insert and an artifact retype running at the same time
-- could both pass):
--   * a residual sits on a difference_fits or significance_fits artifact:
--     the residual carries a copy of the artifact's type, the FK keeps it
--     equal (ON UPDATE CASCADE) and a CHECK limits it to those two types,
--     so retyping an artifact that has residuals to anything else fails;
--   * a residual and the detections that support it belong to one job:
--     the residual carries its artifact's job_id, and RESIDUAL_DETECTION
--     repeats it in both of its foreign keys.
-- The application writes job_id and artifact_type when it inserts a
-- residual; a wrong value is rejected by the foreign key.
ALTER TABLE processing_artifact
    ADD CONSTRAINT uq_artifact_job_type UNIQUE (artifact_id, job_id, artifact_type);
ALTER TABLE detection
    ADD CONSTRAINT uq_detection_job UNIQUE (detection_id, job_id);

CREATE TABLE difference_residual (
    residual_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    artifact_id      bigint           NOT NULL,
    job_id           bigint           NOT NULL,   -- copy of the artifact's job (FK below)
    artifact_type    text             NOT NULL,   -- copy of the artifact's type (FK below)
    x_pixel          double precision NOT NULL,   -- target-grid pixel, 0-based
    y_pixel          double precision NOT NULL,
    ra_deg           double precision,            -- ICRS, once computed
    dec_deg          double precision,
    peak_z           double precision NOT NULL,   -- signed significance at the peak
    signed_flux      double precision,            -- signed residual flux, if measured
    flux_uncertainty double precision,            -- 1-sigma, same unit as signed_flux
    npix             integer          NOT NULL,   -- connected footprint size in pixels
    quality_flags    integer          NOT NULL DEFAULT 0,
    created_at       timestamptz      NOT NULL DEFAULT now(),
    CONSTRAINT fk_residual_artifact
        FOREIGN KEY (artifact_id, job_id, artifact_type)
        REFERENCES processing_artifact (artifact_id, job_id, artifact_type)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT ck_residual_artifact_type
        CHECK (artifact_type IN ('difference_fits', 'significance_fits')),
    CONSTRAINT uq_residual_job UNIQUE (residual_id, job_id),
    CONSTRAINT uq_residual_position UNIQUE (artifact_id, x_pixel, y_pixel),
    CONSTRAINT ck_residual_pixel_origin CHECK (x_pixel >= -0.5 AND y_pixel >= -0.5),
    CONSTRAINT ck_residual_sky_pair CHECK ((ra_deg IS NULL) = (dec_deg IS NULL)),
    CONSTRAINT ck_residual_sky_range
        CHECK (ra_deg IS NULL OR (ra_deg >= 0 AND ra_deg < 360 AND dec_deg BETWEEN -90 AND 90)),
    CONSTRAINT ck_residual_flux_unc
        CHECK (flux_uncertainty IS NULL OR (signed_flux IS NOT NULL AND flux_uncertainty > 0)),
    CONSTRAINT ck_residual_npix CHECK (npix > 0),
    CONSTRAINT ck_residual_flags_nonneg CHECK (quality_flags >= 0)
);
CREATE INDEX ix_residual_artifact ON difference_residual (artifact_id);

CREATE TABLE residual_detection (
    residual_id  bigint NOT NULL,
    detection_id bigint NOT NULL,
    job_id       bigint NOT NULL,   -- the one job both sides belong to
    PRIMARY KEY (residual_id, detection_id),
    CONSTRAINT fk_residual_detection_residual
        FOREIGN KEY (residual_id, job_id)
        REFERENCES difference_residual (residual_id, job_id) ON DELETE CASCADE,
    -- Checked at COMMIT, not per row: deleting a job that owns both the
    -- residual and the detection succeeds (the link is removed by the
    -- residual cascade before the check), while deleting a detection that
    -- still supports a residual is refused when the transaction commits.
    CONSTRAINT fk_residual_detection_detection
        FOREIGN KEY (detection_id, job_id) REFERENCES detection (detection_id, job_id)
        DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX ix_residual_detection_detection ON residual_detection (detection_id);

-- ---------------------------------------------------------------------
-- 10. SOURCE_MEASUREMENT (new) — calibrated photometry on an original
--     science plane, including forced flux, upper limits, and explicit
--     "unavailable" states for uncertainty and wavelength.
--     Tasks: A17 (epoch photometry), A18 (forced flux and limits),
--     A19-A20 (spectra), A21 (light curves), A23 (exports).
--     Time and band are NOT stored: they come from OBSERVATION via the FK.
--     Flux is signed (low-SNR negatives are kept).
--     uncertainty_status = 'unavailable' when the product gives no usable
--     uncertainty: flux_uncertainty is then NULL and the value cannot be
--     an upper limit. wavelength_source records where the effective
--     wavelength came from ('local_response' at the measured position,
--     'nominal_band' from SPECTRAL_BAND, or 'unavailable').
--     detection_id (decided in PR #2 review, option A) is the epoch
--     detection ON THE IMAGE BEING MEASURED: the measurement and the
--     detection share observation_id and plane_selector, enforced by a
--     composite foreign key. The job may differ, so a separate
--     measurement job can cite a detection found by an earlier job on the
--     same image. Forced photometry at a position taken from ANOTHER image
--     leaves detection_id NULL; its position is ra_deg/dec_deg, and its
--     origin is source_id or track_id, never a cross-image detection_id.
-- ---------------------------------------------------------------------
ALTER TABLE detection
    ADD CONSTRAINT uq_detection_image UNIQUE (detection_id, observation_id, plane_selector);

CREATE TABLE source_measurement (
    measurement_id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id                  bigint           NOT NULL,
    observation_id          bigint           NOT NULL,
    plane_selector          text             NOT NULL DEFAULT 'primary',
    source_id               bigint REFERENCES source (source_id) ON DELETE RESTRICT,
    track_id                bigint REFERENCES candidate_track (track_id) ON DELETE RESTRICT,
    detection_id            bigint,   -- FK checked at COMMIT, see below
    method                  text             NOT NULL,
    ra_deg                  double precision NOT NULL,   -- ICRS position measured at
    dec_deg                 double precision NOT NULL,
    aperture_radius_pix     double precision,
    flux                    double precision NOT NULL,   -- signed
    flux_unit               text             NOT NULL,
    uncertainty_status      text             NOT NULL DEFAULT 'measured',
    flux_uncertainty        double precision,            -- 1-sigma; NULL only if unavailable
    is_upper_limit          boolean          NOT NULL DEFAULT false,
    limit_sigma             double precision,            -- e.g. 3 for a 3-sigma limit
    wavelength_source       text             NOT NULL DEFAULT 'unavailable',
    effective_wavelength_um double precision,
    quality_flags           integer          NOT NULL DEFAULT 0,
    created_at              timestamptz      NOT NULL DEFAULT now(),
    -- same image: the detection's observation and plane must be this
    -- measurement's. MATCH SIMPLE, so a NULL detection_id is not checked.
    -- Deferred for the same reason as fk_residual_detection_detection.
    CONSTRAINT fk_measurement_detection
        FOREIGN KEY (detection_id, observation_id, plane_selector)
        REFERENCES detection (detection_id, observation_id, plane_selector)
        DEFERRABLE INITIALLY DEFERRED,
    CONSTRAINT fk_measurement_input
        FOREIGN KEY (job_id, observation_id, plane_selector)
        REFERENCES comparison_input (job_id, observation_id, plane_selector) ON DELETE CASCADE,
    -- exactly one target: a fixed SOURCE or a moving-object TRACK, never
    -- both (a moving object is not a fixed source; see section 8)
    CONSTRAINT ck_measurement_target
        CHECK (num_nonnulls(source_id, track_id) = 1),
    CONSTRAINT ck_measurement_method CHECK (method IN
        ('aperture', 'psf', 'forced_fixed', 'forced_track')),
    CONSTRAINT ck_measurement_forced_track_needs_track
        CHECK (method <> 'forced_track' OR track_id IS NOT NULL),
    -- forced photometry at a fixed position belongs to a fixed source
    CONSTRAINT ck_measurement_forced_fixed_needs_source
        CHECK (method <> 'forced_fixed' OR source_id IS NOT NULL),
    CONSTRAINT ck_measurement_aperture
        CHECK (aperture_radius_pix IS NULL OR aperture_radius_pix > 0),
    CONSTRAINT ck_measurement_ra  CHECK (ra_deg >= 0 AND ra_deg < 360),
    CONSTRAINT ck_measurement_dec CHECK (dec_deg BETWEEN -90 AND 90),
    CONSTRAINT ck_measurement_unit_nonempty CHECK (flux_unit <> ''),
    CONSTRAINT ck_measurement_plane_nonempty CHECK (plane_selector <> ''),
    CONSTRAINT ck_measurement_unc_status CHECK (uncertainty_status IN ('measured', 'unavailable')),
    CONSTRAINT ck_measurement_unc_consistent
        CHECK ((uncertainty_status = 'measured') = (flux_uncertainty IS NOT NULL)),
    CONSTRAINT ck_measurement_unc_positive
        CHECK (flux_uncertainty IS NULL OR flux_uncertainty > 0),
    CONSTRAINT ck_measurement_limit
        CHECK (is_upper_limit = (limit_sigma IS NOT NULL)),
    CONSTRAINT ck_measurement_limit_needs_unc
        CHECK (NOT is_upper_limit OR uncertainty_status = 'measured'),
    CONSTRAINT ck_measurement_limit_positive
        CHECK (limit_sigma IS NULL OR limit_sigma > 0),
    CONSTRAINT ck_measurement_wl_source CHECK (wavelength_source IN
        ('local_response', 'nominal_band', 'unavailable')),
    CONSTRAINT ck_measurement_wl_consistent
        CHECK ((wavelength_source = 'unavailable') = (effective_wavelength_um IS NULL)),
    CONSTRAINT ck_measurement_wavelength
        CHECK (effective_wavelength_um IS NULL OR effective_wavelength_um > 0),
    CONSTRAINT ck_measurement_flags_nonneg CHECK (quality_flags >= 0)
);
CREATE INDEX ix_measurement_input     ON source_measurement (job_id, observation_id, plane_selector);
CREATE INDEX ix_measurement_obs       ON source_measurement (observation_id);
CREATE INDEX ix_measurement_source    ON source_measurement (source_id);
CREATE INDEX ix_measurement_track     ON source_measurement (track_id);
CREATE INDEX ix_measurement_detection ON source_measurement (detection_id);

COMMIT;

-- ---------------------------------------------------------------------
-- Application-rule audit queries added in v2 (each should return zero
-- rows). The v1 "fewer than 2 inputs" audit now applies only to
-- job_type = 'comparison'; ingest and measurement jobs may have 0 or 1.
-- ---------------------------------------------------------------------
-- Comparison jobs with fewer than 2 inputs:
--   SELECT j.job_id FROM comparison_job j
--   LEFT JOIN comparison_input ci USING (job_id)
--   WHERE j.job_type = 'comparison' GROUP BY j.job_id HAVING count(ci.*) < 2;
-- Expired leases still marked running (worker died; A24 must reclaim):
--   SELECT job_id FROM comparison_job
--   WHERE status = 'running' AND lease_expires_at < now();
