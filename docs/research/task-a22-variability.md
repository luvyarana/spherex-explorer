# A22 constant-flux test

The statistic fits an inverse-variance-weighted constant to signed flux
measurements within one validated passband. It reports chi-square with
`n - 1` degrees of freedom and the upper-tail p-value under independent,
calibrated Gaussian errors. By default fewer than three usable epochs
yield no statistic. The p-value describes evidence against constant flux
under those assumptions.

`mean_flux_uncertainty_ujy` reports the independent-error uncertainty of the
weighted mean, `1 / sqrt(sum(1 / sigma²))`. The calculation rescales the
uncertainties before squaring to support very large or small finite inputs.
It does not include shared calibration error.

Keep upper-limit points, masked and uncovered epochs, and measurements
without usable uncertainties out of this baseline test. Passband
compatibility is established upstream. The calculation assumes independent
epoch errors and does not model shared calibration errors.

`assess_passband_series(series)` accepts the points from one A21 passband
group. It excludes limits, gaps, and points without positive finite
uncertainties, then applies the same minimum-epoch rule. Duplicate measured
observations are rejected. The caller must supply one validated group;
the helper does not establish passband compatibility.

For an assembled A21 light curve:

```python
from spherex_reduction.variability import assess_passband_series

for passband_key, points in light_curve.passbands.items():
    result = assess_passband_series(points)
    if result is None:
        continue  # Too few usable epochs or an unrepresentable statistic.
    print(
        passband_key,
        result.sample_count,
        result.mean_flux_ujy,
        result.mean_flux_uncertainty_ujy,
        result.p_value,
    )
```

Unassigned points are excluded from this loop. The result's sample count
counts only the measured points actually included in the statistic.
The original series retains its limits and gaps for display.

`assess_light_curve(light_curve)` applies this selection to every passband
and returns a dictionary keyed by the existing group labels. Groups with
too few usable epochs remain in the dictionary with value `None`.
Unassigned points are excluded; fluxes from different groups are never pooled.

## Seeded verification

Each simulated source has six independent epochs with uncertainties of
0.5, 1.0, 1.5, 2.0, 0.7, and 1.2 µJy.

| Simulation | Trials with p < 0.05 | Fraction |
| --- | ---: | ---: |
| Constant at 10 µJy | 86 / 2,000 | 4.30% |
| Alternating between 8 and 12 µJy | 489 / 500 | 97.80% |

The 0.05 threshold is a fixture check. A reporting threshold and validation
on real comparable epochs are still open.

## Synthetic calibration sensitivity

`scripts/validate_variability_calibration.py` simulates constant 1,000 µJy
sources in six epochs, with 20,000 trials per setting and seed 22024.
Measurement errors are 0.5%, 1%, or 5% of the truth. An additional independent
Gaussian calibration perturbation of 0%, 1%, or 2% is drawn per epoch.
The same samples are tested with measurement errors alone and with the known
injected scatter added in quadrature. The CSV records the count, fraction,
binomial one-standard-error estimate, and Wilson 95% confidence interval for
each of the 18 settings.

For the most sensitive 0.5% measurement-error case, the results with the
known injected scatter are:

| Injected per-epoch calibration scatter | Rejections | Fraction | Binomial SE (1σ) | Wilson 95% CI |
| ---: | ---: | ---: | ---: | ---: |
| 0% | 949 / 20,000 | 4.745% | 0.150 percentage points | 4.459–5.048% |
| 1% | 985 / 20,000 | 4.925% | 0.153 percentage points | 4.634–5.234% |
| 2% | 998 / 20,000 | 4.990% | 0.154 percentage points | 4.697–5.301% |

With 1% and 2% scatter but only measurement errors supplied to the statistic,
the corresponding rejection fractions are 82.435% and 98.575%. This synthetic
study shows the sensitivity of the test to unmodelled independent epoch
scatter; it does not estimate a real calibration floor.

The earlier 3.7% result was 74 rejections in 2,000 trials. Its estimated
binomial standard error was 0.422 percentage points and its Wilson 95% interval
was 2.958–4.620%. That single realization was lower than the nominal 5% rate
and deserved a larger run; it should not be dismissed as statistically
indistinguishable from 5%. However, it is one synthetic setting among 18, and
does not measure SPHEREx calibration errors. In the expanded 20,000-trial run
with the same seed and configuration (which includes those original trials),
the rate is 4.925%, with a 0.153 percentage-point one-SE error and a 95% Wilson
interval of 4.634–5.234%, which includes 5%. The initial estimate is therefore
not a basis for claiming systematic miscalibration or choosing a calibration
floor. A real-data conclusion needs a preplanned analysis of suitable
comparable observations.

The injected perturbations are independent between epochs. Shared calibration
offsets and correlations are not modelled. Luvya checked the five available
Ophelia D2 observations against A20 compatibility and found that they do not
provide comparable same-wavelength epochs, so they cannot serve as the real
stable-star calibration sample. Real stable-star calibration remains pending
suitable observations from later survey passes or ecliptic-pole deep fields.
This study selects no calibration floor and changes no variability threshold.

```sh
PYTHONPATH=workers/reduction python -m scripts.validate_variability_calibration \
  docs/research/data/task-a22-calibration-sensitivity.csv
```
