# SPHEREx Explorer — ER Design (Strict 3NF under Declared Dependencies)

Files that must agree with this document: `SPHEREx_ER.mmd`, `SPHEREx_ER_Diagram.svg/.png`, `schema.sql` (sections 1–14, v1), and `SPHEREx_ER_v2.mmd`, `schema_v2_additions.sql` (section 15, v2).
The 3NF claim in this document is **conditional**: it holds under the functional dependencies (FDs) and assumptions declared in §2 and §8, not "universally".

---

## 1. Project scope

SPHEREx Explorer ingests SPHEREx image products from NASA/IPAC IRSA, reads them with Astropy, aligns them (WCS + reprojection), forms difference images `D = B − kA`, detects candidate sources, stores each detection, links detections into *hypothesised* tracks, and records job metadata and file references for a web UI.

The database stores: band definitions, archive data products, footprints, pipeline jobs and their ordered inputs, references to generated files, detections, candidate tracks and track membership. It does **not** store pixel arrays, users, authentication, queues or audit logs.

## 2. Design assumptions

| # | Assumption | Status |
|---|---|---|
| A1 | One `OBSERVATION` row = one **archive data product** (one FITS image file), not a telescope pointing/visit. One product is associated with **one coarse spectral band** (e.g. a detector's bandpass). Wavelength variation *across* a detector is a property of the FITS spectral WCS and is not modelled in the DB. If a product spans several bands, `band_id` must become a link table. | **Unverified** — check against current IRSA SPHEREx product documentation. |
| A2 | `archive_id` uniquely identifies a data product in IRSA. Declared `UNIQUE` on that basis. | **Unverified.** If false, drop `uq_observation_archive_id`; the 3NF analysis is unaffected (observation_id remains the key). |
| A3 | The FITS header (WCS) behind `fits_uri` is immutable once ingested. | Operational assumption. |
| A4 | `x_pixel`, `y_pixel` are 0-based (Astropy `origin=0`) coordinates in the **native pixel grid of `observation_id`'s image**. If a detection was found on a reprojected common grid, the pipeline must map it back to the native grid before storing. | Application rule. |
| A5 | `significance := flux / flux_uncertainty` (a plain S/N). | Declared measurement model. If a different statistic (e.g. matched-filter) is adopted, it becomes an independent measurement and may be stored. |
| A6 | `parameters` is an opaque JSON snapshot, not relationally modelled. | Design decision. |
| A7 | `estimated_motion_*` are stored fit results (arcsec/hour), not pure functions of DB contents. | Design decision (§8, CANDIDATE_TRACK). |
| A8 | A detection is a measurement on one input in one job; a track is a hypothesis that may mix detections from different jobs. | Design decision. |
| A9 | `match_score` is not a function of `match_distance` alone. | Assumption; otherwise drop `match_score`. |

**Reference vs. later image.** `input_order = 1` is the reference image **A**; every input with `input_order ≥ 2` is a target image **B**. Jobs may have more than two inputs; each target is compared with the reference. `input_order` is a *sequence position*, not necessarily chronological order; if the model requires B later than A, the application checks `observation_time`. No `is_reference` column exists because it would equal `(input_order = 1)` — a derivable, redundant attribute.

## 3. Entity definitions (one row = …)

| Entity | One row represents | PK | Candidate keys | Foreign keys |
|---|---|---|---|---|
| SPECTRAL_BAND | a reusable spectral band definition | band_id | band_name | — |
| OBSERVATION | one IRSA data product (one FITS image) | observation_id | archive_id (A2) | band_id → SPECTRAL_BAND |
| SPATIAL_FOOTPRINT | the sky region covered by one observation (≤ 1 per observation) | footprint_id | observation_id | observation_id → OBSERVATION |
| COMPARISON_JOB | one execution of the comparison/detection pipeline | job_id | — | — |
| COMPARISON_INPUT | the fact "observation O is input number n of job J" | (job_id, observation_id) | (job_id, input_order) | job_id → COMPARISON_JOB; observation_id → OBSERVATION |
| PROCESSING_ARTIFACT | one stored output file of a job, optionally scoped to one input | artifact_id | storage_uri | job_id → COMPARISON_JOB; (job_id, observation_id) → COMPARISON_INPUT (nullable) |
| DETECTION | one measured source from one job on one input | detection_id | (job_id, observation_id, x_pixel, y_pixel) | (job_id, observation_id) → COMPARISON_INPUT |
| CANDIDATE_TRACK | one hypothesis that several detections are one object | track_id | — | — |
| TRACK_DETECTION | the fact "detection D is a member of track hypothesis T" | (track_id, detection_id) | — | track_id → CANDIDATE_TRACK; detection_id → DETECTION |

Changes from the brief (all deliberate):
1. `PROCESSING_ARTIFACT.observation_id` (optional) added so a per-input output (e.g. a reprojected target) is traceable to its input; otherwise multi-target jobs lose that link.
2. `DETECTION.significance` omitted (derived, §8). `ra_deg/dec_deg` omitted (derived via WCS).
3. No new entities were added; no lookup tables were created (§9).

## 4. Attribute definitions

**SPECTRAL_BAND** — `band_id` surrogate key; `band_name` text, unique; `wavelength_min_um`, `wavelength_max_um` double, µm, `0 < min < max`.

**OBSERVATION** — `observation_id` surrogate; `archive_id` IRSA identifier; `band_id` FK, NOT NULL under A1; `observation_time` timestamptz (mid-exposure, UTC), NOT NULL because ordering and track epochs depend on it; `ra_center_deg ∈ [0,360)`, `dec_center_deg ∈ [−90,90]` (ICRS, taken from the FITS header); `data_product` free label; `fits_uri` path/URI, deliberately **not unique** (a path is not an archive guarantee; `archive_id` already blocks duplicate ingestion).

**SPATIAL_FOOTPRINT** — `sky_region` PostgreSQL built-in `polygon` of `(ra, dec)` degrees: a *planar* approximation, no extension needed, no RA wrap-around or pole handling. Exact spherical tests are done in Astropy; PostGIS/pgSphere are future options. **Schema v2.2** replaces this with the outline on the sphere (vertex arrays, centre unit vector, cap radius); see decision 8 in [assumptions.md](assumptions.md).

**COMPARISON_JOB** — `created_at`; `status ∈ {pending, running, succeeded, failed}`; `parameters` jsonb object; `error_message` only when `status='failed'` (CHECK).

**COMPARISON_INPUT** — `input_order ≥ 1`, unique **within** a job.

**PROCESSING_ARTIFACT** — `artifact_type ∈ {reprojected_fits, difference_fits, difference_preview, diagnostic_image, other}`; `storage_uri` unique (one stored file = one row); `created_at`.

**DETECTION** — `x_pixel`, `y_pixel` pixels (sub-pixel centroid); `flux` and `flux_uncertainty` (1σ, same unit; `> 0`); `positional_uncertainty` pixels, `≥ 0`. Time of detection = `OBSERVATION.observation_time` through the FK (never copied).

**CANDIDATE_TRACK** — `candidate_status ∈ {proposed, under_review, accepted, rejected}` ("accepted" = worth follow-up, **not** confirmed); `classification ∈ {unclassified, moving_object_candidate, variable_source_candidate, artifact}`; `estimated_motion_ra/dec` arcsec/hour on the sky (RA includes cos δ), nullable until a fit exists, both null or both set.

**TRACK_DETECTION** — `match_distance` arcsec residual of the detection from the track's fitted position at that epoch (≥ 0, nullable); `match_score` algorithm-defined, nullable.

## 5. Keys, foreign keys, unique constraints

Primary keys (all NOT NULL by definition): as in §3.
Unique constraints and their scope: `band_name` (global); `archive_id` (global, A2); `footprint.observation_id` (global ⇒ ≤ 1 footprint per observation); `(job_id, input_order)` (**per job only**); `storage_uri` (global); `(job_id, observation_id, x_pixel, y_pixel)` (per job and input; guards against double insertion; exact float equality only).
Composite foreign keys: `DETECTION(job_id, observation_id)` and `PROCESSING_ARTIFACT(job_id, observation_id)` both reference `COMPARISON_INPUT(job_id, observation_id)` — i.e. the primary key, with matching types (bigint, bigint). The artifact FK is `MATCH SIMPLE`, so it is not checked while `observation_id IS NULL`.
Delete policy: deleting a job cascades to its inputs, artifacts and detections; a detection that is in a track, and an observation used as a job input, **cannot** be deleted (RESTRICT / default). Deleting a track cascades to its membership rows.

## 6–7. Relationships and cardinalities

| # | Relationship | Max | Min as drawn (diagram) | Min enforced by SQL | Participation | What enforces it |
|---|---|---|---|---|---|---|
| 1 | SPECTRAL_BAND → OBSERVATION | 1 : N | band 0..N obs; obs exactly 1 band | obs → band: 1 | Mandatory on OBSERVATION side | `band_id NOT NULL` + FK |
| 2 | OBSERVATION → COMPARISON_INPUT | 1 : N | obs 0..N inputs; input exactly 1 obs | same | Optional for obs, mandatory for input | FK, NOT NULL |
| 3 | COMPARISON_JOB → COMPARISON_INPUT | 1 : N | job 1..N inputs (app requires ≥ 2) | job → input: **0** | Mandatory in the domain | FK only; "≥ 2 inputs" is **application logic** (or a deferred constraint trigger) |
| 4 | COMPARISON_JOB → PROCESSING_ARTIFACT | 1 : N | 0..N | 0 | Optional | FK; `NOT NULL job_id` |
| 4b | COMPARISON_INPUT → PROCESSING_ARTIFACT | 1 : N | input 0..N; artifact 0..1 input | 0 / 0 | Optional both sides | nullable composite FK |
| 5 | COMPARISON_INPUT → DETECTION | 1 : N | input 0..N; detection exactly 1 input | detection → input: 1 | Mandatory on DETECTION side | composite FK, NOT NULL |
| 6 | OBSERVATION → SPATIAL_FOOTPRINT | 1 : 0..1 | obs 0..1 footprint | 0 | Optional | `UNIQUE(observation_id)` + FK |
| 7 | CANDIDATE_TRACK → TRACK_DETECTION | 1 : N | track 1..N (app requires ≥ 2) | track → link: **0** | Mandatory in the domain | FK only; ≥ 2 is application logic |
| 8 | DETECTION → TRACK_DETECTION | 1 : N | detection 0..N tracks | 0 | Optional | FK; **no** uniqueness on `detection_id` |

Relationships 7 and 8 together make DETECTION ↔ CANDIDATE_TRACK **many-to-many**: a detection may support several competing hypotheses, so no 1:1 or 1:N restriction is imposed. A foreign key guarantees that a child has a parent; it never guarantees that a parent has a child, which is why the "1.." in rows 3 and 7 are application rules. There is no direct JOB–DETECTION line: `job_id` in DETECTION is part of the composite FK to COMPARISON_INPUT, so drawing one would duplicate the same fact.

## 8. Functional dependencies

Legend: **[M]** data-model dependency; **[C]** imposed by a SQL constraint; **[S]** scientific/application rule; **[A]** unverified assumption.

**SPECTRAL_BAND** — `band_id → band_name, wavelength_min_um, wavelength_max_um` [M]; `band_name → band_id, …` [C: UNIQUE].

**OBSERVATION** — `observation_id → all other attributes` [M]; `archive_id → all` [C, rests on A2]. Not declared: `band_id → anything` (band attributes live in SPECTRAL_BAND — that is the point of the FK); `fits_uri → …` (not unique).

**SPATIAL_FOOTPRINT** — `footprint_id → observation_id, sky_region` [M]; `observation_id → footprint_id, sky_region` [C: UNIQUE].

**COMPARISON_JOB** — `job_id → created_at, status, parameters, error_message` [M]. The rule "error_message only if failed" is a CHECK [C], not an FD.

**COMPARISON_INPUT** — `(job_id, observation_id) → input_order` [M]; `(job_id, input_order) → observation_id` [C: UNIQUE]. *Not* declared: `input_order → job_id` or `input_order → observation_id` — these would be false (that is why the uniqueness is per job).

**PROCESSING_ARTIFACT** — `artifact_id → job_id, observation_id, artifact_type, storage_uri, created_at` [M]; `storage_uri → all` [C]. Not declared: `artifact_type → anything` (no mime-type/extension column exists; adding one would create `artifact_type → mime_type` and require a lookup table).

**DETECTION** — `detection_id → all` [M]; `(job_id, observation_id, x_pixel, y_pixel) → detection_id, flux, flux_uncertainty, positional_uncertainty` [C]. Dependencies that exist but are **not stored**:
- `(observation_id, x_pixel, y_pixel) → (ra_deg, dec_deg)` [S, via the FITS WCS, external to the DB].
- `(flux, flux_uncertainty) → significance` [S, A5].
- `observation_id → observation_time` [M, in OBSERVATION].

**CANDIDATE_TRACK** — `track_id → candidate_status, classification, estimated_motion_ra, estimated_motion_dec` [M]. No FD among the non-key attributes is declared.

**TRACK_DETECTION** — `(track_id, detection_id) → match_distance, match_score` [M]. `match_distance → match_score` is *not* declared (A9).

## 9. 1NF analysis

All columns hold single values of their declared domain, and no relation has repeating groups.
- **JSON `parameters`** — atomic *only in the sense of an opaque document* the DB never looks inside. It is **not** claimed to be normalized; if parameters must be queried, use `JOB_PARAMETER(job_id, name, value)`.
- **Spatial region** — one `polygon` value, treated as a single geometric value (the same view as a PostGIS geometry). A polygon's vertices could be modelled as rows; this is rejected for the first implementation because the DB never queries individual vertices.
- **Enumerated labels** — one text value from a CHECK-constrained set.
- **Lists of observations** — not stored in a field; one row per input in COMPARISON_INPUT, order in `input_order`.
- **Collections of detections** — not stored in a field; one row per member in TRACK_DETECTION.

## 10. 2NF analysis

2NF concerns relations with composite candidate keys.
- **COMPARISON_INPUT** (keys `{job_id, observation_id}`, `{job_id, input_order}`): every attribute is prime, so no non-prime attribute exists that could depend on part of a key. Holds trivially. (Note: `input_order` truly depends on the pair, not on `job_id` or `observation_id` alone.)
- **TRACK_DETECTION** (key `{track_id, detection_id}`): `match_distance` and `match_score` describe the *pairing*; a distance is per detection **and** per track, so neither `track_id` nor `detection_id` alone determines them. No partial dependency.
- **DETECTION**'s alternate key `{job_id, observation_id, x_pixel, y_pixel}`: `flux`, `flux_uncertainty`, `positional_uncertainty` are not determined by any proper subset (two jobs can measure the same place differently). Satisfied.
- Single-attribute keys elsewhere ⇒ no partial dependencies possible.

**Why the dropped sky coordinates matter for 2NF:** if `ra_deg, dec_deg` were stored in DETECTION, then `{observation_id, x_pixel, y_pixel} → {ra_deg, dec_deg}` would be a dependency on a *proper subset* of the candidate key `{job_id, observation_id, x_pixel, y_pixel}` — a genuine partial dependency (2NF violation) and also a 3NF violation (the determinant is not a superkey and `ra_deg, dec_deg` are non-prime).

## 11. 3NF analysis

For each non-trivial `X → A`, either `X` is a superkey or `A` is prime.

| Relation | Dependencies | Result |
|---|---|---|
| SPECTRAL_BAND | both determinants (`band_id`, `band_name`) are keys | BCNF |
| OBSERVATION | determinants `observation_id`, `archive_id` are keys | BCNF |
| SPATIAL_FOOTPRINT | `footprint_id`, `observation_id` are keys | BCNF |
| COMPARISON_JOB | `job_id` is the key | BCNF |
| COMPARISON_INPUT | both determinants are keys; all attributes prime | BCNF |
| PROCESSING_ARTIFACT | `artifact_id`, `storage_uri` are keys | BCNF |
| DETECTION | `detection_id` and the composite alternate key are keys | BCNF |
| CANDIDATE_TRACK | `track_id` is the key | BCNF |
| TRACK_DETECTION | the composite key is the only determinant | BCNF |

**Violations found while designing, and their resolution**
1. `DETECTION.significance` with `(flux, flux_uncertainty) → significance`: determinant not a superkey, `significance` non-prime ⇒ transitive dependency, 3NF violation. **Resolved** by not storing it; exposed as view `detection_significance`.
2. `DETECTION.ra_deg/dec_deg` (see §10). **Resolved** by computing them from WCS.
3. A `mime_type` or `file_extension` column in PROCESSING_ARTIFACT would give `artifact_type → mime_type`: **avoided** (not added; if ever needed, create `ARTIFACT_TYPE` lookup).
4. An `is_reference` flag in COMPARISON_INPUT would duplicate `input_order = 1`: **avoided**.
5. If `match_score = f(match_distance)` (A9 false), TRACK_DETECTION would violate 3NF: **conditionally excluded**.

**Stored estimates in CANDIDATE_TRACK (deliberate).** `estimated_motion_ra/dec` are results of fitting a model to the member detections. Inside CANDIDATE_TRACK no FD links them to other non-key attributes, so the relation is in BCNF. But they are *derived across relations*: they depend on the track's membership and positions (plus WCS from FITS files, which SQL cannot read, and an estimator choice). They therefore **introduce cross-table redundancy**: if membership changes, the stored values go stale and must be recomputed by the application. This is a conscious trade-off, not a claim of zero redundancy. The strictest alternative is to drop both columns and compute motion on demand; the first student implementation may do so (see the audit file).

## 12. Remaining limitations

- The 3NF/BCNF claims hold only under the FDs in §8 and assumptions A1–A9. Normal forms are properties of a schema *plus* declared dependencies; they cannot be proven from the DDL alone.
- A1 and A2 are not verified against IRSA documentation.
- The WCS-derived dependency depends on an external file (A3). If the FITS file is replaced, stored pixel positions silently change meaning.
- `polygon` footprints are planar approximations.
- Float equality in `uq_detection_position` is a weak duplicate guard.
- Minimum cardinalities (≥ 2 inputs per job, ≥ 2 detections per track) are not enforced by SQL.
- `k` in `D = B − kA`, if fitted, is a *result* stored inside the opaque `parameters` snapshot; this is a pragmatic compromise.
- Units for flux are not stored (assumed uniform per product); a multi-unit design would need a unit lookup.
- No job completion time or track creation time was added (not required by the brief).

## 13. How WCS coordinates are obtained

Sky coordinates are computed, not stored. The pipeline opens the FITS file at `fits_uri`, reads the celestial WCS from its header, and converts pixels to sky:

```python
from astropy.io import fits
from astropy.wcs import WCS

with fits.open(fits_uri) as hdul:
    wcs = WCS(hdul[ext].header).celestial  # drop spectral axes / alternate WCS
sky = wcs.pixel_to_world(x_pixel, y_pixel)  # 0-based pixel origin
ra_deg, dec_deg = sky.icrs.ra.deg, sky.icrs.dec.deg
```

For a detection found on a reprojected common grid: `sky = wcs_common.pixel_to_world(xc, yc)`; then `x, y = wcs_native.world_to_pixel(sky)`, and store `(x, y)` against the native observation (A4). Which HDU holds the image and which WCS keywords SPHEREx uses (including its spectral WCS) must be confirmed against real SPHEREx files.

## 14. Rules needing application logic (not ordinary SQL constraints)

1. Every job has ≥ 2 inputs and `input_order` is contiguous `1..n` (`input_order = 1` is the reference).
2. All inputs of a job are mutually compatible (same band; reprojectable to a common grid); where the model needs B later than A, check `observation_time`.
3. `x_pixel, y_pixel` lie inside the image and are in the native grid (A4). Upper bounds need `NAXIS` from FITS.
4. Every track has ≥ 2 detections, and **at most one detection per observation per track** (a cross-table rule; implementable with a trigger or an application check — adding `observation_id` to TRACK_DETECTION would break normalization).
5. Re-fit `estimated_motion_*`, `match_distance` and `match_score` whenever track membership changes.
6. Track status workflow (e.g. `accepted` only after review) and consistency between `candidate_status` and `classification`.
7. Job state machine (`pending → running → succeeded/failed`).
8. The `parameters` JSON schema (required keys, value ranges).
9. Artifact files actually exist at `storage_uri`; footprint matches the WCS.

Audit queries for rules 1, 2 and 4 are included as comments at the end of `schema.sql`.

## 15. Schema v2 (merged 1 December 2026)

Schema v2 is `schema.sql` plus `schema_v2_additions.sql`, drawn in `SPHEREx_ER_v2.mmd`. CI checks that diagram against a live v2 database on every push. Sections 1–14 still describe the nine v1 tables; this section covers what v2 changes. Decisions not yet applied (the v2.1 migration) are in [assumptions.md](assumptions.md).

### 15.1 New entities

| Entity | One row represents | PK | Candidate keys | Foreign keys |
|---|---|---|---|---|
| CANDIDATE_REVIEW | one review decision on a track; rows are never changed or deleted | review_id | — | track_id → CANDIDATE_TRACK |
| SOURCE | one fixed sky position followed across epochs | source_id | — | — |
| DIFFERENCE_RESIDUAL | one signed feature on a difference or significance image | residual_id | (artifact_id, x_pixel, y_pixel); (residual_id, job_id) | (artifact_id, job_id, artifact_type) → PROCESSING_ARTIFACT |
| RESIDUAL_DETECTION | the fact "detection D supports residual R" | (residual_id, detection_id) | — | (residual_id, job_id) → DIFFERENCE_RESIDUAL; (detection_id, job_id) → DETECTION |
| SOURCE_MEASUREMENT | one calibrated photometric measurement on one input plane | measurement_id | — | (job_id, observation_id, plane_selector) → COMPARISON_INPUT; source_id → SOURCE; track_id → CANDIDATE_TRACK; (detection_id, observation_id, plane_selector) → DETECTION |

### 15.2 Changes to v1 entities

- **COMPARISON_INPUT** gains `plane_selector`, and its key becomes (job_id, observation_id, plane_selector), so one job can use two planes of one file. Every composite foreign key to it gains `plane_selector`.
- **COMPARISON_JOB** gains the tracker's job states, `job_type`, `reason_code`, `attempt_count`, a lease (`lease_token`, `lease_expires_at`) and `execution_signature`. At most one succeeded job exists per signature (partial unique index).
- **OBSERVATION** gains ingest fields (`data_release`, `sha256`, `retrieved_at`) and the native time as written in the header (`native_time`, `native_time_scale`).
- **DETECTION** gains a stored ICRS position and its uncertainty. Like the motion fit (A7), these are results of a WCS transform, not functions of other columns.
- **CANDIDATE_TRACK** gains motion uncertainties, a fit χ² and quality flags.
- **PROCESSING_ARTIFACT** gains `plane_selector`, `sha256` and new artifact types.

### 15.3 Normal forms

The new entities are in 3NF under their declared dependencies, with two deliberate exceptions. Each is a copied column that the database itself keeps consistent:

| Copy | Dependency it repeats | Why it is kept | What keeps it correct |
|---|---|---|---|
| `DIFFERENCE_RESIDUAL.job_id`, `artifact_type` | artifact_id → job_id, artifact_type (transitive: not 3NF) | Lets a composite foreign key enforce "a residual sits on a difference or significance artifact" and "a residual and its detections share one job". A trigger cannot do this safely when transactions run concurrently. | Composite FK to PROCESSING_ARTIFACT with `ON UPDATE CASCADE`, plus a CHECK on the type; tested with two concurrent sessions |
| `RESIDUAL_DETECTION.job_id` | residual_id → job_id (part of the key determines it: not 2NF) | Same-job rule for the link | Both composite foreign keys include `job_id` |

Because the copy can only ever equal the value it repeats, the update anomalies that normal forms prevent cannot occur. The planned v2.1 change "at most one detection per observation per track" uses the same technique (a copy of `observation_id` in TRACK_DETECTION). This replaces the trigger or application check suggested in §14, rule 4.

`SOURCE_MEASUREMENT` stores no time or band: both come from OBSERVATION through its input key, as in v1. It holds exactly one of `source_id` and `track_id` (a CHECK).

### 15.4 Rules moved from application to SQL in v2

| Rule | v1 | v2 |
|---|---|---|
| A residual sits on a difference or significance artifact | — | Composite FK + CHECK |
| A residual and its supporting detections belong to one job | — | Composite FKs |
| A measurement's detection is on the same observation and plane | — | Composite FK |
| A measurement has exactly one target | — | CHECK |
| A review is never changed or deleted | — | Trigger |
| Job state machine (§14, rule 7) | Application | States are a CHECK; transitions stay in the application (task 31) |

