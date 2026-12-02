# Task 37 — Classical V1 Performance and Stress Benchmark Report

## Dependency Status

This benchmark exercises the verified Task 30 (`12d3637`) API adapters, Task 31 (`d050a10`) PostgreSQL ingest worker, and Task 36 (`b0767c0`) scientific pipeline on branch `feat/task-37-performance`. **Task 35** (full API integration suite), **Task 36** (release validation), and **A27** (API database and recovery testing) remain open for final release acceptance. `comparison` and `measurement` worker execution belongs to **A25** and is not yet implemented, so worker benchmarks cover `ingest` jobs only.

## Benchmark Environment

| Property | Value |
| --- | --- |
| OS / Architecture | `macOS-27.2.1-arm64-arm-64bit` (`arm64`, 10 CPUs, 16.0 GB RAM) |
| Python | 3.12.16 |
| PostgreSQL | 17.11 (Homebrew, disposable schema `v2.2` test cluster) |
| Base Git revision | `d050a10` |
| Combined benchmark process peak RSS | `532.34 MiB` (`ru_maxrss` bytes / 1024² on macOS; excludes PostgreSQL server process) |
| Machine-readable results | `docs/research/data/task-37-benchmark-results.json` |

## Methodology & Scope

- **API transport:** In-process ASGI `TestClient` (`concurrency = 1`, `repetitions = 1`, 50 requests/endpoint), using a per-query `asyncpg.connect` shim (`_PoolAdapter`). Production `asyncpg.Pool` will remove per-request connection handshake overhead.
- **Worker concurrency:** Single Python process running `1` or `3` `asyncio` coroutines with separate `asyncpg` connections (`FOR UPDATE SKIP LOCKED`), using a cached synthetic `3x5` FITS payload (`8,640` bytes, SHA-256 `0767050a...7b1f377`). **Network IRSA download time is excluded.**
- **Unique vs. repeated ingestion:** Benchmarked separately: 12 unique `archive_id`s (full `observation` + `spatial_footprint` + `comparison_input` writes) vs. 12 repeated jobs for one shared `archive_id` (idempotent reuse under `pg_advisory_xact_lock`).
- **Memory measurement:** `ru_maxrss` (`532.34 MiB`) is the single combined benchmark Python process high-water mark and **not** total application memory (PostgreSQL runs in a separate OS process). Per-stage Python heap peaks were isolated with `tracemalloc`: API `1.66 MiB`, Worker `0.88 MiB`, Science `357.63 MiB`.

## Reproduction

```sh
SPHEREX_TEST_DATABASE_URL="postgresql://spherex@localhost:55432/spherex_test" \
PYTHONPATH=workers/reduction:. python -m scripts.benchmark_classical_v1 \
  --api-requests 50 --worker-jobs 12 \
  --fits data/raw/ophelia/level2_2025W31_1A_0538_4D2_spx_l2b-v27-2026-222.fits \
  --output docs/research/data/task-37-benchmark-results.json
```

## API Endpoint Performance (50 requests each, warm local DB)

| Endpoint | Succeeded / Total | Error rate | Median (ms) | p95 (ms) | p99 (ms) | Throughput (req/s) | Avg Req / Resp (B) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `GET /v1/health` | 50 / 50 | 0.0% | 5.375 | 5.937 | 24.395 | 173.90 | 0 / 71 |
| `POST /v1/observations/ingest` | 50 / 50 | 0.0% | 5.817 | 6.194 | 7.975 | 168.90 | 121 / 127 |
| `GET /v1/observations` | 50 / 50 | 0.0% | 9.779 | 10.508 | 18.113 | 100.22 | 0 / 311 |
| `GET /v1/sources` | 50 / 50 | 0.0% | 8.437 | 9.414 | 11.511 | 115.35 | 0 / 117 |
| `GET /v1/jobs/{job_id}` | 50 / 50 | 0.0% | 8.652 | 9.944 | 10.169 | 112.55 | 0 / 192 |
| `GET /v1/candidates` | 50 / 50 | 0.0% | 9.862 | 10.556 | 13.024 | 100.49 | 0 / 188 |
| `GET /v1/tracks/{track_id}` | 50 / 50 | 0.0% | 9.465 | 10.332 | 11.823 | 104.56 | 0 / 407 |
| `GET /v1/sources/{id}/spectrum` | 50 / 50 | 0.0% | 9.140 | 9.920 | 25.279 | 105.02 | 0 / 335 |
| `GET /v1/sources/{id}/lightcurve` | 50 / 50 | 0.0% | 9.188 | 10.744 | 15.163 | 106.57 | 0 / 477 |
| `GET /v1/provenance/{run_id}` | 50 / 50 | 0.0% | 9.267 | 9.926 | 12.542 | 106.43 | 0 / 249 |

## Worker Queue Lag, Runtime & Throughput (12 queued jobs, cached FITS)

| Workload | Workers | Succeeded | Claims | Elapsed (s) | Throughput (jobs/s) | Queue Lag min/med/p95/max (ms) | Proc Runtime min/med/p95/max (ms) | E2E min/med/p95/max (ms) |
| --- | ---: | ---: | --- | ---: | ---: | --- | --- | ---: |
| Unique cached | 1 | 12 / 12 | `[12]` | 0.1548 | 77.54 | 6.06 / 81.22 / 134.17 / 146.27 | 11.41 / 11.62 / 12.58 / 19.63 | 25.68 / 92.86 / 146.01 / 157.71 |
| Unique cached | 3 | 12 / 12 | `[4, 4, 4]` | 0.1415 | 84.83 | 10.02 / 67.00 / 116.38 / 116.49 | 31.63 / 32.65 / 39.62 / 40.20 | 49.57 / 99.64 / 148.12 / 148.21 |
| Repeated idempotent | 3 | 12 / 12 | `[4, 4, 4]` | 0.0448 | 267.79 | 11.31 / 38.33 / 47.31 / 49.59 | 2.88 / 6.27 / 23.24 / 25.90 | 31.74 / 43.79 / 52.08 / 52.47 |

*Comparison with earlier uninstrumented run:* The earlier run (`218.35` / `281.94 jobs/s`, API p95 `4.042–8.211 ms`) did not isolate `tracemalloc` heap tracking or separate unique vs. repeated ingestion. With `tracemalloc` active during the API/worker stages, API p95 is `5.937–10.744 ms` and unique cached ingest is `77.54–84.83 jobs/s` while idempotent reuse is `267.79 jobs/s`.

## Scientific Processing Performance (Real Ophelia DR1 `2040 x 2040`)

- **File:** `level2_2025W31_1A_0538_4D2_spx_l2b-v27-2026-222.fits` (`65,191,680` bytes, `OBSID = 2025W31_1A_0538_4`, SHA-256 `13989edb5d549bbceb85f5b88aa2082ee7039e3ae856586170f91fb69095e840`)
- **Stage timings (with `tracemalloc` active):** `read_observation` `0.2031 s`, `preprocess_image` `0.1180 s`, `detect_sources(threshold=5.0)` `2.2460 s` (`24,304` peaks), Python heap peak `357.63 MiB`. *(Without `tracemalloc` overhead in the prior run: `0.0508 s`, `0.1108 s`, `0.3232 s`.)*

## Provisional Targets for Owner Review

Performance acceptance targets remain provisional until agreed by both project owners:
- API read & ingest `POST` p95 < `50 ms` (with connection pooling)
- Full-frame `2040 x 2040` direct detection < `1.0 s/frame` (without profiler overhead)
- Worker Python heap peak < `1.5 GiB` per process
