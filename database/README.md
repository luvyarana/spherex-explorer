# SPHEREx Explorer — Database

This directory contains documentation and migration files for the PostgreSQL database used by SPHEREx Explorer.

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

> **Migrations not yet initialised.** Database tables and Alembic migrations will be created in the database design phase.

## Schema Overview (planned)

The following entities are planned for the initial schema:

- **observations** — SPHEREx FITS observation records and metadata
- **detections** — Astronomical sources detected in each observation
- **candidates** — Cross-epoch source associations and motion candidates
- **processing_jobs** — Tracking of background processing tasks
- **artifacts** — Generated scientific outputs (processed images, catalogues)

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
