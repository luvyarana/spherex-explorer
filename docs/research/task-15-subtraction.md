# Task 15 findings: gated image subtraction

**Acceptance criterion:** compute B minus scaled A using verified input
uncertainty and matched inputs. Confirm the sign on a brightening. Task 16
qualifies the difference variance before significance is released.

**Code:** `workers/reduction/spherex_reduction/difference.py`.
**Tests:** `tests/test_difference.py` (4, on constructed pairs).

## What it computes

D = B − kA − c, on the common grid, where B is the target (later image), A
the reference after Task 14 matching, k the fitted flux scale and c the
background offset. A source that brightened is **positive**, one that faded
is **negative**. Pixels masked in either input are NaN in D.

## The three gates

`subtract(grid, suitability, alignment, match)` takes the three earlier
decisions as **required arguments**, so a difference cannot be formed
without them. The first closed one stops it with `SubtractionRefused` and a
reason of the form `gate:reason`:

| Gate | From | Example refusal |
| --- | --- | --- |
| Suitability | A1, before any processing | `suitability:passband_mismatch` |
| Alignment | A11, held-out stars after refinement | `alignment:residual_too_large` |
| PSF and scale matching | Task 14, held-out stars and injections | `psf_match:psf_residual_too_large` |
| Input uncertainty | both matched inputs carry variance | `input_uncertainty:missing_variance` |

## What it hands to Task 16

The result keeps the matched reference and target (with their variances
and masks), k with its uncertainty, c, the grid ID, both archive IDs, and
the Task 14 and A11 diagnostics (kernel, residuals, limits). Task 15
releases **no significance**: Task 16 propagates the difference variance
(including the kernel's noise correlation and k's uncertainty) and
qualifies it on blank sky first.

## Results

**Constructed pair** (81 stars, reference FWHM 2.0 px, target 2.6 px,
k = 1.1, c = 0.05), with one source added only to the target and one faint
star present only in the reference:

| Check | Result |
| --- | --- |
| New source (flux 3.0) | D = **+3.00**: positive, as a brightening |
| Vanished star (k × 0.85 = 0.94) | D = **−0.96**: negative, as a fading |
| Unchanged stars | median residual under 2% of their flux |
| Masked pixels in either input | NaN in D, excluded from `valid` |
| Each gate closed in turn, and an input without variance | refused with that reason |

**Real l2b-v20 pair:** refused at the first gate,
`suitability:passband_mismatch`. A11 alignment was open; Task 14 would also
have closed (`psf_residual_too_large`). No difference image is produced for
this pair, as intended.

## Limits

- The difference is held in memory. Writing it as a `difference_fits`
  artifact is left for Task 16, so the file can carry the variance plane
  and provenance together.
- No real pair has yet passed all three gates; the sign and cancellation
  are shown on constructed images only.
