# Task 14 findings: PSF, background and flux-scale matching

**Acceptance criterion:** validate PSF compatibility or fit a common target
PSF before subtraction. Record kernels, masks and uncertainty effects.
Held-out stars and stationary injections meet residual and flux-bias limits
or subtraction is disabled.

**Owner:** taken over from Sainy on 2 Dec, with Task 16, so the
differencing chain (14, 15, 16, 17) has one owner.
**Code:** `workers/reduction/spherex_reduction/psf_matching.py`.
**Tests:** `tests/test_psf_matching.py` (7, on constructed pairs).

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
   both images; the median FWHMs are compared. Within 5% they count as
   compatible and no kernel is applied. Otherwise the sharper image is
   convolved with a Gaussian of σ = √(σ_broad² − σ_sharp²).
2. **Uncertainty and masks.** The convolved image's variance is convolved
   with the squared kernel (independent pixels). Any pixel whose kernel
   footprint touches a masked pixel is masked. The result records the
   kernel array, its σ, which image it was applied to, and its noise factor
   √ΣK², which describes the correlated noise the smoothing introduces.
3. **Scale and background.** k (B = kA) is a weighted least-squares fit
   through the origin to the training stars' aperture fluxes (local
   annulus backgrounds), with one 3σ clipping pass. Its uncertainty comes
   from the fit scatter. The background offset c is the median of B − kA
   over usable pixels.
4. **Gate.** Subtraction is allowed only when:
   - held-out stars leave at most **2%** of their flux in B − kA − c
     (median), and
   - their 7 × 7 boxes have a median reduced χ² of at most **3**, and
   - stationary sources injected into both images, each with that image's
     own PSF, cancel to within **2%** (median of up to 40 sites clear of
     stars, with a fully usable aperture).

   Otherwise the reason is recorded (`too_few_stars`, `psf_fit_failed`,
   `flux_residual_too_large`, `psf_residual_too_large`,
   `injection_bias_too_large`) and no matched images are returned for
   Task 15. All limits are provisional.

## Results

**Constructed pairs** (320 × 320, 169 stars, Gaussian PSFs):

| Case | Result |
| --- | --- |
| Reference FWHM 2.0, target 2.6, k = 1.1, c = 0.05 | FWHMs within 5%, kernel on the reference with the expected σ, k within 1%, c within 0.003, held-out bias 0.02%, injection bias −0.35%: **open** |
| Target sharper | kernel applied to the target: open |
| FWHMs 2.2 and 2.25 | no kernel, noise factor 1: open |
| Target with 30% of each star displaced 1.8 px | **closed**, held-out χ² > 3 |
| Only 8 stars | **closed**, `too_few_stars` |

**Real l2b-v20 pair** (aligned, A11 gate open, 84 training and 84 held-out
stars, 4.9 s):

| Quantity | Value |
| --- | --- |
| FWHM, reference / target | 1.18 / 1.47 px |
| Kernel | on the reference, σ = 0.37 px, noise factor 0.90 |
| Scale k | 0.994 ± 0.005 |
| Held-out flux bias | 0.37% |
| Injection bias | 0.26% |
| Held-out reduced χ² | **131**: gate **closed**, `psf_residual_too_large` |

The flux scale and background match well, but the star shapes do not. Two
reasons are expected. SPHEREx stars are undersampled (FWHM near one pixel),
so a circular Gaussian is a poor model and a 0.37 px kernel is barely
resolved by the pixel grid. And the two images are at different wavelengths
(A1 refuses this pair for `passband_mismatch`), so the PSF itself differs.
The gate closing is the correct result for this pair.

## Limits and next steps

- The Gaussian PSF is a recorded shortcut. Real matched pairs will likely
  need the embedded ePSF zones (epsf.py) to build the kernel; the held-out
  χ² on a passband-compatible pair will show whether it is needed.
- The χ² uses independent-pixel variance; after convolution neighbouring
  pixels are correlated (noise factor recorded). Task 16 must carry this
  into the difference variance.
- Injection sites must avoid known stars; in very crowded fields fewer
  than five sites closes the gate (`injection_bias_too_large`).
