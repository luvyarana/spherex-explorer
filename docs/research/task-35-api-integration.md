# Task 35: API integration tests

**Acceptance criterion:** validate OpenAPI requests and responses, database
integration, all job states, auth, invalid inputs, end-to-end submissions,
retries and API compatibility.

Recorded on 2 January 2027. All tests below pass on PostgreSQL 17 with schema
v2.2.

## What is checked, and where

| Criterion | Test | What it shows |
| --- | --- | --- |
| OpenAPI and compatibility | `test_api_appendix_a.py` | the `/v1` routes are exactly plan Appendix A; each documents its success and refusal codes; the fields the plan names are there |
| Database integration | `test_api_postgres_integration.py` | every route reads and writes the real schema through the deployed wiring |
| Job states | same file | queued, running, retrying, succeeded, rejected and failed; only a succeeded job lists outputs |
| Auth | same file | 401 on every write route for missing, wrong or borrowed credentials; 403 for a track outside a reviewer's grant |
| Invalid inputs | same file, `test_api_contracts.py` | 422 with nothing written; 409 with a reason code for work that could never run; 429 on a full queue |
| End-to-end submissions | `test_pipeline_demo.py` | three images go from archive URL to a track and a light curve over HTTP, through all three workers |
| Retries | the three worker test files | transient faults are retried, at most three attempts |

Recovery from killed workers and database restarts is tracker task A27.

## Parts of Appendix A added here

- **Lineage links.** Each track epoch, spectrum sample, light curve point and
  residual has a `provenance_url`. A track has one per epoch, because its
  detections may come from different runs.
- **Result files.** `GET /v1/provenance/{run_id}` lists the run's artifacts with
  their type and SHA-256. It never shows where the server stores them.
- **Track products.** `GET /v1/tracks/{track_id}` returns the `spectrum` and
  `light_curve` of measurements that followed the track, in the same fields as
  a fixed source, and `residuals`: signed difference-image evidence at the
  track's detections. A residual is never one of the track's epochs.

## Limits

- The files themselves cannot be downloaded yet; image previews are task A6.
- `alternatives` on a track epoch stays empty, and only the diagonal of the
  rate covariance is given: the schema stores neither.
- `stage` on a job stays empty.
- The residual test stores its residual directly. The fixture with a moving
  source is too small for difference mode, and the fixture that passes the
  difference gates is tested separately, in `test_comparison_worker_integration.py`.
- CI runs the tests in `test_api_postgres_integration.py`, but still skips the
  database tests of the comparison and measurement workers, the production
  wiring and the pipeline demo. They were run locally.
