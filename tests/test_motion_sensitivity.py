"""Tests for the reproducible A15 motion-sensitivity simulation."""

import csv

import astropy.units as u
import numpy as np

from scripts.validate_motion_image_injections import _cutout
from scripts.validate_motion_sensitivity import run
from spherex_reduction.preprocessing import PreprocessedImage
from spherex_reduction.quality import NoiseArrays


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


def test_real_image_cutout_injection_is_found_by_the_production_detector():
    shape = (31, 31)
    variance = np.full(shape, 0.01**2)
    noise = NoiseArrays(
        valid=np.ones(shape, dtype=bool),
        variance=variance,
        sigma=np.sqrt(variance),
        weight=1 / variance,
    )
    image = PreprocessedImage(
        science=np.zeros(shape),
        noise=noise,
        unit=u.MJy / u.sr,
        background=0.0,
        background_pixel_count=shape[0] * shape[1],
    )

    detections, x0, y0 = _cutout(image, 15.3, 15.6, 6)

    assert any(np.hypot(d.peak_x + x0 - 15.3, d.peak_y + y0 - 15.6) <= 2 for d in detections)
