"""Freeze detector recovery on a small seeded, noise-only fixture."""

import runpy
from pathlib import Path

import numpy as np
import pytest


def test_seeded_injections_preserve_reference_recovery():
    script = Path(__file__).resolve().parents[1] / "scripts/task20_injection_study.py"
    evaluate = runpy.run_path(str(script))["evaluate"]
    background = np.random.default_rng(2020).normal(size=(200, 11, 11))
    rows = evaluate(background, np.ones_like(background))
    expected = [197, 167, 200, 129, 200, 200, 6, 9, 200, 200, 200, 200]
    assert len(rows) == len(expected)
    for row, count in zip(rows, expected, strict=True):
        assert row["trials"] == 200
        assert row["recovered"] / 200 == pytest.approx(count / 200, abs=0.025)
    # Detect the grouping limitation: an equal-brightness companion wins some peaks.
    assert rows[3]["recovered"] < rows[1]["recovered"]
