# SPHEREx Explorer — Database

This directory holds documentation and a placeholder for SPHEREx Explorer’s PostgreSQL migrations.

## Technology Stack

| Technology | Purpose |
|---|---|
| PostgreSQL | Primary relational database |
| SQLAlchemy | Python ORM and query layer |
| Alembic | Schema migration management |
| asyncpg | Async PostgreSQL driver |

## Directory Structure

```
database/
├── migrations/   Alembic auto-generated migration scripts
└── README.md     This file
```

> **Note:** SQLAlchemy model definitions live in `backend/app/models/`. The `database/` directory contains only migration scripts and database-level documentation. Do not duplicate model definitions here.

## Status

> **Implementation pending.** The nine-entity design is documented in the shared ER diagram and implementation plan v1.1. ORM models, database tables, and Alembic migrations are pending.

## Schema Overview (planned)

The agreed design defines nine entities:

- `spectral_band` — Wavelength band definitions for observations
- `observation` — Archive FITS products and their metadata
- `spatial_footprint` — Optional sky coverage for an observation
- `comparison_job` — Comparison runs and their parameters and status
- `comparison_input` — Observations selected for a comparison job
- `processing_artifact` — Outputs produced by a comparison job
- `detection` — Sources measured in comparison inputs
- `candidate_track` — Candidate moving-object tracks
- `track_detection` — Links between candidate tracks and detections

## Getting Started (future)

```bash
# From the project root with .venv active
alembic upgrade head
```

## Configuration

Database connection details are set via environment variables. See `.env.example` at the project root.

```
DATABASE_URL=postgresql+asyncpg://user:password@localhost:5432/spherex_explorer
```
