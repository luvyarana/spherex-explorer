# Task 29: database integration

**Acceptance criterion:** verify the current ER model and opaque API ID round
trips. Keep residuals, detections, track membership and calibrated
measurements distinct. Resolve each export to immutable input hashes.

**Code:** `workers/reduction/spherex_reduction/api_store.py`.
**Tests:** `tests/test_api_store.py`, 13 tests (one against PostgreSQL).

## The current ER model

CI checks `SPHEREx_ER_v2.mmd` against a live database upgraded to v2.2 on
every push: 14 tables, 136 columns, and every key, with 0 differences. The
v1 diagram is checked against v1 the same way.

## Opaque IDs

The API sees only `public_id` UUIDs (decision 4).
- **Lookups:** `resolve(kind, public_id)` and `public_id_of(kind, id)` work
  for the eight API kinds: observation, job, artifact, detection, track,
  review, source and measurement.
- **Refused before any query:** integers, row numbers, braces or URN forms,
  and any other kind, including residuals and link tables.
- **One kind per ID:** a UUID resolves only as its own kind.

## Distinct kinds

| Kind | Table | API |
| --- | --- | --- |
| Residual evidence | `difference_residual` | Not exported on its own; reached through its artifact |
| Epoch detections | `detection` | `detection` |
| Track membership | `track_detection` | Through `track` |
| Calibrated measurements | `source_measurement` | `measurement` |

## Export provenance

`export_inputs(kind, public_id)` returns the input observations of any
exported record, each with its `archive_id` and SHA-256:
- a job's or artifact's inputs;
- a detection's job inputs;
- a track's or review's detections' job inputs;
- a source's or measurement's job inputs.

If any input has no SHA-256, the export is refused (`NotResolvable`), naming
the input. Every export therefore names immutable files.

## Results

Against PostgreSQL 17.11 on v2.2, with one scene holding two observations, a
comparison with two detections, a track with a review, a difference artifact
with residual evidence, and a measured source:

| Check | Result |
| --- | --- |
| All 8 kinds round-trip | Yes |
| A public ID resolving as another kind | Never (56 cross-checks) |
| Every export names both inputs' hashes | Yes, for all 7 derived kinds |
| Residual linked only through its artifact, to its detection | Yes |
| One input's hash removed | Export refused, naming that input |

The unit tests run in CI. The PostgreSQL test runs with
`SPHEREX_TEST_DATABASE_URL` and `asyncpg`, like A2's.
