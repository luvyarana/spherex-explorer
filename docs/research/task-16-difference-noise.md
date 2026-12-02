# Task 16 findings: difference variance and blank-sky qualification

**Acceptance criterion:** propagate the difference variance and qualify it
on blank sky before any significance is released.

**Owner:** Luvya (taken over from Sainy on 2 Dec, with Task 14).
**Code:** `workers/reduction/spherex_reduction/difference_noise.py`.
**Tests:** `tests/test_difference_noise.py` (8, on the Task 15 constructed pair).

## Method

1. **Variance.** var(D) = var(B′) + k² var(A′) + (A′ − sky)² σ_k² + model
   error, where A′ and B′ are the matched inputs from Task 14 (a smoothed
   input's variance was already convolved with the squared kernel), σ_k is
   the flux-scale uncertainty, and the model error is Task 14's position
   jitter σ_m and profile error f: σ_m² |∇(kA′)|² + σ_m⁴ [(tr H)²/4 + ‖H‖²/2]
   + (f (kA′ − median))². It accounts for the sub-pixel sampling difference
   that no kernel removes from undersampled stars, at star edges and peaks. Only light above the sky carries k's error: c is fitted
   after k as the median of B′ − kA′, so the sky level cancels. Counting the
   sky would, on a DR1 frame with sky 0.40 MJy/sr and σ_k = 3%, overstate
   the noise enough to shrink blank-sky Z to 0.93. The error of the
   background offset c (a median over about 10⁵ pixels) is negligible and
   left out.
2. **Blank sky.** Valid pixels that are not within 3 px of a source in
   either matched input, where a source is a 3 × 3 box average above 5σ.
   An earlier single-pixel 3σ cut also removed the difference's own noise
   peaks: blank-sky pixels beyond 3σ came out at 99 against 208 expected
   (found by Task 17's tail check). With the box cut they are 231 against
   216, and 5 against 5.1 beyond 4σ.
3. **Gate.** On blank sky, Z = D / √var(D) must have |median Z| ≤ 0.10 (the
   criterion set in the Task 13 findings) and a robust scatter between 0.8
   and 1.25, with at least 1,000 blank pixels. Otherwise significance is
   refused with `noise:offset_too_large`, `noise:scatter_out_of_range` or
   `noise:too_little_blank_sky`. All limits are provisional.
4. **Correlated noise.** The matching kernel correlates neighbouring pixels.
   The per-pixel variance stays right, but a sum over an aperture scatters
   more than independent pixels predict. Up to 200 non-overlapping blank
   apertures (radius 1.5 × the broader FWHM) measure that ratio. It is
   recorded for photometry on the difference and is not gated.
5. **Output.** `QualifiedDifference.significance()` returns Z only when the
   gate is open. `write_difference_fits` writes the `difference_fits`
   artifact (DIFF, VARIANCE and VALID planes, plus grid ID, archive IDs, k,
   σ_k, c, the sign convention and the qualification in the header). It
   never overwrites a file. `persistence.insert_artifact` records it as a
   job-level `difference_fits` artifact (no observation, plane `primary`)
   with its SHA-256; the database checks the type, checksum and inputs.

## Results

**Constructed pair** (Task 15 scene: reference FWHM 2.0 px, target 2.6 px,
k = 1.1, c = 0.05, known noise):

| Check | Result |
| --- | --- |
| Blank pixels | 78,657 |
| Median Z / robust scatter | −0.004 / 0.983: **open** |
| New source | Z = 34 |
| Aperture-sum scatter | 1.35 over 200 apertures (pixels 0.98): the kernel's correlated noise |
| Matched variances understated ×0.4 | refused, `scatter_out_of_range` |
| A 0.3σ background left in D | refused, `offset_too_large` |
| Only a 20 × 20 px corner valid | refused, `too_little_blank_sky` |
| FITS artifact | round-trips D, variance, mask and provenance |

**Real data: the first SPHEREx difference that qualifies (2 Dec).** The
December M101 revisits (DR1 l2b-v27, detector 2), after Task 14's pixel
kernel and model-error terms:

| Pair, box | σ_m, f (Task 14) | Blank pixels | Median Z / robust scatter |
| --- | --- | --- | --- |
| 8 h, 300 px | 0.212 px, 0.133 | 8,744 | 0.043 / 0.952: **open** |
| 8 h, 400 px | 0.210 px, 0.180 | 36,291 | 0.030 / 0.962: **open** |
| 8 h, 600 px | 0.193 px, 0.165 | 65,234 | −0.044 / 0.964: **open** |

The 94 h pair at 400 px is now refused by Task 14 (its held-out star peaks
scatter too much), so it no longer reaches Task 16.

How it got here: the May/December pairs fail A1 (opposite wavelength
maps), the earlier DR1 pair `0346_4`/`0584_2` either fails A1 or has too
few stars, and the December revisits first failed A11 (fixed by its robust
scatter) and then Task 14 (fixed by the model-error term).

## Limits

- Blank sky qualifies on real data, but near stars the variance leans on
  Task 14's model-error term, which is fitted, not measured independently.
- The aperture-sum ratio is a single number for the whole image; a full
  covariance model (the kernel's autocorrelation) would give it for any
  aperture.
- Faint sources below the 5σ box cut stay in the blank sky and slightly
  widen the scatter.
