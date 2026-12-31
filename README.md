# Algorithmic Detection and Tracking of Moving Celestial Objects from Astronomical Data

### Academic Project 

**Current status:** Working, in development towards the Classical V1 release. The pipeline reads real SPHEREx images, detects and measures sources, links them across dates into candidate tracks, and fits their motion. A REST API, three PostgreSQL-backed workers and a React web app are built around it. See [what works today](#what-works-today) for what is ready and what is not.

An astronomical image-analysis system designed to identify and track potential moving celestial objects across multiple observations.

---

## What Works Today

| Area | State |
| --- | --- |
| Reading SPHEREx Level 2 FITS images: quality flags, variance, sky positions, times, local wavelength | Working |
| Source detection, with positions and brightness from PSF fitting | Working |
| Linking detections across dates into candidate tracks, with a motion fit and review flags | Working |
| Aperture and forced photometry in µJy, spectra, light curves, variability test | Working; measurement jobs store aperture and forced photometry, while passband grouping and the variability test are library code |
| Difference imaging | Working; runs only for image pairs that pass every quality gate |
| Ingest worker: download a product from IRSA by its URL, verify it and index it | Working |
| Comparison worker: run tracking and difference imaging as a queued job | Working when run by hand; the deployed app cannot start these jobs yet |
| Measurement worker: measure a source, position or track in every image and store the result | Working when run by hand; the deployed app cannot start these jobs yet |
| REST API: observations, sources, tracks, reviews, provenance, job status, ingest | Working; comparison and measurement submissions still answer 503 in the deployed app |
| Web app: observation search on a sky map, candidate track view, spectrum and light-curve view | Working; no image comparison viewer yet, and the spectrum and light-curve view needs stored measurements |

**Evidence so far**

- **Detection:** in the [injection study](docs/research/task-20-initial-detection.md) on four real frames, the threshold used by comparison jobs (signal-to-noise 8) recovered 99% of isolated sources injected at signal-to-noise 10, and 98% of those with a close companion. At signal-to-noise 6 it recovers only about 9%, so faint sources are missed.
- **Motion:** two real images of the asteroid Ophelia give 23.30 arcsec per hour, against 23.28 from the MOST ephemeris. The track was [seeded from the known position](docs/research/task-36-release-validation.md), so this checks the measurement, not a blind search.
- **Difference imaging:** one real pair of M101 images, 8 hours apart, [passes every gate](docs/research/task-36-release-validation.md); the other pairs checked are refused with a reason.

How often the tracks found in a real field are true moving objects has not been measured yet. Methods and limits are in the [whitepaper](docs/research/classical-v1-whitepaper.md).

---

## Problem Statement

Astronomical images can contain stationary stars, moving celestial objects, background noise, and image artifacts. Inspecting each image independently makes it difficult to determine whether a source has genuinely moved between observations or whether an apparent change is caused by noise, image alignment, or measurement error.

This project aims to develop an algorithmic pipeline that analyses multiple suitable observations of the same or comparable region of the sky, detects sources in each observation, matches detections across observations, and identifies candidates whose apparent positions change over time.

**Core question:** How can repeated astronomical observations be analysed to identify and track potential moving celestial objects while reducing false detections caused by stationary sources, noise, and image artifacts?

---

## Project Objectives

- Read astronomical images stored in FITS format and inspect their metadata.
- Discover and retrieve suitable astronomical observations from supported archive services.
- Detect sources and estimate their positions in each image.
- Handle astronomical coordinate information and align images onto a common coordinate grid when necessary.
- Match detections across observations.
- Identify potential moving objects and estimate their apparent trajectories when sufficient observations are available.
- Provide interactive visualizations that help users inspect astronomical images, detections, and candidate tracks.
- Present the processing results in a web-based interface.

---

## Data Source and Background

The project works with public Level 2 images from NASA's SPHEREx mission. Every pair of images is checked for its suitability before it is compared.

FITS (Flexible Image Transport System) is a standard astronomical file format used to store image data and associated metadata. Metadata such as coordinate information, observation identifiers, and timestamps—where available—is important when comparing images and estimating apparent motion.

- **Astronomical data context:** NASA SPHEREx
- **Primary data format:** FITS
- **Archive resource:** [NASA/IPAC Infrared Science Archive (IRSA)](https://irsa.ipac.caltech.edu/)

---

## How It Works

1. **Ingest** — Download a product from IRSA by its URL, check it, and store its metadata, checksum and sky footprint.
2. **Check suitability** — Decide separately whether a pair can be browsed, tracked, measured or differenced, with a reason for each refusal.
3. **Preprocess** — Mask unusable pixels and subtract the sky background.
4. **Detect and measure** — Find sources above a signal-to-noise threshold, then fit each one for its position and brightness.
5. **Link across dates** — Set stationary sources aside and join the rest into candidate tracks with a constant-motion fit.
6. **Difference, where allowed** — Align the images, match their star shapes and brightness, subtract, and keep the significant changes. If any gate fails, step 5 stands on its own and the reason is recorded.
7. **Record** — Save the results with a manifest of input hashes, parameters and code version.
8. **Review** — Inspect candidate tracks, and accept or reject them through the API.

---

## Technology Stack

> **Status:** Finalised for Version 1. The reasons behind the main choices are in the [Classical V1 decisions](docs/architecture/v1-decisions.md).
>
> **Machine learning is excluded from Version 1.** No ML frameworks, model directories, or training pipelines will be introduced in the current scope.
>
> **TypeScript is not used in this project.** The frontend is written in JavaScript (ES6+).

### Scientific Processing

| Technology | Version | Purpose | Status |
| --- | --- | --- | --- |
| Python | 3.12 | Primary language for scientific processing and backend development | Pinned in `.python-version` |
| Astropy | — | FITS file reading, astronomical metadata, WCS coordinate handling | In use |
| NumPy | — | Multidimensional numerical array operations on image data | In use |
| SciPy | — | Pixel grouping, filtering and statistics | In use |
| Photutils | — | Star finding, PSF fitting and centroids | In use |

OpenCV, Matplotlib and Reproject are not used: SciPy groups the pixels, the web app draws its own plots, and image alignment has its own bilinear resampling.

### Backend

| Technology | Purpose | Status |
| --- | --- | --- |
| FastAPI | REST API for observations, jobs, sources, tracks and reviews | In use |
| Pydantic | Request and response schema validation | In use |
| Uvicorn | ASGI server for FastAPI | In use |
| asyncpg | PostgreSQL access from the API and the workers | In use |
| Docker Compose | Runs the database, the API with the web app, and the ingest worker | In use |

### Frontend

| Technology | Purpose | Status |
| --- | --- | --- |
| React.js | Component-based user interface framework | In use |
| JavaScript (ES6+) | Frontend application language *(TypeScript is not used)* | In use |
| Vite | Development server and production bundler | In use |
| CSS3 | Styling and responsive layouts | In use |
| Fetch API | HTTP communication with the FastAPI backend | In use |
| Aladin Lite | Interactive sky visualisation *(future evaluation — not part of V1 scope)* | Future |

### Database

| Technology | Purpose | Status |
| --- | --- | --- |
| PostgreSQL 17 | Stores observations, detections, tracks, measurements and reviews, and serves as the job queue | In use: 14 tables, schema v2.2 |

Schema changes are versioned SQL files, tested in CI for upgrade and rollback. SQLAlchemy, Alembic, Celery and Redis are not part of V1.

### Archive Access

Products are downloaded over HTTPS from IRSA by their exact URL, with size limits, retries and a stored SHA-256. Searching the archive from the app is not built; PyVO or Astroquery may be used for that later.

### Testing

| Technology | Scope | Status |
| --- | --- | --- |
| Pytest | More than 500 tests of the science code, API, workers and database, including real SPHEREx images | In use |
| HTTPX | Calls the API in tests and the demo script | In use |
| Vitest | Frontend unit tests | Planned |
| React Testing Library | React component testing | Planned |

### Version Control

| Technology | Purpose |
| --- | --- |
| Git | Source-code change tracking |
| GitHub | Repository hosting and team collaboration |

### Why This Stack?

Astropy, NumPy, SciPy and Photutils cover the classical scientific processing. FastAPI validates every request and documents the API. React with Vite gives a small, component-based web interface. PostgreSQL holds both the results and the job queue, so there is one service to run and back up.

---

## Outputs

- Detected sources in each observation, with position, brightness and uncertainties.
- Candidate moving objects, with their motion, fit quality and review flags.
- Difference images and their significant changes, for pairs that pass every gate.
- Spectra and light curves with units and gaps, stored by measurement jobs. Upper limits can be computed but are not stored yet.
- A manifest for each comparison and measurement run, tracing its results to input files, parameters and code.

---

## Scope and Limitations

- The project focuses on algorithmic image analysis and tracking; machine learning is not a required component of the current AP scope.
- Tracking quality depends on the suitability of the observations and the availability of reliable metadata and timestamps.
- Noise, artifacts, overlapping sources, and imperfect image alignment can cause missed detections or false positives.
- A candidate identified by the system is not automatically a confirmed celestial object and may require further validation.
- Release thresholds are fixed in the [Classical V1 decisions](docs/architecture/v1-decisions.md). The release itself has not been signed off.

---

## Project Structure

```text
spherex-explorer/
├── apps/web/                         React web app: sky map, track view, source measurements
├── services/api/                     FastAPI service and its PostgreSQL adapters
├── workers/reduction/                Science package and the ingest, comparison and measurement workers
├── docs/
│   ├── architecture/                 Project layout and V1 decisions
│   ├── database/                     SQL schema (v1 to v2.2), ER design and schema tests
│   └── research/                     Findings and validation record for each task
├── scripts/                          Validation studies, benchmark and demo
├── tests/                            Python tests and shared synthetic fixtures
├── infra/                            Database set-up for Docker Compose
├── data/                             Ignored local data, with directory markers
├── packages/contracts/               Shared contracts placeholder
├── Dockerfile, docker-compose.yml    Database, API with web app, and ingest worker
├── .github/workflows/ci.yml          Python, frontend, and database checks
├── pyproject.toml, uv.lock           Python project and locked dependencies
└── .python-version                   Python version used by the project
```

See the [API and worker guide](services/api/README.md), the
[database schema documentation](docs/database/README.md) and the
[architecture guide](docs/architecture/project-structure.md).

## Development Checks

Run the Python checks from the repository root with Python 3.12 and uv available:

```bash
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

For the frontend, use the Node version in `apps/web/.nvmrc`:

```bash
cd apps/web
npm ci
npm run lint
npm run format:check
npm run build
```

Tests that need PostgreSQL or real SPHEREx images are skipped unless their
environment variables are set. CI runs the schema tests on PostgreSQL 17. Follow the
[database instructions](docs/database/README.md) to run them locally.

---

## Development Team

| Developer | Role |
| --- | --- |
| Sainy | Co-developer |
| Luvya | Co-developer |

**Repository:** [github.com/luvyarana/spherex-explorer](https://github.com/luvyarana/spherex-explorer)

---

## Academic Project Note

This project investigates an algorithmic approach to detecting and tracking potential moving objects in astronomical image data. Known limits are recorded with each finding in [docs/research](docs/research/).

- **Status:** In development — science pipeline, API and web app working; V1 release not yet signed off
- **Project type:** Academic Project (AP)
- **Scientific processing:** Python 3.12 (classical algorithms only; no machine learning in V1)
- **Web application:** React.js / JavaScript / FastAPI
