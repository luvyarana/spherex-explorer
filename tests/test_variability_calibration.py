"""Regression checks for the synthetic calibration-error experiment."""

import csv
import runpy
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/validate_variability_calibration.py"


def test_calibration_study_is_reproducible_and_records_denominators(tmp_path):
    run = runpy.run_path(str(SCRIPT))["run"]
    first, second = tmp_path / "first.csv", tmp_path / "second.csv"
    run(first, trials=8)
    run(second, trials=8)
    assert first.read_bytes() == second.read_bytes()
    with first.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 18
    assert all(int(row["trials"]) == 8 for row in rows)
    for row in rows:
        count = int(row["false_positive_count"])
        assert 0 <= count <= 8
        assert float(row["false_positive_fraction"]) == count / 8
    with pytest.raises(ValueError, match="positive"):
        run(first, trials=0)


def test_known_calibration_scatter_restores_nominal_false_positive_rate(tmp_path):
    run = runpy.run_path(str(SCRIPT))["run"]
    output = tmp_path / "study.csv"
    run(output, trials=1000)
    with output.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    bright = {
        (float(row["injected_calibration_fraction"]), row["uncertainty_model"]): float(
            row["false_positive_fraction"]
        )
        for row in rows
        if float(row["measurement_fraction"]) == 0.005
    }
    assert bright[0.01, "measurement_only"] > 0.7
    assert bright[0.02, "measurement_only"] > 0.9
    for fraction in (0, 0.01, 0.02):
        assert bright[fraction, "known_injected_scatter"] == pytest.approx(0.05, abs=0.03)
