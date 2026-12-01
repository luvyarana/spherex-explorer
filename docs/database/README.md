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
