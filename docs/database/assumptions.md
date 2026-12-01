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
| A6 | Job `parameters` is an opaque JSON snapshot | Decision | v2 also records the residual sign convention (B minus scaled A) there |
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

## Rules the database does not enforce

These are checked by application code or audit queries in `schema.sql` and
the v2 additions, not by constraints.

| Rule | Enforced by |
| --- | --- |
| A comparison job has at least 2 inputs, numbered 1 to n | Application; audit query |
| Inputs of one job are spectrally compatible (same band **and** compatible local wavelength) | Suitability gate (tracker A1); audit query checks band only |
| A track has at least 2 detections, at most one per observation | Application (task 21); audit queries |
| `candidate_track.candidate_status` matches the latest `candidate_review` | Application (A16) |
| `execution_signature` is the hash of ordered input checksums, parameters, access scope and pipeline version | Application (A27) |
| A `running` job's lease has not expired | Worker reclaim (A24); audit query |
| Detections found on a reprojected grid are mapped back to the native grid before storing | Application (A4 above) |

Decided and now enforced in SQL (PR #2): a residual and its supporting
detections belong to one job; a residual sits on a difference or
significance artifact; a measurement's `detection_id` is a detection on the
same observation and plane.

## Open decisions

| Question | Why it matters | Owner or task |
| --- | --- | --- |
| Format of `archive_id` (full product name, as proposed under A2) | Uniqueness across detectors and releases | A5 ingest (Sainy) |
| Unit of v1 `detection.flux` | The image is surface brightness (MJy/sr); a flux needs a pixel solid angle, as in Sainy's [A9 example](../research/task-a9-calibrated-measurement.md). v2 `source_measurement` stores `flux_unit` explicitly; `detection.flux` has no unit column | Tasks 19 and A12 |
| How to mark a value as "masked" | Task 7 asks for fixtures that tell unknown, masked and unavailable values apart. Unknown is NULL and unavailable is `uncertainty_status = 'unavailable'`, but no column says "masked by quality flags" | Schema change after PR #2 merges |
| Opaque API identifiers | Task 29 requires opaque API ID round trips; the database uses integer identity keys | Tasks 29 and 30 |
| Plane selectors other than `primary` | No current product needs one; the format for multi-plane products is undefined | Revisit if a new product family is added |
| Which flags exclude a pixel from sky estimation | Agreed: rejected bits plus `MP_SOURCE`; not yet coded in the background step | Task 10 (Sainy) |
