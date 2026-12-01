# Task 13: WCS-based image alignment

**Acceptance criterion:** grid selection is deterministic; single-image and
no-overlap cases are handled; incomplete coverage is masked.

**Code:** `workers/reduction/spherex_reduction/alignment.py`.
**Tests:** `tests/test_alignment.py`, 17 tests (one on real files).

## How it works

| Step | What happens |
| --- | --- |
| Grid | The native pixel grid of the **reference**, input 1 of the comparison (the order A2 stores). The same inputs always give the same grid; only the reference decides it. `Grid.grid_id` is a SHA-256 of the WCS cards and shape, for provenance. |
| Reference | Never resampled. Its pixels, and detections measured on them, stay on their native grid (A4). |
| Other inputs | Each reference pixel centre goes to the sky through the reference WCS, and back into the input through the input's WCS (SIP distortion included, inverse accurate to 4 × 10⁻⁷ px). The four surrounding input pixels are combined with bilinear weights *w*: science = Σ *w s*, variance = Σ *w*² *v*. |
| Masking | A pixel is masked (NaN, `valid = False`) if it lands off the input image (incomplete coverage) or uses any unusable input pixel: rejected by the quality policy, or with non-finite science or variance. |
| Special cases | One input: status `single_image`, nothing resampled. No input overlapping the reference (A10 footprints, threshold 10⁻⁶ deg²): status `no_overlap`, the other inputs fully masked. A single disjoint input in an otherwise aligned comparison is masked. |

Positions on an exact edge, or an exact pixel, get 10⁻⁶ px of slack
(`EDGE_SLACK_PIX`). Without it, round-trip noise of about 10⁻¹² px drops the
edge rows of an identical grid, or gives a neighbour a tiny weight, and with
it that neighbour's mask.

## Results

| Test | Result |
| --- | --- |
| An image onto its own grid | Unchanged, nothing masked |
| Shift by 5 pixels | Pixels moved exactly; the 5 uncovered columns masked |
| Shift by half a pixel | A linear sky gradient reproduced exactly; variance halved (0.5² + 0.5² = 0.5) |
| Rotation by 33° | Constant sky stays constant; corners outside masked; variance between ¼ and 1 of the input |
| Across RA 0 | Aligned; the expected 24 or 25 columns covered |
| One bad input pixel, half-pixel shift in both axes | Exactly the 4 output pixels that use it are masked |
| Grid choice | Same with the targets reordered or rebuilt; changes only with the reference |

**Real data**: 2D2 resampled onto the grid of 1D2, the two-minutes-earlier
exposure of the same detector:

| Quantity | Value |
| --- | --- |
| Time to align | 1.0 s for 2040 × 2040 |
| Reference pixels landing on 2D2 | equal to A10's footprint overlap, 94.3%, within 0.2% |
| Valid in both after quality masking | 82.1% |
| Median difference where both are valid | −0.0033 MJy/sr |
| Robust scatter of difference / √(var₁ + var₂) | 1.10 |

## What this leaves for later tasks

- **Correlated noise.** Interpolation correlates neighbouring output
  pixels. The variance is right pixel by pixel, but sums over many pixels
  need the covariance (task 16).
- **Scatter above 1.10.** On the real pair, the normalized difference
  scatters 10% more than the variances predict, with a small offset
  (median −0.15σ). Expected causes are stars that do not cancel exactly
  (PSF differences, task 14), a slightly different sky level, and the
  correlated noise above. Task 16 must pass its blank-sky criterion,
  |median Z| ≤ 0.10, before significance is shown, so this is its input.
- **Refinement.** Alignment uses only the WCS. A11 checks it with
  held-out stars and refines it if needed.
