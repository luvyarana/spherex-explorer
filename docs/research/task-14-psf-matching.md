# Task 14 findings: PSF, background and flux-scale matching

**Acceptance criterion:** validate PSF compatibility or fit a common target
PSF before subtraction. Record kernels, masks and uncertainty effects.
Held-out stars and stationary injections meet residual and flux-bias limits
or subtraction is disabled.

**Owner:** taken over from Sainy on 2 Dec, with Task 16, so the
differencing chain (14, 15, 16, 17) has one owner.
**Code:** `workers/reduction/spherex_reduction/psf_matching.py`.
**Tests:** `tests/test_psf_matching.py` (14, on constructed pairs).

## Why matching is needed

Subtracting B − kA only cancels a stationary star if the star looks the
same in both images. If one image is sharper, its stars are taller and
narrower, and the difference leaves a ring even when nothing changed. If
the flux scales differ, every star leaves a positive or negative spot.
Task 14 makes the two images agree first, and refuses when it cannot.

## Method

Inputs: the reference and target on one grid (task 13), with A11's offset
applied. A11's list of isolated common stars is reused, with its
training/held-out split.

1. **PSF.** A 2-D Gaussian is fitted to each training star's 7 × 7 box in
   both images and the median FWHMs are compared. Within 5% they count as
   compatible and no kernel is applied. Otherwise a **pixel kernel** is
   fitted: every kernel value is free, found by linear least squares so
   that the sharper image convolved with it matches the broader one on the
   training stars' 11 × 11 stamps (each stamp with its own background). Each
   star is weighted by 1 / its flux, so every star counts the same. (Weighting
   pixels by 1 / their noise, as at first, let the faint wings set the kernel,
   because a bright star's peak is its noisiest pixel; real star peaks came
   out 12% too bright after matching, and a simulation with bright stars
   shows 10.6%. Equal star weights give +1%.) It is normalised to sum 1 (the flux scale is step 3's job). Its half-width
   is 2σ of the Gaussian that would bridge the two FWHMs, at least 3 × 3.
   A Gaussian kernel, used until 2 Dec, cannot reproduce the blur bilinear
   resampling gives an undersampled star, nor a lopsided PSF.
2. **Uncertainty and masks.** The convolved image's variance is convolved
   with the squared kernel. A pixel becomes unusable when a masked pixel
   lies under kernel values of at least 1% of the peak. (Counting every
   kernel pixel cut the matched reference to 36% of the image on the real
   pair, since about 3% of SPHEREx pixels are flagged.) The result records
   the kernel, its equivalent Gaussian σ (from its second moment), which
   image it was applied to, and its noise factor √ΣK².
3. **Scale and background.** k (B = kA) is a weighted least-squares fit
   through the origin to the training stars' aperture fluxes (local annulus
   backgrounds), with one 3σ clipping pass; its uncertainty comes from the
   fit scatter. The background offset c is the median of B − kA.
4. **Model error.** SPHEREx stars are about one pixel wide. Two exposures
   sample a star at different sub-pixel positions, and once the target is
   resampled that difference cannot be undone by any kernel. The leftover
   behaves like a small random position jitter, so it is modelled the way
   difference imaging models astrometric noise (Zackay, Ofek & Gal-Yam
   2016), to second order so that star peaks are covered as well as star
   edges: an extra variance

   σ_m² |∇(kA′)|² + σ_m⁴ [(tr H)²/4 + ‖H‖²/2] per pixel, H the Hessian of kA′.

   σ_m (pixels) is fitted on the training stars so that their median
   reduced χ² is 1 (0 when noise alone already gives that). It may not
   exceed **0.40 px**: sampling loss alone gives up to 0.20 px for
   Gaussian stars of FWHM 1.2 px, and a genuine PSF mismatch (half the
   stars 1 px off) needs 0.6 px or more.

   The 7 × 7 box is mostly star wings, and a jitter adds little at a
   star's peak, so a **profile error** is added too: (f × (kA′ − median))²,
   a share f of the star's own brightness. f is fitted so that Z at the
   training stars' peak pixels has a robust scatter (1.4826 × MAD) of 1, and
   may not exceed **0.25**: sampling loss alone gives up to 0.09, the real
   pairs 0.13–0.18. Task 16 adds both terms to the difference variance.
5. **Gate.** Subtraction is allowed only when:
   - held-out stars leave at most **2%** of their flux (median), and
   - σ_m ≤ 0.40 px, and
   - f ≤ 0.25, and
   - the held-out stars' median reduced χ² (noise plus model error) is at
     most **3** in every image quadrant with at least 5 held-out stars, so
     that one σ_m cannot hide a part of the image that is badly matched, and
   - Z at the held-out stars' peak pixels scatters by at most **√3 ≈ 1.73**
     (the same limit, for the peaks), and
   - stationary sources injected into both images cancel to within **2%**.

   Otherwise the reason is recorded (`too_few_stars`, `psf_fit_failed`,
   `flux_residual_too_large`, `model_error_too_large`,
   `psf_residual_too_large`, `injection_bias_too_large`) and no matched
   images go to Task 15. All limits are provisional, to agree with Sainy.

## Results

**Constructed pairs** (320 × 320, 169 stars):

| Case | Result |
| --- | --- |
| Reference FWHM 2.0, target 2.6, k = 1.1, c = 0.05 | 5 × 5 kernel, equivalent σ 0.703 px (0.705 expected), k = 1.101, c = 0.050, held-out bias −0.01%, injection bias −0.22%, σ_m = f = 0: **open** |
| Target sharper | kernel applied to the target: open |
| FWHMs 2.2 and 2.25 | no kernel: open |
| 30% of each star 1.8 px to the side | the kernel reaches it (its centroid moves about 0.5 px): open |
| Stars FWHM 1.2, pixel-integrated, 0.22 px apart, target resampled back | σ_m between 0.05 and 0.40, f above 0, held-out χ² ≈ 1, peak scatter within √3: open |
| Same, with 15% of the stars 40× brighter and photon noise | matched peaks within 3% (10.6% too bright with noise-weighted kernel pixels) |
| Same sampling in both | σ_m = 0: open |
| Left half of the stars 1 px off | σ_m above 0.40: **closed**, `model_error_too_large` |
| Left half 0.5 px off | open, but σ_m above 0.2: the cost shows, it is not hidden |
| Only 8 stars | closed, `too_few_stars` |

**Real December M101 pairs** (DR1 l2b-v27, detector 2, A1 and A11 open):

| Pair, box | Gaussian kernel (until 2 Dec) | Now: σ_m, f, held-out χ² / peak scatter | Task 17 masked pixels |
| --- | --- | --- | --- |
| 8 h, 300 px | χ² 5.7: closed | 0.212 px, 0.133, 0.67 / 0.67: **open** | 0 |
| 8 h, 400 px | χ² 6.6: closed | 0.210 px, 0.180, 0.77 / 0.58: **open** | 1 |
| 8 h, 600 px | χ² 7.6: closed | 0.193 px, 0.165, 1.02 / 1.37: **open** | 2, both off stars |
| 94 h, 400 px | χ² 6.7: closed | 0.280 px, 0.050, 1.05 / **2.22**: closed, `psf_residual_too_large` | – |
| 94 h, 300 px | too few stars | too few stars | – |

The 94 h pair at 400 px has about 20 training stars; its held-out peaks
scatter beyond the limit, so it is refused rather than trusted. The first
version of the model error (σ_m only, pixel-weighted kernel) opened it but
left about 100 single masked pixels on star peaks in every real mask.

A pixel kernel alone did not help on real data (χ² 4.8–13): the problem is
sampling, not the kernel's shape. Resampling both images half-way did not
help either (χ² 9.7–15). The 8 h pair is offset by a steady 0.22 px, which
is too much to skip resampling and fail A11 instead. The 8 h pair now
reaches Tasks 15–17 at every box (see the Task 16 and 17 findings).

Sainy's independent runner (`scripts/validate_m101_difference.py`, Task 36
release validation, merged in #33 before this change) recorded the 8 h pair
at 400 px as refused by Task 14 with χ² 6.43. Run on this change, it gives
Task 14 open (σ_m 0.209 px, f 0.179, held-out peak scatter 0.74) and Task
16 open (median Z 0.002, scatter 0.96). At 200 px it still stops at A11 (too few stars). The
Task 36 table predates this change.

## Limits and next steps

- One kernel and one σ_m for the whole image. The σ_m cap and the quadrant
  check close the gate on gross problems; milder ones raise σ_m, which
  lowers the sensitivity near stars. Fitting per ePSF zone (epsf.py) would
  avoid that cost.
- **Sensitivity on stars.** The model-error variance is largest at star
  edges and peaks. With f ≈ 0.15, a change sitting on a star's peak must be
  about 0.75 × that peak's brightness to reach 5σ. Changes away from stars
  are unaffected.
- With few stars (the 94 h pair has about 20 training stars), f and the
  peak check are noisy; such pairs are refused when held-out peaks scatter.
- A forward model that fits each star with the ePSF at its own sub-pixel
  position in both images, instead of resampling, would remove the sampling
  loss at its source and recover sensitivity on stars.
- Injection sites must avoid known stars; in very crowded fields fewer than
  five sites closes the gate (`injection_bias_too_large`).
