# Task 17 findings: statistical thresholding

**Acceptance criterion:** a significance mask from calibrated uncertainty
and a versioned threshold. Blank-sky fixtures meet the noise-tail policy
before significance is shown.

**Owner:** Luvya. **Depends on:** Tasks 15 and 16.
**Code:** `workers/reduction/spherex_reduction/significance_mask.py`.
**Tests:** `tests/test_significance_mask.py` (4, on the Task 15/16 pair).

## Why a separate tail check

Task 16 accepts the difference variance when blank-sky Z has a median near
0 and a robust spread near 1. Both statistics ignore rare outliers on
purpose. A detection threshold, though, lives entirely in the tails: a 1%
sprinkling of ±4.5σ outliers leaves the Task 16 gate open but would flood a
5σ mask with false pixels.

## Method

1. **Noise-tail policy** (provisional, for Sainy to agree). On Task 16's
   blank sky, count pixels with |Z| ≥ 3 and |Z| ≥ 4. Each count may be at
   most 2 × the Gaussian expectation + 10. Otherwise the mask is refused,
   `noise:tail_too_heavy_at_<level>_sigma`.
2. **Threshold** `t17-v1`: Z ≥ 5 is the positive mask (the target is
   brighter, since D = B − kA − c), Z ≤ −5 the negative mask (fainter).
   Every mask records the threshold, its version and the tail counts.
3. Grouping masked pixels into candidates is Task 18's residual mode.

## Results (constructed pair)

| Check | Result |
| --- | --- |
| Blank-sky tails | 229 pixels beyond 3σ (212 expected), 5 beyond 4σ (5.0) |
| New source | in the positive mask only |
| Faded star | in the negative mask only |
| Masked blank pixels | 0 (Gaussian expectation about 0.05) |
| 1% outliers at ±4.5σ | Task 16 still open; mask refused at 3σ |
| Variance not qualified | refused with Task 16's reason |

**Found while building it.** The tail check showed Task 16's blank sky was
biased: cutting single input pixels above 3σ removed the difference's own
noise peaks (99 pixels beyond 3σ against 208 expected). Task 16 now finds
sources in 3 × 3 box averages above 5σ.

## Results (real December M101 pairs)

The first real pairs to reach Task 17 (Task 14 and 16 findings) pass the
tail check, and masking at 5σ gives:

| Pair, box | Positive pixels | Negative pixels | Where |
| --- | ---: | ---: | --- |
| 8 h, 300 px | 2 | 26 | |
| 8 h, 400 px | 5 | 21 | |
| 8 h, 600 px | 12 | 102 | every one a single pixel; 101 of the 102 negative and 11 of the 12 positive on a star (reference > 10σ) |
| 94 h, 400 px | 11 | 96 | every one a single pixel; 95 of 96 negative and 10 of 11 positive on a star |

These are not real changes. They are star peaks where the matched reference
stays slightly more peaked than the target (Task 14 findings, Limits): a
consistent shape difference that the variance cannot absorb. No masked
group is larger than one pixel, and only one pixel of each sign per pair
sits off a star.

## Limits

- On real pairs the mask holds about 100 single star-peak pixels (above).
  Task 18 must reject single pixels on known stars, or Task 14 must remove
  the peak mismatch, before candidates come from real data.
- Pixels are tested one at a time. Correlated noise from the matching
  kernel makes neighbouring pixels cross together; Task 18 groups them.
