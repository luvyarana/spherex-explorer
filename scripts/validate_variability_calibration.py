"""Measure A22 false positives with unmodelled independent calibration scatter.

Run as a module from the repository root. This is a synthetic sensitivity
study and does not establish a real-data calibration floor.
"""

import argparse
import csv
from pathlib import Path

import numpy as np

from spherex_reduction.variability import assess_constant_flux

SEED = 22024


def run(output: Path, *, trials: int = 2000):
    if trials < 1:
        raise ValueError("Trial count must be positive.")
    rng = np.random.default_rng(SEED)
    rows = []
    for measurement_fraction in (0.005, 0.01, 0.05):
        for calibration_fraction in (0.0, 0.01, 0.02):
            truth = 1000.0
            measurement_sigma = truth * measurement_fraction
            calibration_sigma = truth * calibration_fraction
            samples = truth + rng.normal(0, measurement_sigma, (trials, 6))
            samples += rng.normal(0, calibration_sigma, (trials, 6))
            for model in ("measurement_only", "known_injected_scatter"):
                sigma = measurement_sigma
                if model == "known_injected_scatter":
                    sigma = np.hypot(measurement_sigma, calibration_sigma)
                flagged = sum(
                    assess_constant_flux(sample, np.full(6, sigma)).p_value < 0.05
                    for sample in samples
                )
                rows.append(
                    {
                        "seed": SEED,
                        "trials": trials,
                        "epochs": 6,
                        "measurement_fraction": measurement_fraction,
                        "injected_calibration_fraction": calibration_fraction,
                        "uncertainty_model": model,
                        "p_threshold": 0.05,
                        "false_positive_count": flagged,
                        "false_positive_fraction": flagged / trials,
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
    parser.add_argument("--trials", type=int, default=2000)
    args = parser.parse_args()
    run(args.output, trials=args.trials)
