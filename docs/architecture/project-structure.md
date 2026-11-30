# SPHEREx Explorer — Project Structure and Architecture

> **Document status:** Initial architecture — reflects the project foundation established in the first development phase.
> Features described as "planned" are not yet implemented.

---

## Overview

SPHEREx Explorer is a full-stack scientific research platform. It is organised into five principal layers:

```
React.js Frontend  ←→  FastAPI Backend  ←→  PostgreSQL Database
                              ↕
                   Scientific Processing Modules
                              ↕
                   FITS Observations / Data Files
```

Each layer has a clearly defined responsibility and communicates with adjacent layers through documented interfaces.

---

## Directory Responsibilities

### `backend/`

The FastAPI backend application.

| Sub-directory | Responsibility |
|---|---|
| `backend/app/api/` | FastAPI route handlers (endpoints). Each feature area gets its own router module. |
| `backend/app/core/` | Application configuration, settings (loaded from environment), and cross-cutting concerns such as logging and error handling. |
| `backend/app/models/` | SQLAlchemy ORM model definitions — one file per database entity. |
| `backend/app/schemas/` | Pydantic request/response schemas for API validation and serialisation. |
| `backend/app/services/` | Business logic and service classes that orchestrate database queries and scientific processing calls. |
| `backend/app/main.py` | FastAPI application entry point. Registers routers and application-level middleware. |
| `backend/tests/` | Unit tests for backend routes, services, and models using Pytest and HTTPX. |
| `backend/requirements.txt` | Python dependency list for the backend and scientific processing layer. |

> **Model definition rule:** ORM models are defined **only** in `backend/app/models/`. The `database/` directory contains migration scripts only. Do not duplicate model definitions.

---

### `frontend/`

The React.js web application.

| Sub-directory | Responsibility |
|---|---|
| `frontend/public/` | Static files served verbatim (e.g. `favicon.ico`). |
| `frontend/src/assets/` | Images, icons, and other static resources imported by components. |
| `frontend/src/components/` | Reusable React components (image viewers, source overlays, tables, charts). |
| `frontend/src/pages/` | Top-level page components mapped to application routes. |
| `frontend/src/services/` | Fetch API modules that communicate with the FastAPI backend. One module per API domain area. |
| `frontend/src/hooks/` | Custom React hooks that encapsulate shared stateful logic. |
| `frontend/src/styles/` | Global and shared CSS3 stylesheets. |

> **Language:** JavaScript (ES6+). TypeScript is **not** used in this project.

---

### `scientific/`

Independent Python processing modules. These modules have **no dependency** on FastAPI, React, or the database layer. They can be developed, tested, and executed in isolation.

| Sub-directory | Responsibility |
|---|---|
| `scientific/fits/` | FITS file reading, header inspection, image array extraction, and WCS loading using Astropy. |
| `scientific/preprocessing/` | Background estimation, noise characterisation, quality-flag masking, and image normalisation. |
| `scientific/detection/` | Astronomical source detection and photometry using Photutils and SciPy. |
| `scientific/alignment/` | Conditional WCS-based image reprojection onto a common coordinate grid using Reproject. Applied only when scientifically appropriate. |
| `scientific/tracking/` | Cross-epoch source association and candidate motion estimation. |
| `scientific/validation/` | Scientific validation utilities, sanity checks, and reproducibility helpers. |

> **Scientific constraint:** Version 1 uses classical algorithms only. Machine learning is excluded.

> **Testing scientific modules:** Each sub-module should have a corresponding test file in `tests/` or `backend/tests/`. Modules are tested with small approved sample FITS files stored in `data/samples/`.

---

### `database/`

Database configuration, schema documentation, and Alembic migration scripts.

| Path | Responsibility |
|---|---|
| `database/migrations/` | Alembic auto-generated migration scripts. Each migration represents a schema change. |
| `database/README.md` | Documents the planned schema, entities, and setup instructions. |

---

### `data/`

Local astronomical data storage. **Large files must never be committed to Git.**

| Sub-directory | Responsibility |
|---|---|
| `data/raw/` | Original unmodified FITS observations downloaded from IRSA/SPHEREx. Excluded from Git. |
| `data/processed/` | Outputs of the scientific pipeline (source catalogues, processed images). Excluded from Git. |
| `data/samples/` | Local sample FITS files used for testing and development. Contents are ignored by Git. |

> Git tracks the `.gitkeep` markers in these local data directories. The implementation plan treats synthetic test fixtures separately in `tests/fixtures/`. The current checkout has no fixture suite.

---

### `docs/`

Technical and scientific documentation.

| Sub-directory | Responsibility |
|---|---|
| `docs/architecture/` | System architecture, interface contracts, and design decisions (this document lives here). |
| `docs/research/` | Scientific research notes, literature references, and analysis findings. |
| `docs/tasks/` | Development task tracking, sprint planning, and completed milestones. |

---

### `scripts/`

Standalone utility scripts for development and scientific data inspection. These are not part of the application; they are run manually.

Examples (planned):
- FITS header inspection script
- IRSA data download helper
- Database seed script for development

---

### `tests/`

Shared integration and end-to-end tests that span more than one layer (e.g. API → service → database).

Unit tests that belong to a single layer live in that layer's own `tests/` sub-directory (e.g. `backend/tests/`).

---

## Planned Layer Communication

### React ↔ FastAPI

The React frontend communicates with the FastAPI backend exclusively through its REST API over HTTP.

```
Frontend (Vite dev server :5173)
    └── fetch('/api/observations')
            └── FastAPI backend (:8000)
                    └── /api/observations  →  GET handler
```

- All API modules live in `frontend/src/services/`.
- Frontend API base URL configuration is planned.
- The FastAPI application will configure CORS to allow requests from the frontend origin.
- The frontend receives JSON responses; it does not query the database directly.

### FastAPI ↔ Scientific Modules

The backend orchestrates scientific processing by calling functions from the `scientific/` layer.

```
API endpoint  →  Service layer  →  Scientific module function
                      ↕
                 PostgreSQL (job state, results)
```

- Scientific modules are pure Python functions with no FastAPI dependency.
- Long-running processing steps will be tracked as `comparison_job` records in the database.
- Results (source catalogues, motion candidates) are written to PostgreSQL and optionally to `data/processed/`.

### FastAPI ↔ PostgreSQL

SQLAlchemy ORM is used for all database interaction.

```
API route handler
    └── Service function
            └── SQLAlchemy session
                    └── PostgreSQL
```

- ORM models: `backend/app/models/`
- Database configuration and URL: environment variables (see `.env.example`)
- Schema changes: `alembic upgrade head` (from project root with `.venv` active)

---

## Developer Workflow

### Working Independently

**Sainy and Luvya can work in parallel** because each layer is decoupled:

| Layer | Can work independently because… |
|---|---|
| `scientific/` modules | No web or database dependency — requires only Python and a `.venv` |
| `backend/` endpoints | Mockable scientific results allow API development without real FITS data |
| `frontend/` | Mockable API responses allow UI development without a running backend |
| `database/` migrations | Schema can be evolved independently with Alembic |

### Shared Interfaces

The interfaces that must remain consistent between developers:

1. **API contract** — Endpoint paths, request bodies, and response schemas defined in `backend/app/schemas/`.
2. **Scientific function signatures** — Public functions in `scientific/` modules called by `backend/app/services/`.
3. **Database schema** — ORM models in `backend/app/models/` and corresponding Alembic migrations.

Agree on interface changes before modifying shared modules.

---

## Testing Strategy

| Test type | Location | Tools |
|---|---|---|
| Backend unit tests | `backend/tests/` | Pytest, HTTPX |
| Scientific module tests | `backend/tests/` or `tests/` | Pytest, small sample FITS files |
| Frontend component tests | `frontend/src/` (co-located) | Vitest, React Testing Library |
| Integration / E2E tests | `tests/` | Pytest, HTTPX |

---

## Status

| Component | Status |
|---|---|
| Project structure | ✅ Established |
| `.gitignore` | ✅ Configured |
| `backend/app/main.py` | ✅ Minimal health endpoint |
| `backend/requirements.txt` | ✅ Initial dependency list (unpinned) |
| `.env.example` | ✅ Placeholder configuration |
| Database schema | Nine-entity design documented in the [database README](../../database/README.md). ORM models and tables are pending. |
| Alembic migrations | 🔲 Not yet initialised |
| Science API routes | 🔲 Not yet implemented |
| React application | 🔲 Not yet scaffolded |
| Scientific modules | 🔲 Not yet implemented |

---

*Last updated: Phase 1 — Project Structure Setup*
