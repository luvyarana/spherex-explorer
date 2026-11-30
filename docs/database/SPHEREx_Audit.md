# SPHEREx Explorer — Final Audit

Scope: `SPHEREx_ER.mmd`, `SPHEREx_ER_Diagram.svg`, `schema.sql`, `SPHEREx_ER_Design.md`. Companion test files: `test_schema.sql`, `check_consistency.py`. *(Note: `SPHEREx_ER_Diagram.png` is not part of the seven supplied files; the vector `SPHEREx_ER_Diagram.svg` is the authoritative visual asset).*

## 1. Normalization decisions made

| Decision | Reason |
|---|---|
| `DETECTION` stores pixel coordinates only; `ra/dec` computed via WCS | `(observation_id, x, y) → (ra, dec)`: storing them gives a partial dependency on the alternate key (2NF) and a non-superkey determinant (3NF) |
| `significance` not stored; view `detection_significance` | `significance = flux / flux_uncertainty` (assumption A5) is a transitive dependency |
| `input_order` unique per `(job_id, …)`, never global | A global constraint would assert the false FD `input_order → job_id, observation_id` |
| No `is_reference` column | Equals `input_order = 1`; redundant |
| `artifact_type`, `status`, `candidate_status`, `classification` as CHECK-constrained text, no lookup tables | No attributes depend on them; a lookup table would add a join and no information |
| `parameters` kept as opaque JSONB | Not relationally modelled; explicitly **not** claimed normalized |
| DETECTION → COMPARISON_INPUT by composite FK `(job_id, observation_id)` | Guarantees a detection only references an observation that was really an input of that job |
| Detection ↔ track is many-to-many (no uniqueness on `detection_id`) | Competing hypotheses may share a detection |
| Track motion stored as nullable estimates | Fit results needing external WCS data; cross-table staleness is documented, not denied |
| `fits_uri` not unique; `archive_id` unique under assumption A2 | A path is not an archive guarantee |
| Footprint: `UNIQUE(observation_id)` and built-in `polygon` | One image = one region; no extension required |

## 2. Problems corrected

- Derived `significance` and `ra/dec` excluded from DETECTION (above).
- Prevented a global `input_order` uniqueness.
- Added optional `PROCESSING_ARTIFACT.observation_id` (composite FK, nullable) so per-input outputs are traceable in multi-target jobs.
- Removed a would-be job↔detection relationship line (redundant with the composite FK).
- Stated the diagram's drawn minimum cardinalities separately from what SQL enforces (job → inputs, track → members).
- Avoided hidden FDs (`artifact_type → mime_type`, `match_distance → match_score`) by not adding those columns, and recorded the condition under which they would break 3NF.
- Fixed test suite defects: replaced dummy `SELECT 1` queries in Test 21 and Test 42 with actual active DDL/DML assertions, and added an explicit `DO` block raising an exception on any test failure to ensure `psql` exits with a non-zero exit code.
- Modernized `check_consistency.py`: removed hardcoded sandbox socket paths (`/home/claude/pgtest_sock`), added Unique Constraint (UK) catalog checking, added safe path resolution, and introduced static offline parsing against `schema.sql`.

## 3. Remaining assumptions

A1 (one product ↔ one coarse band), A2 (`archive_id` unique), A3 (immutable WCS), A4 (native-grid pixels), A5 (S/N definition), A6 (opaque JSON), A7 (stored motion), A8, A9 — see Design §2. **A1 and A2 are unverified against IRSA.**

## 4. Tests performed (and what they actually show)

| Test | Result |
|---|---|
| `schema.sql` loaded with `ON_ERROR_STOP` into a scratch **PostgreSQL 16.15** server | Passed: all 9 tables, indexes and the view created, committed |
| 40 structural tests in `test_schema.sql` (valid inserts accepted; invalid inserts rejected; non-zero exit on failure) | **40 / 40 passed** (verified with active DML assertions) |
| Mermaid ↔ live DB catalog / static DDL check (`check_consistency.py`): same 9 tables, 46 columns, same order, same types, PK, FK, and UK | Consistent (0 discrepancies) |
| `mmdc` (Mermaid CLI 11.16.0, system Chromium) rendered `.mmd` to SVG with no errors | Rendered |
| Visual inspection of the SVG: light background, readable text, no clipped entities, all 9 entities and 9 relationships present | Verified: 9 entities, 46 attributes, and 9 relationships present |

The 40 tests cover, among others: per-job vs. global `input_order`; duplicate observation in a job; composite-FK rejection of a detection or artifact for a non-input observation; nullable artifact scope; duplicate `archive_id` and `storage_uri`; a detection in two competing tracks; RESTRICT on deleting a track member or a used observation; CASCADE on track deletion; CHECK ranges; one footprint per observation; and two tests demonstrating that minimum cardinalities (≥ 2 inputs, ≥ 2 detections) are **not** enforced by SQL.

## 5. Tests NOT performed

- **Formal normalization is not machine-verified.** The FDs are declared by reasoning; no tool proved them. Structural tests show constraints behave as designed; they do not prove 2NF/3NF.
- No check of assumptions A1/A2 against IRSA documentation or real SPHEREx FITS headers; WCS extraction code was not run on real files.
- Not run on PostgreSQL versions other than 16 (syntax needs 12+ for identity columns and jsonb checks; 12–15 untested).
- The Mermaid **relationship cardinalities** were checked by reading, not by script (the script checks tables, columns, types, PK, FK, and UK).
- No load, index-performance or concurrency testing; no data-volume estimate.
- Triggers for application rules (≥ 2 members, one detection per observation per track) were not implemented or tested.
- Mermaid rendering in other renderers (e.g. GitHub, mermaid.live) was not tested.


## 6. Known limitations

See Design §12. Key ones: conditional 3NF claim; planar polygon footprints; float-equality duplicate guard; stored track motion goes stale if membership changes; flux units not stored; the `k` factor lives inside opaque JSON.

## 7. Minimum schema for the first student-level implementation

**Phase 1 (six tables):** SPECTRAL_BAND, OBSERVATION, COMPARISON_JOB, COMPARISON_INPUT, PROCESSING_ARTIFACT, DETECTION. This already supports: ingest → job → difference image → stored detections → UI, with sky positions computed via WCS.

**Phase 2 (tracks):** CANDIDATE_TRACK, TRACK_DETECTION. Start with `track_id`, `candidate_status`, `classification` and the link table with only `(track_id, detection_id)`; add motion columns, `match_distance` and `match_score` when a fitting algorithm exists (this also removes the stale-estimate concern).

**Phase 3 (optional):** SPATIAL_FOOTPRINT, only when the UI needs sky-coverage search.

The final `schema.sql` contains all nine tables so the design can be defended as a whole; Phase 1/2/3 is an implementation order, not a different design.
