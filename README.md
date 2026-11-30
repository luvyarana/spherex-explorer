# Algorithmic Detection and Tracking of Moving Celestial Objects from Astronomical Data

### Academic Project (AP)

**Current status:** The repository contains the initial folder structure, an unpinned Python dependency list, and a minimal backend health endpoint. The frontend, database models and migrations, scientific pipeline, and tests are planned.

An astronomical image-analysis system designed to identify and track potential moving celestial objects across multiple observations.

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

The project is intended to work with suitable publicly available astronomical observations, with NASA's SPHEREx mission as the current data context. The selected observations must be verified for their suitability for source detection and motion tracking.

FITS (Flexible Image Transport System) is a standard astronomical file format used to store image data and associated metadata. Metadata such as coordinate information, observation identifiers, and timestamps—where available—is important when comparing images and estimating apparent motion.

- **Astronomical data context:** NASA SPHEREx
- **Primary data format:** FITS
- **Archive resource:** [NASA/IPAC Infrared Science Archive (IRSA)](https://irsa.ipac.caltech.edu/)

---

## Proposed Workflow

1. **Discover and retrieve data** — Find suitable observations from supported astronomical archives and retrieve the relevant files.
2. **Load observations** — Read FITS image data and inspect the associated headers and metadata.
3. **Preprocess images** — Examine image quality and apply appropriate background or noise handling when required.
4. **Detect sources** — Identify potential astronomical sources and estimate their positions.
5. **Align observations** — Use coordinate metadata and reproject images onto a common grid when necessary for meaningful comparison.
6. **Match detections** — Associate detections that may represent the same source across different observations.
7. **Identify motion candidates** — Look for sources whose measured positions change across observations.
8. **Estimate trajectories** — Use positions and observation times, when available, to estimate apparent motion.
9. **Visualize and review** — Display astronomical images, detections, comparisons, and candidate tracks so results can be inspected.

The precise algorithms and processing steps will be finalized as the data and implementation are validated.

---

## Technology Stack

> **Status:** Finalised for Version 1. The tables describe the intended stack and its implementation status.
>
> **Machine learning is excluded from Version 1.** No ML frameworks, model directories, or training pipelines will be introduced in the current scope.
>
> **TypeScript is not used in this project.** The frontend is written in JavaScript (ES6+).

### Scientific Processing

| Technology | Version | Purpose | Status |
| --- | --- | --- | --- |
| Python | 3.12 | Primary language for scientific processing and backend development | Basic local Python setup verified |
| Astropy | — | FITS file reading, astronomical metadata, WCS coordinate handling | Planned |
| NumPy | — | Multidimensional numerical array operations on image data | Planned |
| SciPy | — | Numerical and statistical operations | Planned |
| Photutils | — | Astronomical source detection and aperture photometry | Planned |
| OpenCV | — | Image processing and object grouping | Planned |
| Matplotlib | — | Scientific visualisation and figure generation | Planned |
| Reproject | — | WCS-based image alignment across observation epochs *(conditional — applied only when scientifically appropriate)* | Planned |

### Backend

| Technology | Purpose | Status |
| --- | --- | --- |
| FastAPI | REST API framework — exposes endpoints between frontend and processing pipeline | Health endpoint stub |
| Pydantic | Request and response schema validation | Planned |
| Uvicorn | ASGI server for FastAPI | Planned |

### Frontend

| Technology | Purpose | Status |
| --- | --- | --- |
| React.js | Component-based user interface framework | Planned |
| JavaScript (ES6+) | Frontend application language *(TypeScript is not used)* | Planned |
| Vite | Development server and production bundler | Planned |
| CSS3 | Styling and responsive layouts | Planned |
| Fetch API | HTTP communication with the FastAPI backend | Planned |
| Aladin Lite | Interactive sky visualisation *(future evaluation — not part of V1 scope)* | Future |

### Database

| Technology | Purpose | Status |
| --- | --- | --- |
| PostgreSQL | Persistent storage for observations, detections, candidates, and processing jobs | Planned |
| SQLAlchemy | Python ORM and query layer | Planned |
| Alembic | Database schema migration management | Planned |

### Archive Access *(as needed)*

| Technology | Purpose | Status |
| --- | --- | --- |
| PyVO / Astroquery | Discovering and retrieving data from IRSA and other astronomical archives | Future — decision deferred until archive interface is tested |

### Testing

| Technology | Scope | Status |
| --- | --- | --- |
| Pytest | Backend and scientific module unit/integration tests | Planned |
| HTTPX | Async HTTP client for FastAPI endpoint testing | Planned |
| Vitest | Frontend unit tests | Planned |
| React Testing Library | React component testing | Planned |

### Version Control

| Technology | Purpose |
| --- | --- |
| Git | Source-code change tracking |
| GitHub | Repository hosting and team collaboration |

### Why This Stack?

Python 3.12 with Astropy, NumPy, SciPy, Photutils, and OpenCV provides a production-grade classical scientific processing foundation. FastAPI offers a modern, high-performance Python API layer. React.js with Vite gives a responsive, component-driven web interface without the overhead of TypeScript or a heavier framework. PostgreSQL with SQLAlchemy and Alembic provides structured, queryable storage for scientific results. Reproject is included conditionally; it will only be applied when image reprojection is scientifically validated for the selected observations.

---

## Expected Outputs

Depending on the selected observations and the final implementation, the system is intended to provide:

- Detected sources for each observation.
- Matches between sources in different observations.
- Candidate moving objects with measured positions.
- Estimated apparent trajectories for candidates with sufficient observations.
- Interactive astronomical image views and plots for inspecting detections and candidate tracks.
- Results that can be reviewed alongside the methods, data, and limitations used to produce them.

These are intended outputs, not claims of validated detection performance. Actual results and evaluation metrics should be reported after testing.

---

## Scope and Limitations

- The project focuses on algorithmic image analysis and tracking; machine learning is not a required component of the current AP scope.
- Tracking quality depends on the suitability of the observations and the availability of reliable metadata and timestamps.
- Noise, artifacts, overlapping sources, and imperfect image alignment can cause missed detections or false positives.
- A candidate identified by the system is not automatically a confirmed celestial object and may require further validation.
- The final algorithms, dataset selection, and evaluation criteria will depend on testing and the characteristics of the available data.

---

## Project Structure

```
spherex-explorer/
│
├── backend/              FastAPI REST API, database models, and processing orchestration
│   ├── app/
│   │   ├── api/          Route handlers (endpoints)
│   │   ├── core/         Application configuration and cross-cutting concerns
│   │   ├── models/       SQLAlchemy ORM models
│   │   ├── schemas/      Pydantic request/response schemas
│   │   ├── services/     Business logic and service layer
│   │   └── main.py       FastAPI application entry point
│   ├── tests/            Backend unit and integration tests
│   └── requirements.txt  Python dependencies
│
├── frontend/             React.js web application (not yet scaffolded)
│   ├── public/           Static assets
│   └── src/
│       ├── assets/       Images and icons
│       ├── components/   Reusable UI components
│       ├── pages/        Top-level page components
│       ├── services/     Fetch API client modules
│       ├── hooks/        Custom React hooks
│       └── styles/       Global CSS
│
├── scientific/           Independent Python scientific processing modules
│   ├── fits/             FITS reading and WCS handling
│   ├── preprocessing/    Background estimation and quality masking
│   ├── detection/        Source detection and photometry
│   ├── alignment/        Conditional WCS-based image reprojection
│   ├── tracking/         Cross-epoch source association and motion estimation
│   └── validation/       Scientific validation and reproducibility utilities
│
├── database/             Database documentation and Alembic migrations
│   └── migrations/       Auto-generated schema migration scripts
│
├── data/                 Local astronomical data (excluded from Git)
│   ├── raw/              Original FITS observations
│   ├── processed/        Pipeline outputs
│   └── samples/          Local samples for testing
│
├── docs/                 Technical and scientific documentation
│   ├── architecture/     System design and interface contracts
│   ├── research/         Scientific research notes and references
│   └── tasks/            Development tasks and milestones
│
├── scripts/              Development and data inspection utilities
├── tests/                Shared integration and end-to-end tests
│
├── .env.example          Environment variable template
└── README.md             This file
```

For detailed architecture documentation, see [`docs/architecture/project-structure.md`](docs/architecture/project-structure.md).

---

## Development Team

| Developer | Role |
| --- | --- |
| Sainy | Co-developer |
| Luvya | Co-developer |

**Repository:** [github.com/luvyarana/spherex-explorer](https://github.com/luvyarana/spherex-explorer)

---

## Academic Project Note

This project investigates an algorithmic approach to detecting and tracking potential moving objects in astronomical image data. The technology stack and workflow described here represent the current plan and will be refined as the implementation and experimental findings progress.

- **Status:** In development — project structure established
- **Project type:** Academic Project (AP)
- **Scientific processing:** Python 3.12 (classical algorithms only; no machine learning in V1)
- **Web application:** React.js / JavaScript / FastAPI
