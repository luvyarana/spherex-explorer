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
[Task 16 findings](task-16-difference-noise.md) require separate FITS
inputs and were not rerun here.

## Release evidence still needed

The fixture and injection results apply to their recorded conditions.
A release run still needs the integrated job flow, a record of the real
pair suitability and difference significance decisions on the release
revision, and explicit classification of skipped or unsupported modes.
Real stable-star calibration and blind real-field track purity remain
open scientific validation work.
