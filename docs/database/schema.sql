-- =====================================================================
-- SPHEREx Explorer — relational schema (PostgreSQL 12+, NO extensions)
-- Strict 3NF under the functional dependencies declared in
-- SPHEREx_ER_Design.md. Must stay in exact agreement with SPHEREx_ER.mmd.
-- =====================================================================
-- Naming: table names are the lower-case form of the ER entity names.
-- Deletion policy (scientific traceability):
--   * deleting a job removes its inputs, artifacts and detections;
--   * a detection that belongs to a track CANNOT be deleted (RESTRICT);
--   * an observation that was used as a job input CANNOT be deleted.
-- =====================================================================

BEGIN;

-- ---------------------------------------------------------------------
-- A. SPECTRAL_BAND — reusable band definitions.
-- ASSUMPTION A1: one OBSERVATION (archive data product) is tied to one
-- coarse spectral band (e.g. one detector's bandpass). Fine wavelength
-- variation across a detector stays inside the FITS header (spectral WCS)
-- and is NOT modelled here. Verify against IRSA SPHEREx product docs.
-- ---------------------------------------------------------------------
CREATE TABLE spectral_band (
    band_id           integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    band_name         text             NOT NULL,
    wavelength_min_um double precision NOT NULL,
    wavelength_max_um double precision NOT NULL,
    CONSTRAINT uq_spectral_band_name UNIQUE (band_name),
    CONSTRAINT ck_band_wavelength_order
        CHECK (wavelength_min_um > 0 AND wavelength_min_um < wavelength_max_um)
);

-- ---------------------------------------------------------------------
-- B. OBSERVATION — ONE ROW = ONE ARCHIVE DATA PRODUCT (one FITS image
-- file retrieved from IRSA), NOT a telescope pointing/visit.
-- ASSUMPTION A2: archive_id uniquely identifies that data product in the
-- chosen archive (UNVERIFIED; if false, drop uq_observation_archive_id).
-- fits_uri is deliberately NOT unique: uniqueness of archive_id already
-- prevents duplicate ingestion, and a file path is not an archive
-- guarantee (files may be moved or re-downloaded).
-- ra/dec centre come from the FITS header (external source), they are
-- not derivable from any other column of this schema.
-- ---------------------------------------------------------------------
CREATE TABLE observation (
    observation_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    archive_id       text             NOT NULL,
    band_id          integer          NOT NULL
                     REFERENCES spectral_band (band_id),
    observation_time timestamptz      NOT NULL,   -- mid-exposure time, UTC
    ra_center_deg    double precision NOT NULL,   -- ICRS, degrees
    dec_center_deg   double precision NOT NULL,   -- ICRS, degrees
    data_product     text             NOT NULL,   -- free label, e.g. 'spectral_image'
    fits_uri         text             NOT NULL,   -- local path or object-store URI
    CONSTRAINT uq_observation_archive_id UNIQUE (archive_id),
    CONSTRAINT ck_observation_ra  CHECK (ra_center_deg >= 0 AND ra_center_deg < 360),
    CONSTRAINT ck_observation_dec CHECK (dec_center_deg BETWEEN -90 AND 90),
    CONSTRAINT ck_observation_text_nonempty
        CHECK (archive_id <> '' AND data_product <> '' AND fits_uri <> '')
);
CREATE INDEX ix_observation_band ON observation (band_id);

-- ---------------------------------------------------------------------
-- G. SPATIAL_FOOTPRINT — at most ONE footprint per observation
-- (one image = one contiguous region). Kept separate because it is
-- optional and can be regenerated from the FITS WCS.
-- sky_region uses the built-in `polygon` type (no extension): points are
-- (ra_deg, dec_deg) treated as a PLANAR approximation. It does not handle
-- RA wrap-around at 0/360 or the poles; use Astropy for exact sky tests.
-- Future option: PostGIS / pgSphere (extensions) for true spherical geometry.
-- ---------------------------------------------------------------------
CREATE TABLE spatial_footprint (
    footprint_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    observation_id bigint  NOT NULL
                   REFERENCES observation (observation_id) ON DELETE CASCADE,
    sky_region     polygon NOT NULL,
    CONSTRAINT uq_footprint_observation UNIQUE (observation_id)
);

-- ---------------------------------------------------------------------
-- C. COMPARISON_JOB — one execution of the comparison pipeline.
-- `parameters` is an OPAQUE JSON configuration snapshot (e.g. scale
-- factor k, reprojection method, detection threshold). It is treated as
-- one atomic value by the database and is NOT claimed to be normalized.
-- If individual parameters must be queried relationally, model a
-- JOB_PARAMETER(job_id, name, value) table instead.
-- ---------------------------------------------------------------------
CREATE TABLE comparison_job (
    job_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at    timestamptz NOT NULL DEFAULT now(),
    status        text        NOT NULL DEFAULT 'pending',
    parameters    jsonb       NOT NULL DEFAULT '{}'::jsonb,
    error_message text,
    CONSTRAINT ck_job_status
        CHECK (status IN ('pending', 'running', 'succeeded', 'failed')),
    CONSTRAINT ck_job_parameters_object CHECK (jsonb_typeof(parameters) = 'object'),
    CONSTRAINT ck_job_error_only_if_failed
        CHECK (error_message IS NULL OR status = 'failed')
);

-- ---------------------------------------------------------------------
-- D. COMPARISON_INPUT — observations used by a job, with order.
-- input_order is unique WITHIN a job only. Convention: input_order = 1 is
-- the REFERENCE image A; every input with input_order >= 2 is a TARGET
-- image B. No is_reference column exists (it would be derivable from
-- input_order and would be redundant).
-- Application rules (not expressible as plain constraints): >= 2 inputs
-- per job; input_order contiguous 1..n; compatible bands/grids.
-- ---------------------------------------------------------------------
CREATE TABLE comparison_input (
    job_id         bigint  NOT NULL
                   REFERENCES comparison_job (job_id) ON DELETE CASCADE,
    observation_id bigint  NOT NULL
                   REFERENCES observation (observation_id),
    input_order    integer NOT NULL,
    PRIMARY KEY (job_id, observation_id),
    CONSTRAINT uq_input_job_order UNIQUE (job_id, input_order),
    CONSTRAINT ck_input_order_positive CHECK (input_order >= 1)
);
CREATE INDEX ix_input_observation ON comparison_input (observation_id);

-- ---------------------------------------------------------------------
-- E. PROCESSING_ARTIFACT — references to generated files (never the
-- pixel arrays themselves).
-- artifact_type is a CHECK-constrained label, not a lookup table: it has
-- no dependent attributes. Do NOT add mime_type/extension columns that
-- depend on artifact_type without creating a lookup table (3NF).
-- observation_id is OPTIONAL: when set, the artifact belongs to that
-- specific input (e.g. the reprojected image of one target). The composite
-- FK uses MATCH SIMPLE, so it is not checked while observation_id IS NULL.
-- storage_uri is UNIQUE: one stored file = one artifact row.
-- ---------------------------------------------------------------------
CREATE TABLE processing_artifact (
    artifact_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id         bigint      NOT NULL
                   REFERENCES comparison_job (job_id) ON DELETE CASCADE,
    observation_id bigint,
    artifact_type  text        NOT NULL,
    storage_uri    text        NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_artifact_storage_uri UNIQUE (storage_uri),
    CONSTRAINT ck_artifact_type CHECK (artifact_type IN
        ('reprojected_fits', 'difference_fits', 'difference_preview',
         'diagnostic_image', 'other')),
    CONSTRAINT ck_artifact_uri_nonempty CHECK (storage_uri <> ''),
    CONSTRAINT fk_artifact_input
        FOREIGN KEY (job_id, observation_id)
        REFERENCES comparison_input (job_id, observation_id) ON DELETE CASCADE
);
CREATE INDEX ix_artifact_job   ON processing_artifact (job_id);
CREATE INDEX ix_artifact_input ON processing_artifact (job_id, observation_id);

-- ---------------------------------------------------------------------
-- F. DETECTION — one measured source from one job on one input.
-- (job_id, observation_id) is a COMPOSITE FK to COMPARISON_INPUT, so a
-- detection can only reference an observation that was really an input of
-- that job.
-- ASSUMPTION A4: x_pixel / y_pixel are 0-based (Astropy origin=0) pixel
-- coordinates in the NATIVE pixel grid of observation_id's FITS image.
-- Sky position is NOT stored: (observation_id, x, y) -> (ra, dec) via the
-- FITS WCS. Detection time = observation.observation_time (via FK).
-- `significance` is NOT stored: significance := flux / flux_uncertainty
-- (see view detection_significance).
-- ---------------------------------------------------------------------
CREATE TABLE detection (
    detection_id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id                 bigint           NOT NULL,
    observation_id         bigint           NOT NULL,
    x_pixel                double precision NOT NULL,   -- pixels, sub-pixel centroid
    y_pixel                double precision NOT NULL,   -- pixels, sub-pixel centroid
    flux                   double precision NOT NULL,   -- in the image's flux unit
    flux_uncertainty       double precision NOT NULL,   -- 1-sigma, same unit as flux
    positional_uncertainty double precision NOT NULL,   -- 1-sigma centroid error, pixels
    CONSTRAINT fk_detection_input
        FOREIGN KEY (job_id, observation_id)
        REFERENCES comparison_input (job_id, observation_id) ON DELETE CASCADE,
    -- Business rule: one detection per centroid per (job, input). Guards
    -- against double insertion on re-runs; exact float equality only.
    CONSTRAINT uq_detection_position
        UNIQUE (job_id, observation_id, x_pixel, y_pixel),
    CONSTRAINT ck_detection_flux_unc_positive CHECK (flux_uncertainty > 0),
    CONSTRAINT ck_detection_pos_unc_nonneg    CHECK (positional_uncertainty >= 0),
    CONSTRAINT ck_detection_pixel_origin      CHECK (x_pixel >= -0.5 AND y_pixel >= -0.5)
);

-- ---------------------------------------------------------------------
-- H. CANDIDATE_TRACK — a HYPOTHESIS that several detections belong to
-- one object. Not a confirmed object. Not tied to one job: member
-- detections may come from different jobs.
-- estimated_motion_* are STORED FIT RESULTS (nullable until a fit
-- exists), unit arcsec/hour on the sky, RA component includes cos(dec).
-- They are not a pure function of columns in this schema (the fit also
-- needs WCS data from FITS files and an estimator choice), so they are
-- kept as stored estimates; they go stale if membership changes and must
-- then be recomputed by the application.
-- candidate_status 'accepted' means "accepted as worth follow-up", not
-- "confirmed".
-- ---------------------------------------------------------------------
CREATE TABLE candidate_track (
    track_id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    candidate_status     text NOT NULL DEFAULT 'proposed',
    classification       text NOT NULL DEFAULT 'unclassified',
    estimated_motion_ra  double precision,   -- arcsec/hour
    estimated_motion_dec double precision,   -- arcsec/hour
    CONSTRAINT ck_track_status CHECK (candidate_status IN
        ('proposed', 'under_review', 'accepted', 'rejected')),
    CONSTRAINT ck_track_classification CHECK (classification IN
        ('unclassified', 'moving_object_candidate',
         'variable_source_candidate', 'artifact')),
    CONSTRAINT ck_track_motion_pair
        CHECK ((estimated_motion_ra IS NULL) = (estimated_motion_dec IS NULL))
);

-- ---------------------------------------------------------------------
-- I. TRACK_DETECTION — many-to-many link. A detection MAY belong to
-- several competing track hypotheses (no uniqueness on detection_id).
-- match_distance: angular residual (arcsec) between the detection and the
-- track's fitted position at the detection's epoch, defined only once a
-- fit exists (else NULL). match_score: algorithm-defined association
-- score; ASSUMPTION: not a function of match_distance alone (otherwise it
-- would be redundant and must be dropped to stay in 3NF).
-- Application rules: >= 2 detections per track; at most one detection per
-- observation per track (needs a trigger or app check, see design doc).
-- ---------------------------------------------------------------------
CREATE TABLE track_detection (
    track_id       bigint NOT NULL
                   REFERENCES candidate_track (track_id) ON DELETE CASCADE,
    detection_id   bigint NOT NULL
                   REFERENCES detection (detection_id) ON DELETE RESTRICT,
    match_distance double precision,
    match_score    double precision,
    PRIMARY KEY (track_id, detection_id),
    CONSTRAINT ck_track_detection_distance
        CHECK (match_distance IS NULL OR match_distance >= 0)
);
CREATE INDEX ix_track_detection_detection ON track_detection (detection_id);

-- ---------------------------------------------------------------------
-- Derived value, deliberately NOT a stored column.
-- ---------------------------------------------------------------------
CREATE VIEW detection_significance AS
SELECT d.*, d.flux / d.flux_uncertainty AS significance
FROM detection d;

COMMIT;

-- ---------------------------------------------------------------------
-- Application-rule audit queries (each should return zero rows).
-- ---------------------------------------------------------------------
-- Jobs with fewer than 2 inputs, or non-contiguous input_order:
--   SELECT job_id FROM comparison_input GROUP BY job_id
--   HAVING count(*) < 2 OR min(input_order) <> 1 OR max(input_order) <> count(*);
-- Inputs of one job that mix different spectral bands:
--   SELECT ci.job_id FROM comparison_input ci
--   JOIN observation o USING (observation_id)
--   GROUP BY ci.job_id HAVING count(DISTINCT o.band_id) > 1;
-- Tracks with fewer than 2 detections:
--   SELECT track_id FROM candidate_track t
--   WHERE (SELECT count(*) FROM track_detection td WHERE td.track_id = t.track_id) < 2;
-- Tracks holding two detections from the same observation:
--   SELECT td.track_id, d.observation_id
--   FROM track_detection td JOIN detection d USING (detection_id)
--   GROUP BY td.track_id, d.observation_id HAVING count(*) > 1;
