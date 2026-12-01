"""Tests for the reproducible A15 motion-sensitivity simulation."""

import csv

from scripts.validate_motion_sensitivity import run


def test_simulation_writes_a_deterministic_full_parameter_grid(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"

    run(first, trials=2, control_trials=5)
    run(second, trials=2, control_trials=5)

    assert first.read_bytes() == second.read_bytes()
    with first.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 3 * 3 * 4
    assert {int(row["snr"]) for row in rows} == {6, 10, 20}
    assert {int(row["baseline_hours"]) for row in rows} == {2, 24, 84}
    assert {int(row["end_displacement_arcsec"]) for row in rows} == {10, 50, 200, 1000}
    assert all(int(row["stationary_control_trials"]) == 5 for row in rows)
