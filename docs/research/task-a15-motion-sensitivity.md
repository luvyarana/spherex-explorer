# A15: motion sensitivity validation

**Status: catalog-level and independent-background two-epoch injection
baselines, plus a prediction-seeded real-object feasibility check, are
complete. Blind real-object recovery and calibrated centroid uncertainties
remain open.** This report
measures recovery and rate error across signal-to-noise ratio (SNR), observing baseline and
end-to-end displacement. The reproducible simulation is
`scripts/validate_motion_sensitivity.py`; its complete 36-cell output is
`docs/research/data/task-a15-motion-sensitivity.csv`.

## Method

- Seed: `15015`; 200 injected-track trials per SNR/baseline/displacement cell.
- Three epochs at 0, half the baseline and the full baseline (2, 24 or 84 h).
- End-to-end sky displacement: 10, 50, 200 or 1000 arcsec, moving east. The
  implied rate is displacement divided by baseline.
- SNR: 6, 10 or 20. The idealized 1-sigma centroid error is
  `1.2 px × 6.2 arcsec/px / SNR`: 1.24, 0.744 or 0.372 arcsec. Positions are
  perturbed by independent Gaussian errors with that covariance.
- Per-epoch detections are independently omitted at the isolated-source
  recovery rates measured in Task 20: 94.5% at SNR 6 and 100% at SNR 10 and
  20, using the threshold-5 results. This imports the measured marginal
  completeness; it does not model image-level noise or correlated misses.
- Each field also includes four stationary detections at every epoch. An
  additional 1,000 no-mover control fields are simulated for each SNR and
  baseline. The default Task 21 rate window (0.5–300 arcsec/hour) is used.
- A recovered track contains at least two injected detections. Full-epoch
  recovery requires all three. The rate error is fitted speed minus true
  speed; the error-scale check divides this radial error by the largest
  principal-axis rate uncertainty.

This is a controlled catalog-level simulation: positions are perturbed
detections, not sources injected into the image pixels and passed through the
full detector and centroid fitter.

## Results

Only cells whose implied rate falls within the default association window are
included in the supported-cell ranges below. Rates below 0.5 or above 300
arcsec/hour are outside the tested association configuration.

| SNR | Assumed centroid σ | Per-epoch recovery | Track recovery (≥2 epochs) | Full 3-epoch recovery | P90 absolute speed error | Error-scale scatter |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 6 | 1.24″ | 94.5% | 98.5–100% | 62.5–100% | 0.036–1.554″/h | 1.00–1.08 |
| 10 | 0.744″ | 100% | 100% | 99.5–100% | 0.020–0.918″/h | 0.92–1.09 |
| 20 | 0.372″ | 100% | 100% | 98–100% | 0.011–0.477″/h | 0.92–1.07 |

The error-scale scatter is the standard deviation of the signed radial speed
error divided by the fitted rate covariance's largest-axis uncertainty. Rate
errors decrease with longer baselines and higher SNR. At SNR 6, the short
2-hour, 10-arcsec case recovered all three epochs in 125/200 trials; missing
detections and the small displacement make this the weakest tested supported
case.

| Baseline | Tested supported displacements | Implied rates |
| ---: | --- | --- |
| 2 h | 10, 50, 200″ | 5, 25, 100″/h |
| 24 h | 50, 200, 1000″ | 2.08, 8.33, 41.67″/h |
| 84 h | 50, 200, 1000″ | 0.595, 2.38, 11.90″/h |

At 2 hours, the 1000-arcsec case implies 500 arcsec/hour and is outside the
rate window. At 24 and 84 hours, the 10-arcsec cases imply 0.417 and 0.119
arcsec/hour and are below it. These are configuration exclusions, not
measured failures of the motion fit.

## Real-image detection injections

To check the detector against real backgrounds, the companion script
`scripts/validate_motion_image_injections.py` adds the same 1.2-pixel Gaussian
profile to clean 13 × 13 cutouts from the August 3 Ophelia DR1 D2 image
(`2025W31_2A_0552_1`) and runs the Task 18 detector at threshold 5. It uses the
actual image variance, flags and celestial WCS. Each three-epoch trajectory
uses eastward offsets at 0, half and all of the requested sky displacement;
the same FITS image supplies all three synthetic epochs. Fifty clean
trajectories were found per cell, with at least 90% of the profile on usable
pixels and no pre-injection peak at or above SNR 5. The injection amplitude
sets the strongest usable profile pixel to the requested SNR. A peak within 2
pixels of the injected position counts as recovered.

| Injected SNR | Recovered epochs / 150 per cell | All 3 epochs recovered / 50 per cell |
| ---: | ---: | ---: |
| 6 | 84.0–94.0% | 66–84% |
| 10 | 100% | 100% |
| 20 | 100% | 100% |

These values summarize each cell across the tested baselines and displacements;
the full 36-cell output is in
`docs/research/data/task-a15-real-image-injections.csv`. This validates
threshold-5 peak recovery in one real DR1 background. Because the same image
is reused and no new noise is drawn, it is not an independent-epoch noise
simulation; it also stops at peak detection and does not measure centroid
error or run the detections through association and motion fitting.

### Independent-background two-epoch injections

The follow-up script `scripts/validate_motion_independent_images.py` injects
synthetic sources into two separate Ophelia D2 products, then runs direct
detection, Task 21 association and the Task 22 two-epoch motion fit. The frames
are the July 30 `2025W31_1A_0538_4` and August 3 `2025W31_2A_0552_1` products;
their `DATE-AVG` midpoints are 81.32746 hours apart. Two hundred clean sky paths were
sampled for each displacement and SNR. Each path is checked against both
images' flags, usable pixels and pre-injection SNR before injection. The
complete per-cell results are in
`docs/research/data/task-a15-independent-image-injections.csv`.

| End displacement | True rate | SNR 6: detected in both / associated | SNR 10: detected in both / associated | SNR 20: detected in both / associated |
| ---: | ---: | ---: | ---: | ---: |
| 10″ | 0.123″/h | 152/200 / 0/200 | 200/200 / 0/200 | 200/200 / 0/200 |
| 50″ | 0.615″/h | 167/200 / 167/200 | 200/200 / 199/200 | 200/200 / 200/200 |
| 200″ | 2.459″/h | 171/200 / 171/200 | 200/200 / 200/200 | 200/200 / 200/200 |
| 1000″ | 12.296″/h | 163/200 / 163/200 | 200/200 / 200/200 | 200/200 / 200/200 |

The 10″ paths are detected but not associated because their true rate is below
the configured 0.5″/h floor. At 50″ and SNR 10, one detected pair's noisy
fitted rate fell below that floor; the other detected pairs at supported rates
were associated. Median absolute rate errors for associated pairs range from
0.0151 to 0.0266″/h. The RMS radial error of direct-detection peak positions
is 0.48–0.52 pixels at SNR 6, 0.34–0.38 pixels at SNR 10, and 0.28–0.31
pixels at SNR 20. These are pixel-peak errors, not calibrated centroid
uncertainties. The fit is necessarily provisional with two epochs and uses a
conservative half-pixel position variance. The experiment uses two independent
real backgrounds but does not add fresh noise, measure field-level false
candidates, or validate a three-epoch residual.

The 2-D rate-error ellipse also overcovers the injected truth among associated
pairs. Using chi-square thresholds 2.30 and 5.99 for nominal 68% and 95%
coverage, the pooled observed coverages at supported rates were 88.2% and
99.2% for SNR 6 (501 tracks), 98.7% and 100% for SNR 10 (599 tracks), and
100% and 100% for SNR 20 (600 tracks). This is consistent with the deliberately
conservative half-pixel variance and the discrete peak-position measurement;
it should not be read as validation of Task 19's fitted-centroid errors.

### Stationary controls

| Baseline | SNR 6 | SNR 10 | SNR 20 |
| ---: | ---: | ---: | ---: |
| 2 h | 27/1000 (2.7%) | 30/1000 (3.0%) | 31/1000 (3.1%) |
| 24 h | 15/1000 (1.5%) | 0/1000 | 1/1000 (0.1%) |
| 84 h | 0/1000 | 0/1000 | 0/1000 |

These are fields with at least one candidate association made entirely from
stationary control detections. The four-control scene is deliberately small
and does not estimate the positive false-discovery rate in a real field. The
short-baseline result is a caution: noise in stationary positions can create
candidate pairs, so candidate status must remain review-only until controls
with realistic source density and real-image injections are assessed.

### Stationary cadence at a two-hour baseline

The cadence comparison uses two, three, or four evenly spaced epochs over
the same two-hour span. Each SNR and cadence uses 1,000 simulated fields
with four stationary sources per field and the same position-error model as
the main catalog experiment. A field counts once if it returns any track.
Each stationary source counts once per field if any of its detections appears
in a returned track.

| Epochs | False fields at SNR 6 / 10 / 20 (1,000 each) | Sources in false tracks (12,000 pooled) |
| ---: | ---: | ---: |
| 2 | 19 / 7 / 12 | 38 (0.32%) |
| 3 | 25 / 39 / 34 | 98 (0.82%) |
| 4 | 0 / 0 / 0 | 0 (0 observed) |

The pooled three-epoch rate is close to the expected 0.8% per stationary
source from three opportunities to exceed the stationary pair threshold.
Four epochs produced zero cases in these sparse controls. Denser fields
can add chance associations, so these results alone do not establish an
epoch requirement or a real-field false candidate rate.

### Stationary-field density stress test

I increased the stationary source count in a fixed 11.403 deg² synthetic
field, with three epochs over two hours, SNR 10, and independent isotropic
0.744″ position errors. All sources are truly stationary. Twenty fields were
simulated at each density, using the production Task 21 association code and
its default 0.5–300″/h rate window.

| Stationary sources per epoch | Fields with false tracks | False tracks per field | Sources appearing in false tracks |
| ---: | ---: | ---: | ---: |
| 4 | 2/20 (10%) | 0.20 | 2/80 (2.50%) |
| 20 | 0/20 | 0.00 | 0/400 (0%) |
| 100 | 11/20 (55%) | 0.95 | 18/2,000 (0.90%) |
| 500 | 19/20 (95%) | 3.80 | 72/10,000 (0.72%) |
| 2,000 | 20/20 (100%) | 18.00 | 312/40,000 (0.78%) |

At 2,000 sources, the false-track rate is 0.78% of stationary sources, close
to the roughly 0.8% three-epoch estimate from the stationary-pair rule. Every
field in that sample produced at least one false candidate, averaging 18 per
field. This confirms that review flags alone can leave many candidates in a
dense field; it does not establish a real-image false-discovery rate. The
uniform positions, one SNR, independent Gaussian errors, and 20 trials per
density are simplified controls. Full counts are in
`docs/research/data/task-a15-stationary-density.csv`.

Reproduce the density sweep from the repository root:

```sh
PYTHONPATH=workers/reduction python -m scripts.validate_motion_stationary_density \
  docs/research/data/task-a15-stationary-density.csv --trials 20
```

Reproduce the cadence comparison from the repository root:

```sh
PYTHONPATH=workers/reduction python scripts/validate_motion_sensitivity.py --stationary-cadence
```

### Proposed Task 21 seed-significance rule

To assess Luvya's proposed seed condition, I applied its pair-level bound to
the existing catalog simulation: a seed is eligible only when
`speed − 3 × sigma_max >= 0.5 arcsec/hour`, where `sigma_max` is the largest
principal-axis uncertainty of the two-position rate. This is a post-hoc
diagnostic on the current Task 21 candidates, not a change to Task 21's
production seeding code. A candidate is counted as retained when at least one
pair of its injected target detections clears the bound.

| SNR | Injected tracks retained, supported cells | Full three-epoch tracks retained | Stationary false fields at 2 h (before → after) |
| ---: | ---: | ---: | ---: |
| 6 | 1,752/1,800 (97.3%) | 1,675/1,800 | 27/1,000 → 23/1,000 |
| 10 | 1,799/1,800 (99.9%) | 1,797/1,800 | 30/1,000 → 18/1,000 |
| 20 | 1,800/1,800 (100%) | 1,793/1,800 | 31/1,000 → 2/1,000 |

The effect varies by tested cell. At SNR 6, 84 h baseline and 50 arcsec
displacement (0.595 arcsec/hour), 170/199 associated injected tracks clear
the bound. This indicates a completeness cost near the configured rate floor.
Across 24 h stationary controls, the false-field counts changed from 15 to 2
at SNR 6, 0 to 0 at SNR 10, and 1 to 1 at SNR 20; all 84 h counts remained
zero. These four-source controls are too small to establish a real-field false
candidate rate. The diagnostic supports testing the rule in Task 21, but does
not establish a final sensitivity or acceptance threshold. The agreed recommendation
is a 4σ high-confidence tier, with candidates below the bound retained as
provisional or review-only. The table above reports the historical 3σ diagnostic.

## Real-data feasibility

The existing Task 22 report (`docs/research/task-22-motion.md`, “Ophelia
full-frame diagnostic”) records that a prediction-seeded check on two full DR1
D2 images had ePSF measurements rejected for Photutils fit flags (1 and 8,
with a convergence warning on the latter, observation `0552_1`). The ePSF
normalization correction in PR #25 is pending on main. The historical fit
results are retained, and flag 0 for `0552_1` has not been independently
verified. A separate direct-detection check
below now recovers a prediction-seeded, two-epoch track without the ePSF fit.
It does not replace a blind real-object search or provide calibrated
positional uncertainty.

The two cached Ophelia DR1 D2 exposures (`0538_4` and `0552_1`) have
11.403 deg² of shared sky and midpoints 81.327 hours apart, measured from
their FITS headers with the A10 footprint code. They now support the
independent-background two-epoch injection above. The other two cached DR1
M101 exposures are `level2_2025W19_2B_0346_1D2_spx_l2b-v27-2026-198.fits`
and `level2_2025W20_2D_0065_1D2_spx_l2b-v27-2026-198.fits`. They have zero
overlap with either Ophelia frame, so this cache has no third Ophelia epoch
for testing the linear-motion residuals. These are the cached `0346_1` and
`0065_1` observations; the Task 6 M101 passband pair `0346_4` / `0584_2` is
a separate pair.

### Prediction-seeded real-object track

`scripts/validate_ophelia_direct_track.py` selects the nearest threshold-5
direct-detection peak to each known MOST position in the full July 30 and
August 3 frames, then passes those detections to the production Task 21
association and Task 22 motion estimator. It finds one provisional track:

| Epoch | Full-frame detections | Peak SNR | Offset from MOST | Peak-group note |
| --- | ---: | ---: | ---: | --- |
| July 30 `0538_4` | 24,304 | 58.1 | 0.404″ | touches an unusable pixel |
| August 3 `0552_1` | 26,077 | 51.5 | 2.612″ | no unusable-pixel, overflow or edge contact |

The fitted rate is 22.546″/h east and 5.889″/h north, for a speed of
23.303″/h. The rate from the two tabulated MOST positions and times is
23.280″/h, a 0.023″/h difference. The fit has two epochs and zero degrees of
freedom, so it is provisional and cannot check linearity. This is
also a descriptive comparison: the tabulated MOST positions refer to exposure
start, about 57.56 seconds before each FITS midpoint used by the motion fit.
The equal timing offsets preserve the pair's baseline but do not supply
midpoint ephemerides. The position offsets and rate agreement therefore do
not establish absolute astrometric accuracy.

The check is
prediction-seeded: the known ephemeris chooses the two detections. Integer
peak pixels and the first group's unusable-pixel contact also prevent this
from validating centroid precision or quality-filtered blind recovery. The
reproducible JSON result is
`docs/research/data/task-a15-ophelia-direct-track.json`.

Reproduce it with the two full FITS files:

```sh
PYTHONPATH=workers/reduction python -m scripts.validate_ophelia_direct_track \
  /path/to/0538_4D2.fits /path/to/0552_1D2.fits \
  --output docs/research/data/task-a15-ophelia-direct-track.json
```

## Limits and follow-up

- The centroid-error law is an idealized Gaussian model, not calibrated against
  Task 19 measurements over SNR, subpixel phase, blends and background.
- Task 20 recovery fractions are marginal isolated-source rates from four DR1
  frames; independent random omissions do not reproduce image-level
  correlations or source crowding.
- The stationary-control scene has only four sources. Its candidate rate is a
  diagnostic, not a field false-discovery estimate. The density sweep scales
  source count but still uses a uniform synthetic scene and one SNR.
- The independent-image injections and Ophelia track use integer direct-
  detection peaks, not Task 19 fitted centroids. They do not calibrate real
  centroid errors. The synthetic injections reuse two backgrounds without
  adding fresh noise; the real-object result is prediction-seeded.
- Do not use these results to reject tracks or set a final operating limit.
  Remaining validation should test stationary fields with realistic source
  density, obtain usable multi-epoch fitted centroids, and measure candidate
  purity. The seed-significance diagnostic is not yet run in the production
  association implementation.

## Reproduction

From the repository root, run:

```sh
PYTHONPATH=workers/reduction python scripts/validate_motion_sensitivity.py \
  docs/research/data/task-a15-motion-sensitivity.csv --trials 200 --control-trials 1000
```

The default run uses the seed and trial counts above. Smaller `--trials` and
`--control-trials` values are available for a quick smoke run.

Run the real-image detector injection check by supplying a local DR1 FITS
product:

```sh
PYTHONPATH=workers/reduction python scripts/validate_motion_image_injections.py \
  /path/to/0552_1D2.fits docs/research/data/task-a15-real-image-injections.csv \
  --trials 50 --seed 15016
```

Run the independent-background, two-epoch injection check with both Ophelia
products:

```sh
PYTHONPATH=workers/reduction python -m scripts.validate_motion_independent_images \
  /path/to/0538_4D2.fits /path/to/0552_1D2.fits \
  docs/research/data/task-a15-independent-image-injections.csv --trials 200 --seed 15017
```
