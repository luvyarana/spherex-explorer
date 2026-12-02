"""Measure A22 false positives with unmodelled independent calibration scatter.

Run as a module from the repository root. This is a synthetic sensitivity
study and does not establish a real-data calibration floor.
"""

import argparse
import csv
from pathlib import Path

import numpy as np
from scipy.stats import chi2

SEED = 22024
EPOCHS = 6
P_THRESHOLD = 0.05
_WILSON_Z = 1.959963984540054


def _binomial_summary(count: int, trials: int) -> tuple[float, float, float, float]:
    """Return the rate, its one-SE binomial error, and Wilson 95% interval."""
    rate = count / trials
    standard_error = np.sqrt(rate * (1.0 - rate) / trials)
    z_squared = _WILSON_Z**2
    denominator = 1.0 + z_squared / trials
    centre = (rate + z_squared / (2.0 * trials)) / denominator
    half_width = (
        _WILSON_Z
        * np.sqrt(rate * (1.0 - rate) / trials + z_squared / (4.0 * trials**2))
        / denominator
    )
    return rate, standard_error, max(0.0, centre - half_width), min(1.0, centre + half_width)


def _rejection_count(samples: np.ndarray, sigma: float) -> int:
    """Count rejected constant-flux tests for equal-error simulated epochs."""
    residuals = (samples - samples.mean(axis=1, keepdims=True)) / sigma
    statistics = np.square(residuals).sum(axis=1)
    return int(np.count_nonzero(chi2.sf(statistics, EPOCHS - 1) < P_THRESHOLD))


def run(output: Path, *, trials: int = 20000):
    if trials < 1:
        raise ValueError("Trial count must be positive.")
    rng = np.random.default_rng(SEED)
    rows = []
    for measurement_fraction in (0.005, 0.01, 0.05):
        for calibration_fraction in (0.0, 0.01, 0.02):
            truth = 1000.0
            measurement_sigma = truth * measurement_fraction
            calibration_sigma = truth * calibration_fraction
            samples = truth + rng.normal(0, measurement_sigma, (trials, EPOCHS))
            samples += rng.normal(0, calibration_sigma, (trials, EPOCHS))
            for model in ("measurement_only", "known_injected_scatter"):
                sigma = measurement_sigma
                if model == "known_injected_scatter":
                    sigma = np.hypot(measurement_sigma, calibration_sigma)
                flagged = _rejection_count(samples, sigma)
                rate, standard_error, ci_low, ci_high = _binomial_summary(flagged, trials)
                rows.append(
                    {
                        "seed": SEED,
                        "trials": trials,
                        "epochs": EPOCHS,
                        "measurement_fraction": measurement_fraction,
                        "injected_calibration_fraction": calibration_fraction,
                        "uncertainty_model": model,
                        "p_threshold": P_THRESHOLD,
                        "false_positive_count": flagged,
                        "false_positive_fraction": rate,
                        "binomial_standard_error": standard_error,
                        "wilson_95_ci_low": ci_low,
                        "wilson_95_ci_high": ci_high,
                    }
                )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--trials", type=int, default=20000)
    args = parser.parse_args()
    run(args.output, trials=args.trials)
