# Task 19: source centroids and photometry

**Acceptance criterion:** injected positions and fluxes meet approved bias
limits at reference SNR; flagged blends remain identifiable.

**Code:** `workers/reduction/spherex_reduction/source_photometry.py`.
**Tests:** `tests/test_source_photometry.py`, 8 tests.

## Method

PSF fitting (photutils `PSFPhotometry`) gives centroid, total flux and their
uncertainties together.

| Part | Choice |
| --- | --- |
| Model | The embedded ePSF (A17's nearest zone) when the product has an `EPSF` extension; otherwise a circular Gaussian of given FWHM |
| Pixels | Calibrated science plane. Quality-rejected (task 9) and non-finite pixels masked |
| Errors | √variance, converted to the science unit |
| Background | Median of a 6–10 px annulus, as A17 uses |
| Unit | Flux × local pixel solid angle → µJy (decision 2) |
| Blends | Sources closer than 4 px are fitted together. Each keeps its own row, with `group_id`, `group_size` and `blended = True` |
| For A12 | `pixel_covariance` = (x_err², 0, y_err²) |

## Proposed bias limits (to agree with Sainy)

At the **reference SNR of 20**:
- median position error ≤ **0.05 px** per axis;
- median fractional flux error ≤ **2%**.

## Results

400 sources injected at random sub-pixel positions on four noisy frames,
with flux set for SNR 20:

| Quantity | Result | Limit |
| --- | --- | --- |
| Median SNR measured | 19.1 | |
| Median position error (x, y) | −0.004, +0.004 px | 0.05 px |
| Median flux error | +0.8% | 2% |
| Position scatter | 0.065 px | |
| Position pull width (error / reported σ) | 0.97 | 1 |
| Flux pull width | 1.04 ± 0.03 (800 sources; 1.13 before the background term) | 1 |

Other tests:
- **Bright sources:** recovered to 0.01 px and 0.5%, starting 0.8 px off.
- **Blend:** two sources 2.2 px apart (flux ratio 2:1) form one group of
  two. Each is recovered to 0.1 px and 5%. An isolated source in the same
  frame is not flagged.
- **Masked pixel:** a hot pixel rejected by the flags does not move the fit.
- **No variance:** uncertainties are reported as unavailable, not zero.

## Background uncertainty (fixed)

The first version gave flux uncertainties about 13% too small (pull width
1.13). The fit subtracts the annulus median as if it were exact. If the
background is off by δb, the fitted flux moves by −δb · ΣP / ΣP², where P is
the unit PSF over the fit box. The median of n independent pixels has
variance (π/2) σ²/n. Adding (ΣP/ΣP²)² · (π/2) σ²_sky / n_sky to the fit
variance brings the pull width to 1.04 ± 0.03 over 800 sources. The test now
uses those 800 sources and requires 1.0 ± 0.08. With only 400 the width
is known to just ±0.036, and one sample gave 1.085.

This uses a Gaussian model matching the injected sources. On real data the
ePSF option applies; checking it against A17's ePSF-corrected aperture flux
on Sainy's Ophelia DR1 file is the next real-data step.
