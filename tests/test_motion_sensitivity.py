"""Tests for the reproducible A15 motion-sensitivity simulation."""

import csv

import astropy.units as u
import numpy as np
from astropy.coordinates import SkyCoord

from scripts.validate_motion_image_injections import _cutout
from scripts.validate_motion_sensitivity import _detection, _seed_clears_rate_floor, run
from scripts.validate_motion_stationary_density import run as run_stationary_density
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
    assert all("stationary_false_percent_after_seed_significance" in row for row in rows)


def test_seed_significance_rejects_noise_pair_and_keeps_clear_mover():
    origin = SkyCoord(150, 30, unit="deg")
    start = _detection(0, "target", origin, 0, 0.5)
    noise_offset = origin.directional_offset_by(90 * u.deg, 2.4 * u.arcsec)
    clear_offset = origin.directional_offset_by(90 * u.deg, 5.0 * u.arcsec)

    assert not _seed_clears_rate_floor(start, _detection(1, "target", noise_offset, 2, 0.5))
    assert _seed_clears_rate_floor(start, _detection(1, "target", clear_offset, 2, 0.5))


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


def test_stationary_density_smoke(tmp_path):
    output = tmp_path / "density.csv"
    run_stationary_density(output, source_counts=(4,), trials=1)

    with output.open(newline="") as stream:
        (row,) = csv.DictReader(stream)
    assert row["seed"] == "15018"
    assert row["stationary_sources_per_epoch"] == "4"
    assert row["trials"] == "1"
    assert int(row["fields_with_false_tracks"]) == bool(int(row["total_false_tracks"]))
