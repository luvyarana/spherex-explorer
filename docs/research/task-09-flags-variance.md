# Task 9 Variance and Quality Mask Findings

SPHEREx Level 2 files document their own flag bits in the FLAGS header, so
the mask is built from each file's header rather than a hard-coded table.
About 3% of pixels are unusable; most flagged pixels are not bad, because
`MP_SOURCE` alone marks about 20% of the image. The rules below are
implemented in `workers/reduction/spherex_reduction/quality.py` and tested in
`tests/test_quality.py`.

## Files examined

The two l2b-v20 D2 exposures used for [Task 5](task-05-wcs-findings.md),
`level2_2025W17_4B_0001_1D2` and `_2D2`. Each has 2040 × 2040 = 4,161,600
pixels. Sainy's [Task 4 audit](task-04-fits-structure.md) shows the same
IMAGE, FLAGS and VARIANCE layout in DR1 (l2b-v27) files.

## The arrays

| Extension | Type | Unit | Meaning |
| --- | --- | --- | --- |
| `IMAGE` | float32 | MJy/sr | Calibrated surface brightness |
| `VARIANCE` | float32 | (MJy/sr)² | Variance of each `IMAGE` pixel |
| `FLAGS` | int32 | none | One bit per condition, documented by `MP_*` header keywords |

The code keeps three noise quantities apart: variance `V`, standard
deviation `σ = √V` (same unit as `IMAGE`) and weight `w = 1/V`. The median
`σ` is 0.0179 MJy/sr in both files.

## Flag bits and the default policy

| Bit | Header name | Header description | 1D2 pixels | 2D2 pixels | Default |
| ---: | --- | --- | ---: | ---: | --- |
| 0 | `MP_TRANSIENT` | Transient detected during SUR | 19,334 | 16,038 | Reject (under review) |
| 1 | `MP_OVERFLOW` | Overflow detected during SUR | 279 | 332 | Reject |
| 2 | `MP_SUR_ERROR` | Error in onboard processing | 12,843 | 11,016 | Reject |
| 4 | `MP_PHANTOM` | Phantom pixel | 0 | 0 | Reject |
| 5 | `MP_REFERENCE` | Reference pixel | 0 | 0 | Reject |
| 6 | `MP_NONFUNC` | Permanently unusable | 1,789 | 1,789 | Reject |
| 7 | `MP_DICHROIC` | Low efficiency due to dichroic | 0 | 0 | Keep |
| 9 | `MP_MISSING_DATA` | Onboard data lost | 0 | 0 | Reject |
| 10 | `MP_HOT` | Hot pixel | 1 | 1 | Reject |
| 11 | `MP_COLD` | Anomalously low signal | 1,153 | 1,172 | Reject |
| 12 | `MP_FULLSAMPLE` | Pixel full sample history is available | 240 | 272 | Keep |
| 14 | `MP_PHANMISS` | Phantom correction was not applied | 0 | 0 | Reject |
| 15 | `MP_NONLINEAR` | Nonlinearity correction cannot be applied reliably | 0 | 0 | Reject |
| 17 | `MP_PERSIST` | Persistent charge above threshold | 1,532 | 2,956 | Reject |
| 19 | `MP_OUTLIER` | Pixel flagged by Detect Outliers | 105,735 | 104,745 | Reject |
| 21 | `MP_SOURCE` | Pixel mapped to a known source | 822,376 | 825,292 | Keep |

"SUR" is sample-up-the-ramp: the detector is read many times during an
exposure and the signal is fitted to the ramp of samples.

- **Kept bits** describe a pixel rather than damage it. `MP_SOURCE` is on
  19.8% of pixels; rejecting it would remove every star, including targets.
- **Any set bit the header does not document is rejected.** None occur in
  these files.
- **`MP_TRANSIENT` is the open decision.** A transient (for example a cosmic
  ray) seen during the ramp may already be handled by the ramp fit. Rejecting
  it is the conservative default; 4,779 (1D2) and 3,657 (2D2) pixels, about
  0.1%, are rejected by this bit alone. The policy is a parameter, so changing
  it does not change the code.

## Result

| | 1D2 | 2D2 |
| --- | ---: | ---: |
| Pixels with any flag set | 22.67% | 22.68% |
| Rejected by flags | 126,345 (3.04%) | 123,091 (2.96%) |
| Non-finite `IMAGE` or `VARIANCE`, or `VARIANCE` ≤ 0 | 120 | 122 |
| … of which not already rejected by flags | 0 | 0 |
| Valid pixels | 96.96% | 97.04% |

Every pixel with a missing value is already flagged in these files. The code
still checks values directly, so a missing value cannot slip through if a
future product flags it differently.

## Invalid samples never become zero noise

A pixel is valid only if its `IMAGE` and `VARIANCE` are finite, its
`VARIANCE` is strictly positive, and its flags pass the policy. For an invalid
pixel the code returns variance and `σ` as NaN and weight as exactly 0:

- NaN `σ` cannot be mistaken for a perfect measurement, and any arithmetic
  that uses it by accident yields NaN rather than a silent wrong number;
- weight 0 removes the pixel from every weighted sum and mean.

Zero or negative variance is treated as invalid, never as "no noise". The
input arrays are never modified.

## Interface with the FITS reader (task 8)

The functions take a FLAGS header and plain NumPy arrays, so they do not
depend on how the file is read. Task 8's reader needs to supply `IMAGE`,
`VARIANCE` and `FLAGS` with the same shape, and the FLAGS header (for the
`MP_*` keywords). The l2b-v20 `PSF` cube and DR1 `EPSF` table difference
found in Task 4 does not affect these three extensions.

## Open points

- Agree the default policy with Sainy, in particular `MP_TRANSIENT`.
- Check the SPHEREx Explanatory Supplement's flag descriptions for any bit
  whose header text is ambiguous.
- Repeat the counts on a DR1 (l2b-v27) file; the bit map is expected to be the
  same.
