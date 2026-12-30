"""Difference imaging in a comparison job runs only where every gate passes (A25, D2)."""

import hashlib

import numpy as np
import pytest
from astropy.io import fits
from test_difference import FADING, NEW
from test_psf_matching import N, grid

from spherex_reduction import difference_mode
from spherex_reduction.comparison import Cutout, compare
from spherex_reduction.difference_mode import difference_targets
from spherex_reduction.difference_noise import SignificanceRefused
from spherex_reduction.wcs import celestial_wcs, pixel_to_sky


@pytest.fixture(scope="module")
def tracked(differenceable_pair):
    return compare(differenceable_pair)


def near(pair, position):
    return [
        item
        for item in pair.residuals
        if np.hypot(item.residual.x - position[0], item.residual.y - position[1]) < 2
    ]


def test_a_pair_that_passes_gives_signed_residuals_linked_to_detections(tracked, tmp_path):
    [pair] = difference_targets(tracked, None, tmp_path / "run")
    assert pair.refused_by is None
    assert list(pair.gates) == ["alignment", "psf_match", "noise", "tails"]
    before, after = ({d.key for d in epoch.detections} for epoch in tracked.epochs)
    [new], [gone] = near(pair, NEW), near(pair, FADING)
    assert new.residual.peak_z > 5 and gone.residual.peak_z < -5
    assert len(new.detection_keys) == 1 and set(new.detection_keys) <= after
    assert len(gone.detection_keys) == 1 and set(gone.detection_keys) <= before
    assert len(pair.residuals) <= 3  # the unchanged stars cancel

    assert pair.sha256 == hashlib.sha256(pair.path.read_bytes()).hexdigest()
    with fits.open(pair.path) as hdus:
        assert hdus["DIFF"].header["NOISE_OK"]
        sky = pixel_to_sky(celestial_wcs(hdus["DIFF"].header), new.residual.x, new.residual.y)
    assert (sky.ra.deg, sky.dec.deg) == pytest.approx((new.ra_deg, new.dec_deg), abs=1e-7)


def test_residuals_of_a_cutout_are_placed_on_the_sky_not_on_the_full_frame(tracked, tmp_path):
    centre = pixel_to_sky(grid().wcs, (N - 1) / 2, (N - 1) / 2)
    [pair] = difference_targets(tracked, Cutout(centre.ra.deg, centre.dec.deg, 30.0), tmp_path)
    assert pair.refused_by is None
    expected = pixel_to_sky(grid().wcs, *NEW)
    [new] = [r for r in pair.residuals if r.residual.peak_z > 20]
    assert abs(new.residual.x - NEW[0]) > 5  # the artifact has its own pixel grid
    assert (new.ra_deg, new.dec_deg) == pytest.approx(
        (expected.ra.deg, expected.dec.deg), abs=6.15 / 3600
    )


@pytest.mark.parametrize(
    ("pixel", "width_arcmin", "reason", "gates"),
    [
        ((160, 160), 5.0, "alignment:too_few_stars", ["alignment"]),
        ((20, 160), 10.0, "coverage:incomplete_cutout", []),
    ],
)
def test_a_closed_gate_is_named_and_nothing_is_written(
    tracked, tmp_path, pixel, width_arcmin, reason, gates
):
    sky = pixel_to_sky(grid().wcs, *pixel)
    [pair] = difference_targets(tracked, Cutout(sky.ra.deg, sky.dec.deg, width_arcmin), tmp_path)
    assert (pair.refused_by, list(pair.gates)) == (reason, gates)
    assert (pair.path, pair.sha256, pair.residuals) == (None, None, ())
    assert not list(tmp_path.iterdir())


def test_the_last_gate_still_stops_the_file(tracked, tmp_path, monkeypatch):
    def heavy_tails(_qualified):
        raise SignificanceRefused("noise:tail_too_heavy_at_3_sigma")

    monkeypatch.setattr(difference_mode, "significance_mask", heavy_tails)
    [pair] = difference_targets(tracked, None, tmp_path)
    assert pair.refused_by == "noise:tail_too_heavy_at_3_sigma"
    assert list(pair.gates) == ["alignment", "psf_match", "noise"]
    assert not list(tmp_path.iterdir())


def test_unsuitable_images_are_refused_before_their_pixels_are_read(
    moving_field, tmp_path, monkeypatch
):
    result = compare(moving_field())
    monkeypatch.setattr(difference_mode, "read_observation", None)
    pairs = difference_targets(result, None, tmp_path)
    assert [pair.refused_by for pair in pairs] == ["suitability:different_detector"] * 2
    assert [pair.archive_ids for pair in pairs] == [d.archive_ids for d in result.suitability]
