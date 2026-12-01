# A18 fixed-position forced photometry

`measure_fixed_position` measures a supplied sky coordinate on the original
FITS science plane using A17 aperture photometry. It retains the signed flux
in µJy even when the signal is weak or negative.

## Provisional upper limits

The caller can request a limit by supplying a positive sigma multiplier
`k`. The returned limit is `max(0, flux) + k × sigma`, where sigma is the
independent-pixel uncertainty for the same flux estimate. When ePSF
correction is requested, the limit uses the corrected flux and uncertainty
together. The result carries the multiplier and nominal one-sided Gaussian
confidence. For example, `k = 3` corresponds to about 99.865% under the
assumed Gaussian model. This confidence has yet to be calibrated against
real sky measurements with correlated noise and calibration errors.

The signed measurement and upper limit are separate values. If the variance
is missing or the matching uncertainty is unusable, the measurement can
still carry a finite flux and the limit is absent.

A project-wide rule for when to report limits and which multiplier to use
is still open. Track-following measurements require validated track positions.

## DR1 blank-sky check

The repository's `scripts/check_blank_sky.py` accepts the full Level 2 FITS
paths and emits JSON. It samples 256 disjoint apertures from a seed-42
permutation of a 21-pixel grid per exposure. It vetoes flagged or known-source
pixels in the central 7 × 7 neighborhood. Each measurement uses a
2.5-pixel aperture and a 5–9-pixel sky annulus, without ePSF correction.
The robust scatter is 1.4826 times the median absolute deviation of
flux divided by its independent-pixel uncertainty.

| Exposure | Median flux (µJy) | Median flux / σ | Robust scatter of flux / σ | Below −3σ | Above +3σ |
| --- | ---: | ---: | ---: | ---: | ---: |
| M101 `2025W19_2B_0346_1` | −4.56 | −0.075 | 1.221 | 2/256 | 2/256 |
| M101 `2025W20_2D_0065_1` | −1.15 | −0.018 | 0.937 | 1/256 | 1/256 |
| Ophelia `2025W31_1A_0538_4` | 20.10 | 0.204 | 0.998 | 0/256 | 0/256 |
| Ophelia `2025W31_2A_0552_1` | 12.23 | 0.127 | 1.283 | 2/256 | 1/256 |

Two exposures show about 22–28% more robust scatter than the uncertainty
predicts. The zero-flux controls diagnose the noise and background but
cannot establish upper-limit coverage for positive sources. Use seeded
positive injections into real backgrounds to test coverage before adopting
a project-wide limit policy.
