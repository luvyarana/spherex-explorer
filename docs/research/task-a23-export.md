# A23 findings: exporting scientific measurements

**Acceptance criterion:** exported values, flags, units, input hashes and
parameters match stored records; display transforms do not modify
measurements.

**Code:** `workers/reduction/spherex_reduction/measurement_export.py`.
**Tests:** `tests/test_measurement_export.py` (7 unit tests, and one
integration test against PostgreSQL v2.2).

## What an export is

`export_measurements(db, kind, public_id, out_dir)` exports every stored
measurement of one **source** (fixed) or one **track** (moving object) into a
directory with two files:

| File | Contents |
| --- | --- |
| `measurements.csv` | One row per `source_measurement`, in observation-time order. 23 columns: public IDs, archive ID, UTC time, band, plane, method, position, aperture, `value_status`, flux and uncertainty, unit, upper-limit fields, wavelength and its source, quality flags |
| `manifest.json` | Format version (`1.0`), software version, target, every column with its type and unit, the CSV's SHA-256 and row count, the jobs (type, parameters, execution signature) and every input observation with its archive ID and SHA-256 |

## Rules

| Rule | How |
| --- | --- |
| Values exactly as stored | Floats are written in Python's shortest round-trip form (`repr`), so reading the CSV back gives the same 64-bit value. The tests compare the raw bytes |
| Gaps stay visible | Masked and no-coverage rows are exported with an empty flux and their `value_status` (decision 3) |
| Units are explicit | The manifest gives each column's unit; flux is µJy (decision 2), and `flux_unit` is copied from the row too |
| Times in UTC | Written as ISO 8601 with a `Z`; a time without a timezone is refused |
| Traceable inputs | The inputs are the observations of the jobs that produced the rows. An export is refused if any lacks a SHA-256, as in task 29 |
| Tamper check | `read_export` refuses a CSV whose SHA-256, columns, row count or format version do not match the manifest |
| No display transforms | The export reads only stored records. A display stretch (task 11) changes how an image looks, never a measured value, and the manifest says so |

Exports are per source or per track. Other kinds (detections, residuals) are
refused: they are evidence, not measurements.

## Results

**Integration test** (PostgreSQL 17, schema v2.2): a source with three
measurements on two hashed observations, including a masked row and a
3σ upper limit. Every exported value, flag, unit and status equals the
stored row, rows come out in time order, and the manifest lists the job's
parameters and both input hashes. Unknown kinds, unknown targets and an
input without a SHA-256 are refused.

**Real l2b-v20 pair**: the A19 star measured on both exposures, stored as
two rows, then exported.

| Exposure | Wavelength (µm) | Exported flux (µJy) |
| --- | ---: | ---: |
| 1D2 | 1.3685 | 31,142.7 ± 199.1 |
| 2D2 | 1.4009 | 30,937.9 ± 199.1 |

Both rows read back bit-identical to the measured values, and the manifest
names the two files' real SHA-256s and the aperture parameters.

## Limits and next steps

- Light curves (A21, Sainy) and variability (A22) are not built yet. Their
  exports will reuse this format: a light curve is these rows grouped by
  band, which A21 decides.
- Track review evidence (A14) and cross-spectrum comparison (A20) are added
  to exports only once they exist and pass their own checks (tracker).
- The software version is the package version (`0.1.0`). Recording the git
  commit as well would pin the exact code; that belongs with the run
  manifest work.
