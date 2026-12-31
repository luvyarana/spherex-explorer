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

`measure_track_position(path, position_at, ...)` evaluates a caller-supplied
trajectory at the IMAGE header's UTC exposure midpoint and reuses
`measure_fixed_position`. It returns the evaluated time and sky position
alongside the signed aperture measurement and optional limit. The prediction
must be one finite scalar `SkyCoord`. The caller validates the trajectory's
time range; this helper does not fit a trajectory or correct for trailing.
Typed aperture failures propagate for the storage layer to map to gaps.

### Real-file wrapper check

On the cached full Ophelia D2 files, calling the wrapper with the tabulated
MOST coordinates and radius 2.5 px / annulus 5–9 px preserves `masked` for
July 30 `0538_4`. August 3 `0552_1` returns signed aperture flux
6,138.88 µJy and an optional 3σ limit of 6,522.29 µJy, evaluated at
`DATE-AVG = 2025-08-03T06:28:00.796` UTC.

This is an interface and real-file measurement check using constant
coordinate callbacks. The tabulated MOST coordinates are exposure-start
positions, so it does not validate a midpoint ephemeris, trajectory accuracy,
or physical upper-limit coverage for this detected source.

## DR1 blank-sky check

The repository's `scripts/check_blank_sky.py` accepts the full Level 2 FITS
paths and emits JSON. It samples 256 disjoint apertures from a seed-42
permutation of a 21-pixel grid per exposure. It vetoes flagged or known-source
pixels in the central 7 × 7 neighborhood. Each measurement uses a
2.5-pixel aperture and a 5–9-pixel sky annulus, using the merged A17 annulus median and uncertainty approximation,
without ePSF correction.
The robust scatter is 1.4826 times the median absolute deviation of
flux divided by its independent-pixel uncertainty.

| Exposure | Median flux (µJy) | Median flux / σ | Robust scatter of flux / σ | Below −3σ | Above +3σ |
| --- | ---: | ---: | ---: | ---: | ---: |
| M101 `2025W19_2B_0346_1` | −3.77 | −0.060 | 1.230 | 2/256 | 3/256 |
| M101 `2025W20_2D_0065_1` | −6.27 | −0.098 | 0.945 | 0/256 | 2/256 |
| Ophelia `2025W31_1A_0538_4` | 13.79 | 0.131 | 0.989 | 0/256 | 2/256 |
| Ophelia `2025W31_2A_0552_1` | 13.54 | 0.133 | 1.304 | 2/256 | 1/256 |

Two exposures show about 23–30% more robust scatter than the uncertainty
predicts. The zero-flux controls diagnose the noise and background but
cannot establish upper-limit coverage for positive sources. Use seeded
positive injections into real backgrounds to test coverage before adopting
a project-wide limit policy.

## Positive injections on DR1 backgrounds

Rerun the diagnostic with `--injection-coverage` and the same four FITS
paths. At each of the 256 positions per exposure, the diagnostic adds a
Gaussian (1.2-pixel sigma) scaled to a known uncorrected aperture flux of
2, 3, or 5 times the local predicted uncertainty. It remeasures the local
median sky and tests the upper limit at `k = 1.645` (nominal 95%).
The input FITS files are read only.

| Exposure | 2σ covered | 3σ covered | 5σ covered |
| --- | ---: | ---: | ---: |
| M101 `2025W19_2B_0346_1` | 242/256 | 242/256 | 242/256 |
| M101 `2025W20_2D_0065_1` | 241/256 | 241/256 | 241/256 |
| Ophelia `2025W31_1A_0538_4` | 242/256 | 242/256 | 242/256 |
| Ophelia `2025W31_2A_0552_1` | 243/256 | 243/256 | 243/256 |
| Total per injected level | 968/1,024 | 968/1,024 | 968/1,024 |

Coverage was 94.5% per level. Each level reused the same backgrounds. With
truth above the 1.645σ floor, coverage is largely controlled by the same
lower tail of the background error, so the identical counts are expected.
This is a check of fixed-position, uncorrected aperture flux on the sampled
DR1 backgrounds. Broader release-level calibration and ePSF-corrected
coverage remain open.

## ePSF-corrected limits

Run the same command with both `--injection-coverage` and
`--correct-epsf`. This uses the same 256 positions per exposure. The
injected signal is the local embedded ePSF sampled at native pixel centers
and normalized to unit sum. In this mode the injected levels are 2, 3 and
5 times the corrected uncertainty, and the truth is the total modeled
source flux. Measurement applies the same ePSF model to correct throughput.

The corrected run reproduced the table's counts at all three levels.
Coverage was 968/1,024 (94.5%) per level at nominal 95% confidence.
This matched-model test checks the correction and limit together on real
backgrounds. It does not quantify ePSF mismatch, subpixel-phase variation
(the grid uses integer pixel centers), or coverage on other exposures.

## Measurement jobs (A25)

`measurement.py` applies this photometry to every input of a queued job. It
sets two rules for tracks. The inputs and the track's detections together may
span at most 120 hours, the longest checked for straight-line motion. The
predicted position must be known to half a pixel (1 sigma), so that the aperture
holds the source. Neither rule corrects for trailing.

Before this, a sky position the image could not see sometimes gave a pixel. On
one DR1 image, 29 of 40,000 random sky positions fell on the image wrongly,
about 50 degrees away, because the distortion inversion diverged. `sky_to_pixel`
now maps each result back to the sky and returns no pixel when it does not match.
