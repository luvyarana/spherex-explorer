# Database design (schema v2, fourteen entities)

The relational schema for SPHEREx Explorer: PostgreSQL 13+, no extensions. Schema v2 is the nine v1 tables in [schema.sql](schema.sql) plus [schema_v2_additions.sql](schema_v2_additions.sql), merged on 1 December 2026 (pull request #2). The v1 part is normalised to 3NF under the dependencies declared in [SPHEREx_ER_Design.md](SPHEREx_ER_Design.md); section 15 there covers v2, including two deliberate, enforced copies. This is the ER model of Implementation Plan v1.3, section 1.2, and the subject of tracker task 7.

The diagram below shows v2. CI checks it against a live v2 database on every push (`check_consistency.py --mmd SPHEREx_ER_v2.mmd`), so it cannot drift from the SQL.

The model is flexible: entities and columns can be added, changed or removed through a reviewed migration that updates this diagram, the schema tests and plan section 1.2 together.

```mermaid
---
title: SPHEREx Explorer ER Diagram, schema v2 (schema.sql + schema_v2_additions.sql)
---
erDiagram
    SPECTRAL_BAND ||--o{ OBSERVATION : "classifies"
    OBSERVATION ||--o| SPATIAL_FOOTPRINT : "covers"
    OBSERVATION ||--o{ COMPARISON_INPUT : "used as"
    COMPARISON_JOB ||--o{ COMPARISON_INPUT : "takes"
    COMPARISON_JOB ||--o{ PROCESSING_ARTIFACT : "produces"
    COMPARISON_INPUT |o--o{ PROCESSING_ARTIFACT : "optionally scopes"
    COMPARISON_INPUT ||--o{ DETECTION : "yields"
    COMPARISON_INPUT ||--o{ SOURCE_MEASUREMENT : "is measured in"
    CANDIDATE_TRACK ||--|{ TRACK_DETECTION : "groups"
    DETECTION ||--o{ TRACK_DETECTION : "supports"
    CANDIDATE_TRACK ||--o{ CANDIDATE_REVIEW : "is reviewed in"
    PROCESSING_ARTIFACT ||--o{ DIFFERENCE_RESIDUAL : "contains"
    DIFFERENCE_RESIDUAL ||--o{ RESIDUAL_DETECTION : "is supported by"
    DETECTION ||--o{ RESIDUAL_DETECTION : "supports"
    SOURCE |o--o{ SOURCE_MEASUREMENT : "fixed target of"
    CANDIDATE_TRACK |o--o{ SOURCE_MEASUREMENT : "moving target of"
    DETECTION |o--o{ SOURCE_MEASUREMENT : "same-image detection for"

    SPECTRAL_BAND {
        int band_id PK
        text band_name UK
        double wavelength_min_um
        double wavelength_max_um
    }

    OBSERVATION {
        bigint observation_id PK
        text archive_id UK "full product name (decision 1)"
        int band_id FK
        timestamptz observation_time "DATE-AVG, UTC"
        double ra_center_deg
        double dec_center_deg
        text data_product
        text fits_uri "not unique"
        text data_release "v2"
        text sha256 "v2"
        timestamptz retrieved_at "v2"
        text native_time "v2, header value"
        text native_time_scale "v2"
    }

    SPATIAL_FOOTPRINT {
        bigint footprint_id PK
        bigint observation_id FK, UK "at most one per observation"
        polygon sky_region "planar ra-dec approximation"
    }

    COMPARISON_JOB {
        bigint job_id PK
        timestamptz created_at
        text status "queued, running, retrying, succeeded, rejected, failed"
        jsonb parameters "opaque snapshot"
        text error_message
        text job_type "v2: ingest, comparison, measurement"
        text reason_code "v2"
        int attempt_count "v2"
        uuid lease_token "v2, only while running"
        timestamptz lease_expires_at "v2"
        text execution_signature "v2, unique among succeeded jobs"
    }

    COMPARISON_INPUT {
        bigint job_id PK, FK "composite PK part 1"
        bigint observation_id PK, FK "composite PK part 2"
        int input_order "UNIQUE with job_id; 1 = reference"
        text plane_selector PK "v2, composite PK part 3"
    }

    PROCESSING_ARTIFACT {
        bigint artifact_id PK
        bigint job_id FK
        bigint observation_id FK "nullable; composite FK to COMPARISON_INPUT"
        text artifact_type "CHECK enum"
        text storage_uri UK
        timestamptz created_at
        text plane_selector FK "v2, primary for job-level artifacts"
        text sha256 "v2"
    }

    DETECTION {
        bigint detection_id PK
        bigint job_id FK "composite FK to COMPARISON_INPUT"
        bigint observation_id FK "composite FK to COMPARISON_INPUT"
        double x_pixel "native grid, 0-based"
        double y_pixel "native grid, 0-based"
        double flux
        double flux_uncertainty
        double positional_uncertainty "pixels"
        text plane_selector FK "v2, composite FK part 3"
        double ra_deg "v2, ICRS"
        double dec_deg "v2, ICRS"
        double sigma_ra_arcsec "v2"
        double sigma_dec_arcsec "v2"
        double ra_dec_corr "v2"
    }

    CANDIDATE_TRACK {
        bigint track_id PK
        text candidate_status "CHECK enum"
        text classification "CHECK enum"
        double estimated_motion_ra "stored fit, arcsec per hour"
        double estimated_motion_dec "stored fit, arcsec per hour"
        double motion_sigma_ra "v2"
        double motion_sigma_dec "v2"
        double fit_reduced_chi2 "v2"
        int quality_flags "v2"
    }

    TRACK_DETECTION {
        bigint track_id PK, FK "composite PK part 1"
        bigint detection_id PK, FK "composite PK part 2"
        double match_distance "arcsec, nullable"
        double match_score "chi-square, nullable"
    }

    CANDIDATE_REVIEW {
        bigint review_id PK
        bigint track_id FK
        text reviewer
        text decision "confirm, reject, inconclusive"
        text rationale
        text evidence_uri
        timestamptz reviewed_at "append-only table"
    }

    SOURCE {
        bigint source_id PK
        double ra_deg "fixed ICRS position"
        double dec_deg
        timestamptz created_at
    }

    DIFFERENCE_RESIDUAL {
        bigint residual_id PK
        bigint artifact_id FK "composite FK to PROCESSING_ARTIFACT"
        bigint job_id FK "copy of the artifact's job"
        text artifact_type FK "difference_fits or significance_fits"
        double x_pixel
        double y_pixel
        double ra_deg
        double dec_deg
        double peak_z "signed"
        double signed_flux
        double flux_uncertainty
        int npix
        int quality_flags
        timestamptz created_at
    }

    RESIDUAL_DETECTION {
        bigint residual_id PK, FK "composite FK with job_id"
        bigint detection_id PK, FK "composite FK with job_id"
        bigint job_id FK "same job on both sides"
    }

    SOURCE_MEASUREMENT {
        bigint measurement_id PK
        bigint job_id FK "composite FK to COMPARISON_INPUT"
        bigint observation_id FK
        text plane_selector FK
        bigint source_id FK "exactly one of source_id, track_id"
        bigint track_id FK
        bigint detection_id FK "same observation and plane"
        text method "aperture, psf, forced_fixed, forced_track"
        double ra_deg
        double dec_deg
        double aperture_radius_pix
        double flux "signed"
        text flux_unit
        text uncertainty_status "measured or unavailable"
        double flux_uncertainty
        boolean is_upper_limit
        double limit_sigma
        text wavelength_source
        double effective_wavelength_um
        int quality_flags
        timestamptz created_at
    }
```

| File | What it is |
| --- | --- |
| [schema.sql](schema.sql) | The nine tables, keys, constraints and the `detection_significance` view |
| [test_schema.sql](test_schema.sql) | Structural tests: each expected failure must raise, each expected success must not |
| [SPHEREx_ER_v2.mmd](SPHEREx_ER_v2.mmd) | The v2 ER diagram source (Mermaid), shown above |
| [SPHEREx_ER.mmd](SPHEREx_ER.mmd) | The v1 diagram (nine tables), still checked against `schema.sql` |
| [SPHEREx_ER_Diagram.svg](SPHEREx_ER_Diagram.svg) | The v1 diagram, rendered; GitHub renders the v2 diagram above directly |
| [SPHEREx_ER_Design.md](SPHEREx_ER_Design.md) | Assumptions, entity and attribute definitions, functional dependencies and the 1NF to 3NF analysis |
| [SPHEREx_Audit.md](SPHEREx_Audit.md) | Audit of the design decisions and the problems corrected |
| [assumptions.md](assumptions.md) | Every design and FITS assumption, what real files have verified, and what is still open |
| [check_consistency.py](check_consistency.py) | Checks that a diagram and the database agree: live PostgreSQL (v1 or, with `--mmd SPHEREx_ER_v2.mmd`, v2), or `--static` against schema.sql (v1) |

## Run the tests

Needs a PostgreSQL server and `psql`. Use a scratch database:

```bash
createdb spherex_schema_test
psql -X -v ON_ERROR_STOP=1 -d spherex_schema_test -f schema.sql
psql -X -v ON_ERROR_STOP=1 -d spherex_schema_test -f test_schema.sql
```

All tests should pass: the last lines print `passed | failed` as `40 | 0`, and `psql` exits with an error if any test fails.

## Schema v2 additions (merged 1 December 2026)

The v2 files add what the Final Classical V1 Tracker needs and the nine tables cannot store. They keep all nine v1 tables and only add tables, columns and wider checks; one key changes so a job can use two planes of the same FITS file. The diagram above shows the result.

| File | What it is |
| --- | --- |
| [schema_v2_additions.sql](schema_v2_additions.sql) | Upgrade from v1 to v2 |
| [schema_v2_rollback.sql](schema_v2_rollback.sql) | Downgrade from v2 to v1; locks the affected tables, then refuses, changing nothing, if any v2-only data exists (rows in new tables, populated v2 columns, leases, non-primary planes) |
| [test_schema_v2_upgrade.sql](test_schema_v2_upgrade.sql) | Upgrade tests on legacy v1 rows; run on an empty database |
| [test_schema_v2.sql](test_schema_v2.sql) | Tests for every v2 addition |
| [test_schema_v2_rollback.sql](test_schema_v2_rollback.sql) | Tests that the rollback refuses when it must, leaves schema and rows unchanged when it does, and restores v1 when it can |
| [test_schema_v2_concurrency.sh](test_schema_v2_concurrency.sh) | Two `psql` sessions at once: a residual insert and an artifact retype cannot both commit |
| [test_schema_v2_rollback_concurrency.sh](test_schema_v2_rollback_concurrency.sh) | Two `psql` sessions at once: the rollback waits for writes in progress and still refuses when they add v2-only data; run on its own scratch database |

### Schema v2.1

Applied on top of v2. It implements decisions 1 to 5 and the track rule from [assumptions.md](assumptions.md):

- a `value_status` that tells masked measurements apart from unknown and unavailable values;
- `public_id` UUIDs for the API;
- a format check on `plane_selector`;
- at most one detection per observation in a track;
- flux in µJy;
- `archive_id` and `data_release` in the IRSA formats.

| File | What it is |
| --- | --- |
| [schema_v21_additions.sql](schema_v21_additions.sql) | Upgrade from v2 to v2.1. It first checks every existing row and refuses, listing each problem, if any breaks a v2.1 rule; [assumptions.md](assumptions.md) says how to fix each kind |
| [schema_v21_rollback.sql](schema_v21_rollback.sql) | Downgrade to v2; refuses while masked or no-coverage measurements exist |
| [test_schema_v21.sql](test_schema_v21.sql) | Tests for every v2.1 rule |
| [test_schema_v21_upgrade.sql](test_schema_v21_upgrade.sql) | Upgrade test, run on an empty database from this folder. v2 rows that break each rule make the upgrade refuse and are named in the message. After the documented fixes, the upgrade succeeds and existing measurements keep their values |
| [test_schema_v21_rollback.sql](test_schema_v21_rollback.sql) | Rollback refusal and restore test |

### Schema v2.2

Applied on top of v2.1. It stores footprints on the sphere (decision 8 in [assumptions.md](assumptions.md)): the outline vertices, the centre as a unit vector and the bounding-cap radius. SQL shortlists overlaps with `footprint_candidates()` and `footprint_candidate_pairs()`, and `footprint.py` decides them exactly. `sky_region` becomes optional and is retired later.

| File | What it is |
| --- | --- |
| [schema_v22_additions.sql](schema_v22_additions.sql) | Upgrade from v2.1 to v2.2; existing footprints are kept and marked as needing regeneration |
| [schema_v22_rollback.sql](schema_v22_rollback.sql) | Downgrade to v2.1; refuses while a footprint has no `sky_region` |
| [test_schema_v22.sql](test_schema_v22.sql) | Tests for every v2.2 rule and both search functions, across RA 0 and at the poles |
| [test_schema_v22_upgrade.sql](test_schema_v22_upgrade.sql) | Upgrade test, run on an empty database |
| [test_schema_v22_rollback.sql](test_schema_v22_rollback.sql) | Rollback refusal and restore test |

What v2 adds, with the tracker tasks that need it:

| Change | Tasks |
| --- | --- |
| Job states queued, running, retrying, succeeded, rejected, failed; job type; reason code; attempt count; lease token and expiry; execution signature (at most one succeeded job per signature) | 31, A1, A5, A24, A27 |
| Observation: data release, SHA-256, retrieval time, native time and time scale | A5, A10 |
| Plane selector on job inputs, detections, artifacts and measurements | Plan v1.3 section 1.2 |
| Artifact types for variance, mask, significance, display tiles, CSV exports and run manifests, plus a checksum | 9, 16, 17, A6, A23 |
| Detection sky position (RA/Dec) with uncertainties and correlation | A12 |
| Track motion uncertainties, fit chi-square and quality flags | 22, A13 |
| `candidate_review`: append-only review history | A16, A29 |
| `source`: a fixed sky position for light curves of non-moving sources | A21, A22 |
| `difference_residual` and `residual_detection`: signed residuals on difference images, kept apart from epoch detections. Composite foreign keys keep a residual on a difference or significance artifact and its supporting detections in the same job | 17, 18, A12 |
| `source_measurement`: photometry, forced flux, upper limits, explicit "unavailable" uncertainty and wavelength source | A17 to A23 |

Run them on a scratch database that already has v1 applied:

```bash
psql -X -v ON_ERROR_STOP=1 -d spherex_schema_test -f schema_v2_additions.sql
psql -X -v ON_ERROR_STOP=1 -d spherex_schema_test -f test_schema_v2.sql
PGDATABASE=spherex_schema_test bash test_schema_v2_concurrency.sh
```

**Decided in the PR #2 review (option A):** `source_measurement.detection_id` is the epoch detection on the image being measured. A composite foreign key makes the detection's observation and plane match the measurement's. The job may differ, so a separate measurement job can cite a detection that an earlier job found on the same image. Forced photometry at a position taken from another image leaves `detection_id` empty: its position is `ra_deg`/`dec_deg`, and its origin is `source_id` or `track_id`.
