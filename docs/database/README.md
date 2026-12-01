# Database design (v1, nine entities)

The v1 relational schema for SPHEREx Explorer: PostgreSQL 12+, no extensions, normalised to 3NF under the dependencies declared in [SPHEREx_ER_Design.md](SPHEREx_ER_Design.md). It is the starting ER model in Implementation Plan v1.3, section 1.2, and the subject of tracker task 7.

The model is flexible: entities and columns can be added, changed or removed through a reviewed migration that updates this diagram, the schema tests and plan section 1.2 together.

```mermaid
---
title: SPHEREx Explorer ER Diagram (strict 3NF under declared FDs)
---
erDiagram
    SPECTRAL_BAND ||--o{ OBSERVATION : "classifies"
    OBSERVATION ||--o| SPATIAL_FOOTPRINT : "covers"
    OBSERVATION ||--o{ COMPARISON_INPUT : "used as"
    COMPARISON_JOB ||--|{ COMPARISON_INPUT : "takes"
    COMPARISON_JOB ||--o{ PROCESSING_ARTIFACT : "produces"
    COMPARISON_INPUT |o--o{ PROCESSING_ARTIFACT : "optionally scopes"
    COMPARISON_INPUT ||--o{ DETECTION : "yields"
    CANDIDATE_TRACK ||--|{ TRACK_DETECTION : "groups"
    DETECTION ||--o{ TRACK_DETECTION : "supports"

    SPECTRAL_BAND {
        int band_id PK
        text band_name UK
        double wavelength_min_um
        double wavelength_max_um
    }

    OBSERVATION {
        bigint observation_id PK
        text archive_id UK "assumption A2"
        int band_id FK
        timestamptz observation_time
        double ra_center_deg
        double dec_center_deg
        text data_product
        text fits_uri "not unique"
    }

    SPATIAL_FOOTPRINT {
        bigint footprint_id PK
        bigint observation_id FK, UK "at most one per observation"
        polygon sky_region "planar ra-dec approximation"
    }

    COMPARISON_JOB {
        bigint job_id PK
        timestamptz created_at
        text status "CHECK enum"
        jsonb parameters "opaque snapshot"
        text error_message
    }

    COMPARISON_INPUT {
        bigint job_id PK, FK "composite PK part 1"
        bigint observation_id PK, FK "composite PK part 2"
        int input_order "UNIQUE with job_id; 1 = reference"
    }

    PROCESSING_ARTIFACT {
        bigint artifact_id PK
        bigint job_id FK
        bigint observation_id FK "nullable; composite FK with job_id"
        text artifact_type "CHECK enum"
        text storage_uri UK
        timestamptz created_at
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
    }

    CANDIDATE_TRACK {
        bigint track_id PK
        text candidate_status "CHECK enum"
        text classification "CHECK enum"
        double estimated_motion_ra "stored fit, arcsec per hour"
        double estimated_motion_dec "stored fit, arcsec per hour"
    }

    TRACK_DETECTION {
        bigint track_id PK, FK "composite PK part 1"
        bigint detection_id PK, FK "composite PK part 2"
        double match_distance "arcsec, nullable"
        double match_score "nullable"
    }
```

| File | What it is |
| --- | --- |
| [schema.sql](schema.sql) | The nine tables, keys, constraints and the `detection_significance` view |
| [test_schema.sql](test_schema.sql) | Structural tests: each expected failure must raise, each expected success must not |
| [SPHEREx_ER.mmd](SPHEREx_ER.mmd) | The ER diagram source (Mermaid), shown above |
| [SPHEREx_ER_Diagram.svg](SPHEREx_ER_Diagram.svg) | The same diagram, rendered |
| [SPHEREx_ER_Design.md](SPHEREx_ER_Design.md) | Assumptions, entity and attribute definitions, functional dependencies and the 1NF to 3NF analysis |
| [SPHEREx_Audit.md](SPHEREx_Audit.md) | Audit of the design decisions and the problems corrected |
| [assumptions.md](assumptions.md) | Every design and FITS assumption, what real files have verified, and what is still open |
| [check_consistency.py](check_consistency.py) | Checks that the diagram and the database agree (live PostgreSQL, or `--static` against schema.sql) |

## Run the tests

Needs a PostgreSQL server and `psql`. Use a scratch database:

```bash
createdb spherex_schema_test
psql -X -v ON_ERROR_STOP=1 -d spherex_schema_test -f schema.sql
psql -X -v ON_ERROR_STOP=1 -d spherex_schema_test -f test_schema.sql
```

All tests should pass: the last lines print `passed | failed` as `40 | 0`, and `psql` exits with an error if any test fails.

## Proposed v2 additions (under review)

The v2 files add what the Final Classical V1 Tracker needs and the nine tables cannot store. They keep all nine v1 tables and only add tables, columns and wider checks; one key changes so a job can use two planes of the same FITS file. The diagram above still shows v1 and is updated once v2 is approved.

| File | What it is |
| --- | --- |
| [schema_v2_additions.sql](schema_v2_additions.sql) | Upgrade from v1 to v2 |
| [schema_v2_rollback.sql](schema_v2_rollback.sql) | Downgrade from v2 to v1; locks the affected tables, then refuses, changing nothing, if any v2-only data exists (rows in new tables, populated v2 columns, leases, non-primary planes) |
| [test_schema_v2_upgrade.sql](test_schema_v2_upgrade.sql) | Upgrade tests on legacy v1 rows; run on an empty database |
| [test_schema_v2.sql](test_schema_v2.sql) | Tests for every v2 addition |
| [test_schema_v2_rollback.sql](test_schema_v2_rollback.sql) | Tests that the rollback refuses when it must, leaves schema and rows unchanged when it does, and restores v1 when it can |
| [test_schema_v2_concurrency.sh](test_schema_v2_concurrency.sh) | Two `psql` sessions at once: a residual insert and an artifact retype cannot both commit |
| [test_schema_v2_rollback_concurrency.sh](test_schema_v2_rollback_concurrency.sh) | Two `psql` sessions at once: the rollback waits for writes in progress and still refuses when they add v2-only data; run on its own scratch database |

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
