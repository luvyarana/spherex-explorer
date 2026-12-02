# Task 16 findings: difference variance and blank-sky qualification

**Acceptance criterion:** propagate the difference variance and qualify it
on blank sky before any significance is released.

**Owner:** Luvya (taken over from Sainy on 2 Dec, with Task 14).
**Code:** `workers/reduction/spherex_reduction/difference_noise.py`.
**Tests:** `tests/test_difference_noise.py` (8, on the Task 15 constructed pair).

## Method

1. **Variance.** var(D) = var(B′) + k² var(A′) + (A′ − sky)² σ_k², where A′
   and B′ are the matched inputs from Task 14 (a smoothed input's variance
   was already convolved with the squared kernel) and σ_k is the flux-scale
   uncertainty. Only light above the sky carries k's error: c is fitted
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
| Blank pixels | 79,840 |
| Median Z / robust scatter | −0.011 / 0.986: **open** |
| New source | Z > 20 |
| Aperture-sum scatter | 1.36 over 200 apertures (pixels 0.99): the kernel's correlated noise |
| Matched variances understated ×0.4 | refused, `scatter_out_of_range` |
| A 0.3σ background left in D | refused, `offset_too_large` |
| Only a 20 × 20 px corner valid | refused, `too_little_blank_sky` |
| FITS artifact | round-trips D, variance, mask and provenance |

**Real data: no pair reaches Task 16 yet.** The DR1 M101 pair (`0346_4` /
`0584_2`, detector 2, l2b-v27/7.0.5) was run through the whole chain on
cutouts around the nucleus:

| Box | A1 passband match | A11 stars (train + held out) | Task 14 | Task 15 |
| --- | ---: | --- | --- | --- |
| 120 px | 82% | 1 + 1 | too few stars | refused, `suitability:passband_mismatch` |
| 200 px | 68% | 5 + 5 | too few stars | refused, same |
| 300 px | 53% | 10 + 9 | too few stars | refused, same |
| 500 px | 45% | 23 + 22, residuals too large | χ² 6.2, k = 0.954 | refused, same |

Where the passbands match (within about 0.1° of the nucleus, A1) there are
too few isolated stars to check alignment and PSF matching; where there are
enough stars, the passbands differ. The l2b-v20 pair is refused for the
same reason, and the five Ophelia exposures never repeat a passband at one
sky position.

**Searching all 52 DR1 detector-2 images of M101** (May and December 2025,
headers only) for pairs whose passbands match over a whole region:

- May against December pairs match at the nucleus (97.8% band overlap for
  `0176_4` / `0650_3`) but the second pass is rotated by about 180°, so
  the wavelength maps run opposite ways and only a strip matches (15% of a
  120 px box, 4% of 800 px). A1 refuses, as it should.
- Two December revisits with nearly the same pointing match over 100% of a
  0.25° region: `0223_1` / `0306_1` (8 h apart, M101 on the same pixel) and
  `0005_1` / `0129_1` (94 h). **A1 allows differencing** on boxes up to
  600 px (8 h) and 400 px (94 h). The next gates close:

| Pair | Box | A11 held-out RMS (limit 0.10 px) | Task 14 |
| --- | --- | --- | --- |
| 8 h | 250–600 px | 0.11–0.14 px, offset ~0.02 px | FWHM 1.18 / 1.49 px, χ² 5.7–7.6 |
| 94 h | 300–600 px | 0.15–0.24 px | χ² 4.9–6.7 |

Two causes are likely, both in the method rather than the data:

1. **A11's limit is at the noise of its own centroids.** The refined offset
   is only ~0.02 px, but two Gaussian centroids per undersampled star
   scatter about 0.1 px, so a 0.10 px held-out RMS is barely reachable.
2. **Task 13's bilinear resampling widens the target.** In the 8 h pair the
   nucleus sits on the same pixel in both images, yet the target's stars
   come out 25% wider: bilinear interpolation smooths an undersampled star,
   and only the target is resampled. Task 14 then sees a PSF mismatch that
   its Gaussian model (a recorded shortcut) cannot remove.

So a real difference is one method change away (A11 centroids or limit,
and a resampling that does not widen undersampled stars), not a data
problem.

## Limits

- The variance qualification is shown on constructed images only.
- The aperture-sum ratio is a single number for the whole image; a full
  covariance model (the kernel's autocorrelation) would give it for any
  aperture.
- Faint sources below the 5σ box cut stay in the blank sky and slightly
  widen the scatter.
