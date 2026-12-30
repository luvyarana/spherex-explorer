# Task 36 Classical V1 validation record

This baseline exercises science code at commit
`48b056da647a1abccd73d05ddf756ab698a9f3a8` using Python 3.12.
Run the checks again on the final release revision.

## Pinned input evidence

The [Task 20 manifest](data/task20-inputs.json) records all four DR1
archive IDs and their SHA-256 values. The local Ophelia pair was also hashed
for the Python suite and independent image injection rerun.

| Ophelia exposure | SHA-256 |
| --- | --- |
| `2025W31_1A_0538_4D2` | `13989edb5d549bbceb85f5b88aa2082ee7039e3ae856586170f91fb69095e840` |
| `2025W31_2A_0552_1D2` | `42583d0efe95e50e62e305eabc9c99c2f6abedb7dde5b389274a5de7104a6916` |

## Reproduced studies

- [Task 20](task-20-initial-detection.md): ran the documented injection
  command on the four pinned DR1 frames. The regenerated CSV matched
  the committed table byte for byte.
- [A22](task-a22-variability.md): ran the documented calibration study
  with seed 22024 and 20,000 trials per setting. The regenerated CSV
  matched the committed table byte for byte.

- [A15](task-a15-motion-sensitivity.md): reran the independent-image
  study on the pinned Ophelia pair with seed 15017 and 200 trials per
  setting. Detection, association, and in-window fit counts matched
  across all 12 cells. The CSV differs in the final digits of fitted
  rate errors and in one coverage count. At SNR 6 and 1,000 arcsec
  displacement, 95% interval coverage changed from 162/163 to 163/163.
  The current epoch detection code adds an astrometric floor in
  quadrature. A controlled rerun at the same revision with only
  `floor_arcsec=0` restored 162/163 in that cell. This identifies the
  default floor as the cause of the coverage change in this rerun.
  The comparison exercises integer detection peaks and leaves formal
  calibration for real fitted centroids to their dedicated studies.

## Python suite

Ran `python -m pytest -q` with Python 3.12, the Ophelia pair configured
through `SPHEREX_OPHELIA_DR1_DIR`, and the August 3 frame configured through
`SPHEREX_OPHELIA_DR1_FITS`. **455 passed, 19 skipped, one warning.**
The optional l2b-v20 FITS and database fixtures were not configured.

## Real-pair suitability

Ran `assess_pair(summarize_exposure(a), summarize_exposure(b))` on the
full shared sky of two cached DR1 pairs from the pinned input set.

| Pair | Separation | Points sampled | Usable in both | A1 difference |
| --- | ---: | ---: | ---: | --- |
| Ophelia `0538_4D2` / `0552_1D2` | 81.33 h | 3,840 | 93.65% | Refused |
| `0346_1D2` / `0065_1D2` | 123.92 h | 1,297 | 91.83% | Refused |

Both pairs returned `passband_mismatch`, with zero sampled passband
compatibility and direct tracking available as a fallback. Alignment,
PSF matching and significance qualification were skipped for these
pairs because the A1 prerequisite failed. The December M101 pairs in the
[Task 16 findings](task-16-difference-noise.md) are evaluated separately below.

## Release evidence still needed

The fixture and injection results apply to their recorded conditions.
A release run still needs the integrated job flow, a record of the real
pair suitability and difference significance decisions on the release
revision, and explicit classification of skipped or unsupported modes.
Real stable-star calibration and blind real-field track purity remain
open scientific validation work.


## December M101 difference gates

Run `PYTHONPATH=workers/reduction python -m scripts.validate_m101_difference "$reference" "$target" --size 400`
with the public IRSA DR1 FITS products listed below. Repeat with `--size 200`.
The runner uses strict square cutouts centred at ICRS (210.8023°, 54.3489°).
Suitability uses cones of 0.25° and 0.50° for the respective cutouts.

| Reference / target | Pixels per side | A1 | First refusal |
| --- | ---: | --- | --- |
| 0223_1D2 / 0306_1D2 | 200 | Allowed | Alignment had five held-out stars |
| 0223_1D2 / 0306_1D2 | 400 | Allowed | PSF residual χ² = 6.43. Alignment passed at 0.090 px with 30 held-out stars |
| 0005_1D2 / 0129_1D2 | 200 | Allowed | Alignment had too few stars |
| 0005_1D2 / 0129_1D2 | 400 | Allowed | Target lacks full strict cutout coverage |

Significance stays disabled in all four configurations. The focused
difference, matching and alignment suite had 30 passed and one skipped
optional FITS test.

| FITS product | SHA-256 |
| --- | --- |
| level2_2025W50_1A_0005_1D2_spx_l2b-v27-2026-209.fits | a66ca08a8d996ac973c8ca0f793757b96c2822896426a1eef1416f573b0f464d |
| level2_2025W50_1A_0223_1D2_spx_l2b-v27-2026-209.fits | eb95684e4670c101869c12e2d962b2e8a205aaefb90e24a8da980745c12f02a5 |
| level2_2025W50_1A_0306_1D2_spx_l2b-v27-2026-209.fits | 51a32fefe5645207737de68ced0c9cf4f6d2df13933e35ba4ab3cada3b7f4551 |
| level2_2025W50_2A_0129_1D2_spx_l2b-v27-2026-210.fits | 2ac97ab2620c0f59d5db1904ce54b79652bf69fb527f7e62bf11030fd63d2637 |

---

## Updated Release Validation Record (2026-12-02)

### Environment & Revisions

- **Python:** 3.12.16
- **Database:** PostgreSQL 17 (disposable test instance, schema v2.2 applied)
- **Scientific suite (`feat/task-36-validation` @ `5b6e3fa`):** `460 passed, 14 skipped, 1 warning` with `SPHEREX_OPHELIA_DR1_FITS`, `SPHEREX_OPHELIA_DR1_DIR`, and `SPHEREX_TEST_DATABASE_URL` configured. The 14 skipped tests require the optional `l2b-v20/6.4+psffix1` M101 sample pair (`SPHEREX_SAMPLE_FITS`, `SPHEREX_SAMPLE_FITS_2`).
- **Task 30 (`feat/task-30-api` @ `12d3637`):** PostgreSQL adapters for observations, sources, provenance, candidates/tracks, source spectra/light curves, and candidate reviews verified (`16 passed` in API + PostgreSQL integration suite; `420 passed, 19 skipped` overall).
- **Task 31 (`feat/task-31-postgres-worker` @ `d050a10`):** Concurrent job claims (`FOR UPDATE SKIP LOCKED`), lease expiration/reclaim, stale-worker fencing, heartbeat lease renewal, retry/error classification, atomic publication, and HTTP-to-worker ingest workflow verified against PostgreSQL 17 (`6 passed` in worker + HTTP-to-worker integration tests; `423 passed, 19 skipped` overall before final merge).

### Dependency Status

| Dependency | Status | Notes |
| --- | --- | --- |
| Task 20, A15, A18, A21, A22 | Merged on `main` | Reproducible; A22 real stable-star calibration remains open |
| Task 30 (`feat/task-30-api`) | Ready for review (`12d3637`) | Production DB adapters verified; comparison/measurement submission awaits A25 |
| Task 31 (`feat/task-31-postgres-worker`) | Ready for review (`d050a10`) | Ingest worker lifecycle verified; comparison/measurement execution belongs to A25 |
| A25 (comparison/measurement worker) | Not implemented | **Release blocker** for end-to-end comparison and measurement jobs |
| Task 35 (API integration suite) | Not implemented | **Release blocker** for full application sign-off |

### Real-Data Ophelia Direct Track Reproduction

Command:

```sh
PYTHONPATH=workers/reduction python -m scripts.validate_ophelia_direct_track \
  data/raw/ophelia/level2_2025W31_1A_0538_4D2_spx_l2b-v27-2026-222.fits \
  data/raw/ophelia/level2_2025W31_2A_0552_1D2_spx_l2b-v27-2026-225.fits
```

- **Fitted rate:** east `22.5462 arcsec/hr`, north `5.8887 arcsec/hr`, total speed `23.3025 arcsec/hr` (MOST reference `23.2797 arcsec/hr`, difference `0.0228 arcsec/hr`).
- **Status:** `prediction_seeded_real_object_track`, `track_provisional: true`, `degrees_of_freedom: 0` (2 epochs).
- **Caveat:** Nearest full-frame integer peak to known MOST coordinates; not a blind search or calibrated centroid fit.

### Supported vs. Unsupported Modes

- **Supported:** FITS ingestion, WCS & spherical footprint persistence, quality masking & preprocessing, direct source detection, synthetic injection, cross-epoch association & provisional 2-epoch motion fitting, calibrated forced photometry / spectra / light curves, PostgreSQL ingest worker lifecycle, FastAPI read/ingest/review endpoints.
- **Unsupported / Blocked:** Difference-image significance on `passband_mismatch` or failed alignment/PSF gates (disabled by design); automated worker execution of `comparison` and `measurement` jobs (blocked on A25).

---

## December M101 pairs in the comparison worker (2026-12-30)

Decision D2 asks for this record when a pair passes every gate. It replaces
the first refusals in the table under "December M101 difference gates" for the
0223/0306 pair: Task 14 gained its pixel kernel and error terms after those
runs, and the pair now passes.

The worker's own code (`difference_mode.py` at `e85d4b7`, pipeline 0.1.0) ran
on square cutouts centred at ICRS (210.8023°, 54.3489°), with the FITS files
and SHA-256 values listed above. Star residuals are the held-out stars after
the A11 shift, in pixels.

| Reference / target | Apart | Cutout | First refusal | Stars | Median | p95 | Blank-sky median Z | Scatter Z | Residuals at 5σ |
| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0223_1D2 / 0306_1D2 | 8.1 h | 20′ | `alignment:too_few_stars` | 5 | 0.053 | 0.114 | | | |
| 0223_1D2 / 0306_1D2 | 8.1 h | 30′ | none | 16 | 0.046 | 0.189 | 0.037 | 0.967 | 0 |
| 0223_1D2 / 0306_1D2 | 8.1 h | 40′ | none | 28 | 0.049 | 0.162 | 0.011 | 0.957 | 1 |
| 0005_1D2 / 0129_1D2 | 94.5 h | 20′ | `alignment:too_few_stars` | 2 | 0.077 | 0.119 | | | |
| 0005_1D2 / 0129_1D2 | 94.5 h | 30′ | `psf_match:too_few_stars` | 10 | 0.072 | 0.232 | | | |
| 0005_1D2 / 0129_1D2 | 94.5 h | 40′ | `coverage:incomplete_cutout` | | | | | | |

The one residual is a single pixel at Z = +5.9 with the spike flag. It is not a
source: the reference has a lone pixel at -10.6 sigma there, and the target
shows plain sky (0.6 sigma).

**Open point for release.** The A11 gate limits the robust scatter to 0.10
pixel. Decision D3 limits the median to 0.10 and the 95th percentile to 0.25
pixel, so a pair can open the gate and still miss D3. The same pair does so in
the runner's 400-pixel box (30 stars, median 0.061, p95 0.267). Both cutouts
that pass above meet D3. With about 30 stars, the 95th percentile rests on one
or two of them.
