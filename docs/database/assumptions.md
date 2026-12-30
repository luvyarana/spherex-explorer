# Schema and FITS Assumptions

Tracker task 7 asks to "record unresolved schema and FITS assumptions". This
page lists every assumption the database design rests on, what real SPHEREx
files have shown so far, and what is still open. Assumptions A1 to A9 come
from the [design document](SPHEREx_ER_Design.md#2-design-assumptions); the
v2 items refer to [pull request #2](https://github.com/luvyarana/spherex-explorer/pull/2),
which is not yet merged.

Status: **Verified** (checked on real files or decided by both of us),
**Partly verified**, **Open**, or **Decision** (a design choice, not a fact
to check).

## Design assumptions A1 to A9

| # | Assumption | Status | Evidence and what follows |
| --- | --- | --- | --- |
| A1 | One `OBSERVATION` row is one archive product (one FITS file) with one coarse spectral band | **Partly verified** | Each Level 2 file is one detector of one exposure, and `DETECTOR` (1 to 6) fixes its coarse band. But the local wavelength changes across a detector: at M101 the same detector D2 gave 1.506 µm on one date and 1.194 µm on another ([Task 4](../research/task-04-fits-structure.md)). So `band_id` equality is necessary but **not sufficient** for comparing two images; the local-wavelength check belongs to the suitability gate (A1 in the tracker), reading the `WCS-WAVE` table |
| A2 | `archive_id` is unique per archive product | **Partly verified** | The header's `OBSID` (for example `2025W17_4B_0001_2` in file `…_0001_2D2_…`) does **not** include the detector, which is a separate `DETECTOR` keyword. So the files of the other five detectors in the same exposure very likely share it, and so would a reprocessed release of the same file. Neither case has been seen yet: our files are all detector D2, and no exposure was checked in two releases. `archive_id` must therefore be the full product name, for example `level2_2025W31_2A_0552_1D2_spx_l2b-v27-2026-225`, which includes the detector and pipeline version. To be fixed in the ingest manifest (tracker A5) |
| A3 | The FITS header and WCS behind `fits_uri` never change after ingest | **Partly verified** | A given product file should not change, but SPHEREx data are reprocessed: we hold l2b-v20 and DR1 l2b-v27 products. With A2 as above, a reissue is a new `OBSERVATION`, and v2's `sha256` column detects a changed file |
| A4 | Pixel coordinates are zero-based on the image's native grid | **Verified** | [Task 5](../research/task-05-wcs-findings.md): FITS `CRPIX` 1020.5 is zero-based 1019.5; tested in `tests/test_wcs.py` |
| A5 | `significance = flux / flux_uncertainty` | Decision | Change only if another statistic is adopted |
| A6 | Job `parameters` is an opaque JSON snapshot | Decision | The residual sign convention (B minus scaled A) is in the run manifest and the difference FITS header |
| A7 | Track motion is a stored fit result in arcsec per hour | Decision | v2 adds its uncertainty and fit quality; values go stale if membership changes |
| A8 | A detection belongs to one job and one input; a track may mix jobs | Decision | Unchanged |
| A9 | `match_score` is not a function of `match_distance` alone | **Open** | Depends on the association method in task 21 |

## FITS product facts the schema relies on

| Item | Status | Finding | Where it matters |
| --- | --- | --- | --- |
| Science plane | **Verified** | One science plane per file, the `IMAGE` extension; `plane_selector = 'primary'` resolves to it ([Task 4](../research/task-04-fits-structure.md)) | `comparison_input`, `detection` and artifacts in v2 |
| Observation time | **Verified** | `observation_time` is `DATE-AVG`, the exposure midpoint, in UTC (`TIMESYS`); `DATE-END` − `DATE-BEG` = 115.118 s; no `EXPTIME` | `observation.observation_time`; v2 keeps the native value and scale |
| IRSA MOST times | **Verified** | MOST lists exposure starts, 57.56 s before the midpoint ([Task 5](../research/task-05-wcs-findings.md)) | Predicted positions must be moved to `DATE-AVG` (tasks 21, A12) |
| Celestial frame | **Verified** | ICRS, TAN-SIP; the round trip is within the agreed 0.001 pixel on l2b-v20 and DR1 | Sky positions in v2 (`detection.ra_deg`, measurements, residuals) |
| Pointing centre | **Partly verified** | `CRVAL1`/`CRVAL2` sit at `CRPIX` 1020.5, the detector centre, so they can fill `ra_center_deg`/`dec_center_deg` | Ingest (A5) should use them and say so |
| Image unit | **Verified** | `IMAGE` is MJy/sr (surface brightness), `VARIANCE` is (MJy/sr)² | See the `detection.flux` unit below |
| Flag bits | **Partly verified** | l2b-v20 documents bits as `MP_*` keywords; DR1 uses `MSKN`/`MSKM` cards. Sainy's fix `a46a9b6` reads both and is pending review ([Task 9](../research/task-09-flags-variance.md)) | Task 9 masks; v2 `quality_flags` columns |
| PSF extension | **Verified** | l2b-v20 has a `PSF` image cube; DR1 has an `EPSF` table | Photometry (task 19, A17) must support both or require DR1 |
| Release in the file | **Verified** | Pipeline version appears only in the file name; `VERSION` in the primary header is the software version (for example `6.4+psffix1`) | v2 `observation.data_release` must come from the file name or archive path |

## Rules the database does not enforce, and how each is handled

Decided by Luvya on 1 December 2026. "SQL" means a constraint will be added in
the follow-up migration planned after PR #2 merges (called v2.1 below);
"Application" means code in the named task enforces it and an audit query
checks it.

| Rule | Decision | Why |
| --- | --- | --- |
| A track holds at most one detection per observation | **SQL (v2.1):** `track_detection` gains `observation_id`, a composite foreign key to `detection (detection_id, observation_id)` (backed by a new unique key on those two columns) keeps it correct, and `UNIQUE (track_id, observation_id)` forbids a second detection from the same image | Same technique as the residual and measurement links in PR #2; safe under concurrent writes, unlike a trigger |
| A comparison job has at least 2 inputs, numbered 1 to n | **Application** (job submission, task 30) plus the audit query | A count cannot be a plain constraint, and jobs are built row by row; a commit-time trigger would add locking for little gain |
| A track has at least 2 detections | **Application** (task 21) plus the audit query | Same reason; a track is built up detection by detection |
| Inputs of one job are spectrally compatible | **Application:** the suitability gate (tracker A1) compares local wavelength from `WCS-WAVE` at the target; the audit query keeps the coarse band check | Local wavelength is in the FITS file, not the database |
| `candidate_status` matches the latest review | **Application** (A16): the review row and the status change are written in one transaction | Keeps the v1 table; one transaction makes them change together |
| `execution_signature` content | **Application** (A27): SHA-256 of the ordered input `sha256` values, the normalized parameters, the access scope and the pipeline version | Only the worker knows all four |
| A `running` job's lease has not expired | **Application** (A24 reclaim) plus the audit query | Time-based; a constraint cannot watch the clock |
| Detections are stored on the native grid | **Application** (A4) | The mapping needs the WCS |
| `detection.flux` and its uncertainty are in µJy | **Application** (tasks 19, A12 convert before storing); v2.1 records the unit as a column comment | `detection` has no unit column to check; `source_measurement.flux_unit` is checked in SQL |

Already enforced in SQL by PR #2: a residual and its supporting detections
belong to one job; a residual sits on a difference or significance
artifact; a measurement's `detection_id` is a detection on the same
observation and plane.

## Decisions on the open questions

Decided by Luvya on 1 December 2026. Items marked "Sainy to confirm" touch
her tasks.

The SQL in decisions 4 and 5, and the track rule above, was tried on
PostgreSQL 17.11 before being written down: `gen_random_uuid()` works with
no extension installed, the selector pattern accepts `primary`, `IMAGE`,
`IMAGE[2]` and `WCS-WAVE` and rejects `image`, `IMAGE[]`, `IMAGE[-1]` and
an empty string, and the track keys refuse a second detection from the same
observation and a wrong observation copy.

### 1. `archive_id` is the full product name (agreed, A5)

`archive_id` is the IRSA product file name without `.fits`, for example
`level2_2025W31_2A_0552_1D2_spx_l2b-v27-2026-225`. It names the exposure,
the detector and the pipeline version, so it is unique where `OBSID` is not,
and it stays the same wherever the file is stored. `fits_uri` remains the
local path. Ingest (A5) also fills `data_release` (from the archive path,
for example `dr1`) and `sha256`.

Sainy's downloader (PR #5) derives both from the IRSA URL. v2.1 checks the
same patterns: `archive_id ~ '^level2_[A-Za-z0-9_-]+$'` and
`data_release ~ '^[a-z0-9_-]+$'` (or NULL).

### 2. Flux is stored in microjanskys (agreed)

The image is surface brightness (MJy/sr). A flux is the background-
subtracted sum over an aperture times the local pixel solid angle from the
WCS, as in Sainy's [A9 example](../research/task-a9-calibrated-measurement.md).
To keep fluxes comparable across detectors and dates:

- `detection.flux` and `detection.flux_uncertainty` are in **µJy**. Detection
  code (tasks 19, A12) converts before storing.
- `source_measurement.flux_unit` is limited to `'uJy'` in v2.1 (the column
  stays, so a new unit can be added deliberately later).

Agreed with Sainy on 1 December 2026, with three points from her:

- The rule covers the catalog photometry fields: fluxes, their
  uncertainties and upper limits. Images and other surface-brightness
  products keep their native MJy/sr and their FITS units.
- The local pixel-solid-angle conversion is documented where detection
  flux is computed.
- For spectra (A19, A20), µJy samples keep the wavelength, passband and
  calibration provenance needed to compare them. IRSA's spectrophotometry
  tool also reports flux densities in µJy.

### 3. "Masked" gets its own state

Task 7 asks for fixtures that tell unknown, masked and unavailable values
apart. The three states will be:

| State | Meaning | How it is stored |
| --- | --- | --- |
| Unknown | Not computed yet | `NULL` in a nullable result column (for example `detection.ra_deg` before the WCS step) |
| Masked | Could not be measured because quality flags rejected the pixels | **v2.1:** `source_measurement.value_status = 'masked'`, with `flux` and its uncertainty `NULL` |
| Unavailable | Measured, but the product gives no usable uncertainty | `uncertainty_status = 'unavailable'` (already in v2) |

`value_status` takes `'measured'`, `'masked'` or `'no_coverage'` (the
position is off the image), defaults to `'measured'`, and `flux` becomes
nullable only for the two non-measured states. A masked measurement is
still a row, so a light curve shows the gap explicitly (tracker A21: gaps
remain unfilled).

### 4. The API exposes UUIDs, not row numbers

In v2.1, every table the API exposes (observation, comparison job,
artifact, detection, track, review, source, measurement) gains
`public_id uuid NOT NULL DEFAULT gen_random_uuid() UNIQUE`. The API reads
and returns only `public_id`; integer keys stay internal. UUIDs are opaque
and cannot be guessed by counting, which helps access control (A29).
`gen_random_uuid()` is built into PostgreSQL 13 and later, so the "no
extensions" rule still holds.

### 5. Plane selectors name a FITS extension

`'primary'` keeps meaning "the product's single science plane" (`IMAGE` for
SPHEREx Level 2). Any other selector is the extension name, optionally with
a zero-based slice index: `IMAGE`, `IMAGE[2]`. v2.1 adds a check
`plane_selector ~ '^(primary|[A-Z][A-Z0-9_-]*(\[[0-9]+\])?)$'`.

### 6. Sky estimation masks rejected bits plus `MP_SOURCE` (agreed)

Agreed with Sainy on 1 December. Task 9's `quality.py` will expose this as
a named policy so task 10 uses the same list instead of its own flag checks.

### 7. `match_score` is a chi-square (A9)

`track_detection.match_score` is the χ² of the detection's offset from the
track fit, weighted by the combined position uncertainties. It depends on
the uncertainties as well as the distance, so it is not a function of
`match_distance` alone, and A9 holds. Defined in task 21.

### 8. Footprints are stored on the sphere (agreed, A10)

Agreed with Sainy on 1 December 2026. `spatial_footprint.sky_region` is a
flat (RA, Dec) polygon, so it breaks for images crossing RA 0/360 and near
the poles. v2.2 (`schema_v22_additions.sql`) adds what `footprint.py`
computes:
- the outline vertices in order (`vertex_ra_deg`, `vertex_dec_deg`);
- the centre as a unit vector (`centre_x`, `centre_y`, `centre_z`);
- the bounding-cap radius (`cap_radius_deg`) and `samples_per_edge`.

SQL shortlists candidates with the cap test (`footprint_candidates`,
`footprint_candidate_pairs`, with a B-tree on `centre_z` for a declination
band). `footprint.py` decides the exact overlap. No extension is needed; a
spatial index can be revisited if queries get slow.

The shortlist is only safe if each cap really contains its outline, so a
check (`ck_footprint_cap_encloses_outline`) requires every stored vertex to
lie within `cap_radius_deg` of the centre, for every write, not only those
made through `footprint.py` (raised by Sainy in PR #11).

Footprints stored before v2.2 keep their `sky_region` and are marked as
needing regeneration. `footprint_store.regenerate_footprints` rebuilds them
from each product's FITS WCS. `sky_region` is retired in a later version,
once every footprint is regenerated and nothing reads it. Display uses the
stored vertices and handles the RA 0/360 seam in the renderer. Ingest will
write an observation and its footprint in one transaction
(`footprint_store.save_footprint`).

## Upgrading an existing v2 database to v2.1

v2 accepted some values that v2.1 forbids. Before changing anything, the
upgrade checks every row and refuses if any breaks a v2.1 rule. The error
lists each problem, for example:

```
schema v2.1 upgrade refused, nothing changed. 9 problem(s):
comparison_input.plane_selector 'image' (2 rows); ...;
track 1 holds 2 detections of observation 1;
source_measurement.flux_unit 'mJy' (1 rows);
observation.archive_id 'U_O1'; observation.data_release 'DR1' (2 rows)
```

Fix the rows, then rerun the upgrade. Each fix below is exercised by
`test_schema_v21_upgrade.sql`.

| Problem | Fix |
| --- | --- |
| Lower-case or other non-standard `plane_selector` | Rename it to the FITS extension name. The selector is part of composite foreign keys between four tables, so a plain `UPDATE` of one table fails. Change all four in **one statement** (below). If both `image` and `IMAGE` exist for the same input, merge or delete one first |
| A track holds two detections of one observation | Decide which detection belongs to the track and delete the other `track_detection` row |
| `flux_unit` other than `uJy` | Convert the flux and its uncertainty with the unit, for example `mJy` → multiply by 1000 |
| `archive_id` that is not an IRSA Level 2 product name | Set it to the product file name without `.fits`, as the downloader (A5) derives it. Test or placeholder rows should be deleted instead |
| Upper-case `data_release` | `lower(data_release)` |

Renaming plane selectors to upper case in one statement:

```sql
WITH i AS (UPDATE comparison_input SET plane_selector = upper(plane_selector)
            WHERE plane_selector <> 'primary' AND plane_selector <> upper(plane_selector)),
     a AS (UPDATE processing_artifact SET plane_selector = upper(plane_selector)
            WHERE plane_selector <> 'primary' AND plane_selector <> upper(plane_selector)),
     d AS (UPDATE detection SET plane_selector = upper(plane_selector)
            WHERE plane_selector <> 'primary' AND plane_selector <> upper(plane_selector))
UPDATE source_measurement SET plane_selector = upper(plane_selector)
 WHERE plane_selector <> 'primary' AND plane_selector <> upper(plane_selector);
```

PostgreSQL checks these foreign keys at the end of the statement, after all
four tables have changed. Upper case is the right fix only when the value
was already an extension name in the wrong case. Anything else (for example
`sci`) needs its real extension name, which the refusal lists.

## What happens next

1. **v2.1** (`schema_v21_additions.sql`, PR #7) implements decisions 1 to 5
   and the track rule. Its parts:
   - `value_status` and nullable flux on `source_measurement` (decision 3);
   - `public_id` columns (decision 4);
   - the plane-selector check (decision 5);
   - one detection per observation per track;
   - the `uJy` limit on `source_measurement.flux_unit` (decision 2);
   - the `archive_id` and `data_release` formats (decision 1).

   It completes task 7's "fixtures distinguish unknown, masked and
   unavailable values". The upgrade refuses existing rows that break these
   rules (see the section above).
2. **v2.2** (`schema_v22_additions.sql`) stores footprints on the sphere
   (decision 8). Its rollback refuses while a footprint has no
   `sky_region`.
3. Detection code (tasks 19, A12) converts flux to µJy before storing it,
   using the local pixel solid angle from the WCS.
4. Done: `quality.py` has the named sky-estimation policy (decision 6,
   `sky_reject`, commit b7bcb7e).

## Provisional Task 22 stellar proper-motion ceiling

The default ceiling for stellar-rate compatibility is **11 arcseconds per
Julian year** (about **0.00125 arcseconds per hour**). Barnard's Star has a
reported proper motion of about 10.3 arcseconds per year, so a 10 arcseconds
per year ceiling could put a known star above the threshold.
[NASA Astrobiology](https://astrobiology.nasa.gov/news/barnards-star/)

Task 22 compares the fitted speed minus three times the largest
principal-axis rate uncertainty with this ceiling by default. The result
is a review flag for rate compatibility. Callers may override the
provisional ceiling.

## Provisional A20 passband-compatibility limits (agreed with Sainy)

Two measurements are compared quantitatively, and light-curve epochs are
grouped automatically (A21), only when their bandpasses
[λ − Δλ/2, λ + Δλ/2] overlap by at least **80% of the narrower one** and
their bandwidths differ by at most **10% of the narrower one**
(`spectral_comparison.MIN_OVERLAP_FRACTION`, `MAX_BANDWIDTH_DIFFERENCE`).
A source with spectral slope α changes by about |α|·Δλ/λ between the two
wavelengths: up to about 1% at the overlap limit for |α| ≤ 2, which can
exceed the flux error of a bright star. Recheck both limits once a
passband-compatible real pair of measured epochs exists
(`docs/research/task-a20-spectral-comparison.md`).

## Provisional A1 usable-share limit (agreed with Sainy)

Differencing is allowed only when at least **50%** of the sampled shared
area is usable in both images under the task 9 policy
(`suitability.MIN_USABLE_FRACTION`). Below it the gate refuses with
`too_few_usable_pixels`. Direct tracking does not use this limit: it needs
calibrated units, FLAGS, VARIANCE, a celestial WCS, shared sky and distinct
times, and no matching detector, calibration, passband or PSF. PSF matching
is checked when a job runs (Task 14), where a failed match refuses the
difference (`docs/research/task-a1-suitability.md`).
