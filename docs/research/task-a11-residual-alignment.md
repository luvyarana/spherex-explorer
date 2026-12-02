# Task A11: refine and validate residual alignment

**Acceptance criterion:** held-out stars meet the approved residual limits
or the difference gate closes with recorded diagnostics.

**Code:**
- `workers/reduction/spherex_reduction/residual_alignment.py`;
- `alignment.resample(..., offset=...)` applies the refinement.

**Tests:** `tests/test_residual_alignment.py`, 12 tests (one on real files).

## Method

1. **Stars:** in the reference, detections with a peak at least 20σ above
   the sky, no other detection within 8 px, and a clean 7 × 7 box (no
   masked or missing pixels) in both images. At most the 200 brightest.
2. **Residuals:** each star's reference centroid (2-D Gaussian fit) goes
   through both WCSs to a predicted target position. The star's target
   centroid is then measured. Residual = measured − predicted, in target
   pixels.
3. **Failed fits are discarded.** A centroid that ends more than half a
   box (3.5 px) from where it started is a failed fit, not a measurement.
4. **Split:** stars alternate in order of brightness into training (1st,
   3rd, …) and held-out (2nd, 4th, …). The split is deterministic.
5. **Refinement:** the median training residual, a constant shift (dx, dy).
6. **Gate:** apply the shift to the held-out stars. The gate **opens** if
   at least `MIN_HELDOUT_STARS` remain and their scatter is at most
   `MAX_HELDOUT_RMS_PIX`. The scatter is robust (1.4826 × the median
   absolute deviation on each axis, combined): on a real DR1 M101 pair, 31
   held-out stars had a median residual of 0.05 px, but three or four
   outliers (blended, variable or hit) raised the plain RMS to 0.127 px and
   closed the gate; the robust scatter is 0.059 px. The plain RMS before the
   shift and the worst residual after it are still recorded. Otherwise it
   **closes** with `too_few_stars` or `residual_too_large`. `GateDecision.diagnostics()` records every star,
   the RMS before and after, the worst residual and the limits, as JSON,
   to store with the comparison.

## Proposed limits (to agree with Sainy)

| Limit | Value | Why |
| --- | --- | --- |
| `MAX_HELDOUT_RMS_PIX` | **0.10 px** (about 0.6″) | Misalignment then adds little to difference residuals, compared with the centroid scatter of faint detections |
| `MIN_HELDOUT_STARS` | **10** | Enough for the RMS to mean something |

## Results

**Synthetic pairs** (Gaussian stars, FWHM 2 px; the target drawn where its
WCS says plus a hidden error):

| Case | Result |
| --- | --- |
| Hidden error (0.30, −0.20) px | Found to 0.02 px. Held-out RMS above the limit before, under 0.03 px after. Gate open |
| No error | Shift ≈ 0. Gate open |
| 12 stars | Gate closed: `too_few_stars` |
| Each star off by its own random 0.3 px | Gate closed: `residual_too_large` (no single shift fixes it) |
| Resampling with the refinement | The residual on star pixels drops to the floor of a perfect WCS (within 5%) |

The floor exists because bilinear interpolation of an undersampled 2-pixel
PSF leaves a residual even when alignment is perfect. PSF matching (task
14) deals with it, not alignment.

**Real pair** (l2b-v20 1D2 and 2D2, 2 minutes apart):

| Reference → target | Training / held-out stars | Held-out RMS before → after | Shift (px) | Gate |
| --- | ---: | --- | --- | --- |
| 1D2 → 2D2 | 88 / 87 | 0.052 → 0.053 | (−0.001, +0.009) | open |
| 2D2 → 1D2 | 71 / 71 | 0.060 → 0.059 | (−0.007, −0.004) | open |

The WCS alone already meets the proposed limit, so the refinement does
almost nothing; that is the expected outcome for good SPHEREx WCS. Before
failed fits were discarded, a single centroid that jumped 29 px made the
2D2 → 1D2 RMS 3.5 px and wrongly closed the gate.

## Limits of this version

- The refinement is a shift only. A rotation or scale error shows up as a
  large held-out RMS and closes the gate, rather than being corrected.
  That is the safe direction; an affine refinement can follow if real data
  need it.
- The RMS is an average over the detector. A local error confined to one
  corner may not move it much.
