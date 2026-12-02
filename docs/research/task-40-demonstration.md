# Task 40 — Reproducible SPHEREx Explorer Classical V1 Demonstration

> **Release Status:** **Blocked / Partial Demonstration.** The ingest HTTP-to-worker workflow and independent scientific modules are executable and verified against PostgreSQL 17 (`v2.2`), while full end-to-end release demonstration remains blocked on **A25** (comparison/measurement worker pipeline), **Task 35** (API integration testing), **Task 39** (final documentation), **A28** (staging recovery), and unmerged PRs `#27`, `#32`, `#29`, `#30`, `#31`, `#36`.

---

## 1. Base Revision & Branch Relationship

- **Demonstration branch:** `feat/task-40-demo`
- **Base revision:** `d050a10` (`feat/task-31-postgres-worker`, stacked on `feat/task-30-api` `12d3637`)
- **Database schema:** PostgreSQL `17.11`, schema `v2.2` (`schema.sql` → `schema_v2_additions.sql` → `schema_v21_additions.sql` → `schema_v22_additions.sql`)
- **Note:** `main` (`e761285`, after PR `#33` merge) does not yet contain Task 30 (`PR #27`) or Task 31 (`PR #32`), so `feat/task-40-demo` is branched from `feat/task-31-postgres-worker` to exercise the real integrated API + worker stack without merging open PRs.

---

## 2. Dataset Manifest

Manifest file: `docs/research/data/task-40-demo-manifest.json` (verified local cache of IRSA DR1 Level 2 FITS products; network download is replaced with verified cache copy).

| Archive ID | Filename | Size (bytes) | Detector | Observation Time (UTC) | SHA-256 |
| --- | --- | ---: | ---: | --- | --- |
| `2025W31_1A_0538_4` | `level2_2025W31_1A_0538_4D2_spx_l2b-v27-2026-222.fits` | 65,191,680 | 2 | `2025-07-30T21:08:21.946` | `13989edb5d549bbceb85f5b88aa2082ee7039e3ae856586170f91fb69095e840` |
| `2025W31_2A_0552_1` | `level2_2025W31_2A_0552_1D2_spx_l2b-v27-2026-225.fits` | 65,113,920 | 2 | `2025-08-03T06:28:00.796` | `42583d0efe95e50e62e305eabc9c99c2f6abedb7dde5b389274a5de7104a6916` |

---

## 3. Environment Setup & Execution Commands

### Prerequisites

1. Python `3.12` environment with dependencies from `pyproject.toml` plus `fastapi`, `uvicorn`, `httpx`, and `asyncpg`.
2. Disposable PostgreSQL `13+` (`17.11` used here) initialized with schema `v2.2`:
   ```sh
   psql -X -v ON_ERROR_STOP=1 \
     -f docs/database/schema.sql \
     -f docs/database/schema_v2_additions.sql \
     -f docs/database/schema_v21_additions.sql \
     -f docs/database/schema_v22_additions.sql
   ```
3. Local cached Ophelia DR1 FITS files in `<OPHELIA_DIR>`.

### Run the Reproducible Demonstration

```sh
SPHEREX_TEST_DATABASE_URL="postgresql://<user>@localhost:<port>/<db>" \
PYTHONPATH=workers/reduction:. python -m scripts.run_classical_v1_demo \
  --data-dir data/raw/ophelia \
  --output docs/research/data/task-40-demo-execution.json
```

*(The script starts an ephemeral `uvicorn` FastAPI server on `127.0.0.1`, uses an ephemeral per-run bearer token that is never logged or persisted, executes the HTTP + worker workflow, runs the A1 suitability & direct-detection demonstration, writes sanitized JSON output, and cleans up temporary DB rows unless `--keep-rows` is passed.)*

---

## 4. Sanitized Execution Walkthrough & Recorded UUIDs

Recorded output: `docs/research/data/task-40-demo-execution.json` (`fits_source: "verified_local_cache"`):

1. `GET /v1/health` → `200 OK`: `{"status": "ready", "components": {"postgresql": "ready", "worker": "ready"}}`
2. `POST /v1/observations/ingest` (authorized) → `202 Accepted`, `job_id`: `3b522496-cc2b-42ae-be33-55db907c0e4a`
3. `GET /v1/jobs/3b522496-cc2b-42ae-be33-55db907c0e4a` → `state: "queued"`
4. `ingest_worker.run_once(...)` claims and persists the cached Ophelia FITS exposure and spherical footprint.
5. `GET /v1/jobs/3b522496-cc2b-42ae-be33-55db907c0e4a` → `state: "succeeded"`, `output_observation_ids`: `["9e987918-bdba-4adf-ab76-37aa44c943bf"]`
6. `GET /v1/observations?band=D2` → returns observation `9e987918-bdba-4adf-ab76-37aa44c943bf` (`band: "D2"`, `capabilities: ["direct_detection"]`, `ra_center_deg: 38.5828...`, `dec_center_deg: 11.7791...`)
7. `GET /v1/provenance/3b522496-cc2b-42ae-be33-55db907c0e4a` → returns input SHA-256 `13989edb5d549bbceb85f5b88aa2082ee7039e3ae856586170f91fb69095e840`
8. Repeat `POST /v1/observations/ingest` → `job_id`: `e5cd90ae-36f2-4567-9bb3-871be735a1cb` → worker succeeds and returns the **identical** `observation_uuid` (`9e987918-bdba-4adf-ab76-37aa44c943bf`), confirming idempotency.
9. `POST /v1/comparisons` → `503 Service Unavailable` (`SUBMISSION_UNAVAILABLE`, expected because **A25** is not yet implemented).
10. **Scientific workflow on the Ophelia pair:**
    - A1 suitability (`assess_pair`): `a1_difference_allowed: false`, `a1_reasons: ["passband_mismatch"]`, `a1_fallback_capability: "direct_tracking"`, `difference_significance_enabled: false`.
    - Direct source detection (`threshold=5.0`): `24,304` peaks (`2025W31_1A_0538_4`) and `26,077` peaks (`2025W31_2A_0552_1`).
    - Prediction-seeded 2-epoch motion (`scripts.validate_ophelia_direct_track`): `23.3025 arcsec/hr` (`provisional: true`, `dof: 0` — not an independent discovery or confirmed orbit).

---

## 5. Frontend Verification Status

| Frontend Module | PR / Branch | Current Verification Scope |
| --- | --- | --- |
| Sky Map (`ObservationSearch`) | PR `#28` (`feat/task-32-sky-map`) | Browser + PostgreSQL integration check recorded |
| Candidate Track View (`TrackView`) | PR `#29` (`feat/task-34-track-view`) | Browser **fixture** verification only; persisted track integration pending |
| Source Explorer (`SourceExplorer`) | PR `#30` (`feat/a8-source-explorer`) | Browser **fixture** verification & CSV export; persisted source integration pending |

---

## 6. Release Dependency & Review Checklist

| Dependency | Status | Owner Review Status |
| --- | --- | --- |
| **Task 30** — FastAPI Backend | Open PR `#27` | Pending review |
| **Task 31** — PostgreSQL Worker | Open PR `#32` | `CHANGES_REQUESTED` |
| **Task 36** — Scientific Release Validation | **Merged** (`PR #33` → `e761285`) | Approved by `@luvyarana` |
| **Task 37** — Performance & Stress Testing | Open PR `#36` | Pending review |
| **Task 38** — Technical Whitepaper | Open PR `#31` | Pending review |
| **A25** — Classical Worker Pipeline (`comparison`/`measurement`) | **Not implemented** (Blocker) | — |
| **Task 35** — API Integration Testing | **Not implemented** (Blocker) | — |
| **Task 39** — Final Documentation | **Not implemented** (Blocker) | — |
| **A28** — Staging Recovery | **Not implemented** (Blocker) | — |

Final Task 40 release approval requires both project owners' (`Sainy` and `Luvya`) review after the blockers above are resolved.

---

## 7. Troubleshooting & Scientific Limitations

- **Troubleshooting:**
  - `Missing cached FITS file`: verify `--data-dir` contains both Ophelia DR1 files matching the SHA-256 digests in `task-40-demo-manifest.json`.
  - `Set SPHEREX_TEST_DATABASE_URL`: ensure the target PostgreSQL database has schema `v2.2` applied and accepts connections without interactive password prompts.
- **Scientific Limitations:**
  - Ophelia two-epoch tracking is prediction-seeded (`0` degrees of freedom) and remains provisional.
  - Difference-image significance is disabled on `passband_mismatch` and whenever alignment or PSF matching gates fail.
  - `comparison` and `measurement` worker jobs are not executable until **A25** is implemented.
