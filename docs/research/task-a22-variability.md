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
sources in six epochs, with 2,000 trials per setting and seed 22024.
Measurement errors are 0.5%, 1%, or 5% of the truth. An additional independent
Gaussian calibration perturbation of 0%, 1%, or 2% is drawn per epoch.
The same samples are tested with measurement errors alone and with the known
injected scatter added in quadrature. Full counts are in
`data/task-a22-calibration-sensitivity.csv`.

At 0.5% measurement error, the p < 0.05 false-positive fraction rises from
5.2% without calibration scatter to 80.7% with 1% scatter and 98.6% with 2%
scatter when only measurement errors are supplied. Including the known
injected scatter yields 3.7% and 4.65%, respectively.

These are synthetic independent epoch perturbations. Shared calibration
offsets and correlations are not modelled. This study selects no calibration
floor and makes no claim about the actual SPHEREx calibration scatter.

```sh
PYTHONPATH=workers/reduction python -m scripts.validate_variability_calibration \
  docs/research/data/task-a22-calibration-sensitivity.csv
```
