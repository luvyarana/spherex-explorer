# SPHEREx Explorer Project Structure

The repository follows the shared implementation plan v1.1. The frontend,
scientific package scaffold, and PostgreSQL schema have automated checks in CI.

| Path | Responsibility | Current state |
| --- | --- | --- |
| `apps/web/` | React and JavaScript frontend built with Vite | Scaffold, linting, formatting, and build configured |
| `services/api/` | HTTP API for observation discovery, comparisons, and candidate review | Minimal health stub. FastAPI and Uvicorn are outside the locked scientific environment |
| `workers/reduction/` | FITS handling, preprocessing, source detection, alignment, and tracking | Installable Python package scaffold |
| `packages/contracts/` | Shared interface contracts | Placeholder |
| `infra/` | Infrastructure configuration | Placeholder |
| `docs/database/` | PostgreSQL schema, ER design, and schema validation | Nine-entity SQL schema and structural tests |
| `tests/` | Python smoke tests and synthetic fixtures | Package and dependency smoke tests; fixtures directory reserved |
| `data/` | Local FITS observations, processed results, and samples | Contents ignored; directory markers tracked |
| `scripts/` | Development and data inspection utilities | Placeholder |

## Component Boundaries

The frontend will communicate with the API over HTTP. The API will coordinate
comparison jobs and persist their results using the
[database schema](../database/README.md). Scientific processing belongs in
`workers/reduction/` so it can be tested independently of the API and database.
The SQL schema is implemented, and schema changes stay as versioned SQL files
([Classical V1 decisions](v1-decisions.md), D1).

## Data and Checks

Keep downloaded observations and generated outputs under local `data/` folders.
Tiny synthetic FITS fixtures belong in `tests/fixtures/` under the V1 plan.
For setup and checks, see the [project README](../../README.md#development-checks).
