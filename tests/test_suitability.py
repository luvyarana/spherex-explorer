"""Tests for the scientific suitability gate (task A1).

Pair scenes are built from exposure summaries with TAN WCSs and a linear
wavelength map (the detector's wavelength changes along y, as SPHEREx's
filter does). The real l2b-v20 pair is checked when SPHEREX_SAMPLE_FITS and
SPHEREX_SAMPLE_FITS_2 point to it.
"""

import json
import os

import astropy.units as u
import numpy as np
import pytest
from astropy.time import Time
from astropy.wcs import WCS

from spherex_reduction.footprint import footprint_from_wcs
from spherex_reduction.suitability import (
    MIN_USABLE_FRACTION,
    Capability,
    ExposureSummary,
    Reason,
    assess_pair,
    summarize_exposure,
)
from spherex_reduction.wcs import pixel_to_sky

N = 256
PIX = 6.15 / 3600
T0 = Time("2025-08-03T00:00:00", scale="utc")
PER_PIX = (1.09 - 1.67) / 2040  # um per row, as detector 2


class LinearWave:
    """Wavelength map linear in y, as the stand-in for an alternate WCS."""

    world_axis_units = ("um", "um")

    def __init__(self, at_y0=1.40, per_pix=PER_PIX, bandwidth=0.033):
        self.at_y0, self.per_pix, self.bandwidth = at_y0, per_pix, bandwidth

    def pixel_to_world_values(self, x, y):
        y = np.asarray(y, float)
        return self.at_y0 + self.per_pix * y, np.full_like(y, self.bandwidth)


WAVE = LinearWave()


def summary(name, *, ra=150.0, dec=30.0, hours=0.0, detector=2, calibration="l2b-v20/6.4",
            calibrated=True, has_flags=True, has_variance=True, usable=None,
            wave=...):  # fmt: skip
    wave = WAVE if wave is ... else wave
    w = WCS(naxis=2)
    w.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    w.wcs.crval = [ra, dec]
    w.wcs.crpix = [N / 2 + 0.5, N / 2 + 0.5]
    w.wcs.cdelt = [-PIX, PIX]
    return ExposureSummary(
        f"level2_a1_{name}", T0 + hours * u.hour, detector, calibration, calibrated, has_flags,
        has_variance, np.ones((N, N), bool) if usable is None else usable, w, wave,
        footprint_from_wcs(w, (N, N)),
    )  # fmt: skip


def reasons(decision, capability):
    return next(d.reasons for d in decision.decisions if d.capability is capability)


def test_a_matched_pair_allows_everything_and_prefers_difference():
    d = assess_pair(summary("a"), summary("b", hours=2.0))
    assert all(x.allowed for x in d.decisions)
    assert d.fallback is Capability.DIFFERENCE and d.fallback_reason is None
    assert d.shared.usable_fraction == 1.0 and d.shared.passband_fraction == 1.0
    assert d.shared.sampled_points == (N // 32) ** 2
    assert d.separation_hours == pytest.approx(2.0)


def test_a_small_pointing_shift_keeps_the_passband():
    shifted = summary("b", dec=30.0 + 6 * PIX, hours=2.0)  # 6 rows: 0.0017 um of a 0.033 band
    d = assess_pair(summary("a"), shifted)
    assert d.allowed(Capability.DIFFERENCE) and d.shared.passband_fraction == 1.0


def test_a_passband_mismatch_blocks_only_differencing():
    far_row = summary("b", dec=30.0 + 120 * PIX, hours=2.0)  # 120 rows: 0.034 um, a full band
    d = assess_pair(summary("a"), far_row)
    assert reasons(d, Capability.DIFFERENCE) == (Reason.PASSBAND_MISMATCH,)
    assert d.shared.passband_fraction == 0.0
    assert d.allowed(Capability.DIRECT_TRACKING) and d.allowed(Capability.MEASUREMENT)
    assert d.fallback is Capability.DIRECT_TRACKING
    assert d.fallback_reason is Reason.PASSBAND_MISMATCH


def test_a_region_where_the_passbands_meet_allows_differencing():
    # same pointing, but b's wavelength runs the other way: they agree only on row 144
    crossing = LinearWave(at_y0=1.40 + 2 * 144 * PER_PIX, per_pix=-PER_PIX)
    a, b = summary("a"), summary("b", hours=2.0, wave=crossing)
    whole = assess_pair(a, b)
    assert reasons(whole, Capability.DIFFERENCE) == (Reason.PASSBAND_MISMATCH,)
    assert whole.shared.passband_fraction == pytest.approx(1 / 8)  # one grid row of eight
    centre = pixel_to_sky(a.wcs, 144.0, 144.0)
    cutout = assess_pair(a, b, region=(centre, 10 * PIX))
    assert cutout.allowed(Capability.DIFFERENCE) and cutout.shared.passband_fraction == 1.0
    assert 0 < cutout.shared.sampled_points < whole.shared.sampled_points


def test_detector_and_calibration_must_match_for_differencing_only():
    d = assess_pair(summary("a"), summary("b", hours=2, detector=3, calibration="l2b-v21/6.5"))
    assert reasons(d, Capability.DIFFERENCE) == (
        Reason.DIFFERENT_DETECTOR,
        Reason.DIFFERENT_CALIBRATION,
    )
    assert d.allowed(Capability.DIRECT_TRACKING)
    unknown = assess_pair(summary("a", detector=None, calibration=None),
                          summary("b", hours=2, detector=None, calibration=None))  # fmt: skip
    assert reasons(unknown, Capability.DIFFERENCE) == (
        Reason.DIFFERENT_DETECTOR,
        Reason.DIFFERENT_CALIBRATION,
    )  # unknown never counts as matched


def test_missing_variance_falls_back_to_measurement():
    d = assess_pair(summary("a"), summary("b", hours=2, has_variance=False))
    assert reasons(d, Capability.DIRECT_TRACKING) == (Reason.NO_VARIANCE,)
    assert reasons(d, Capability.DIFFERENCE) == (Reason.NO_VARIANCE,)
    assert d.allowed(Capability.MEASUREMENT)
    assert (d.fallback, d.fallback_reason) == (Capability.MEASUREMENT, Reason.NO_VARIANCE)


def test_uncalibrated_or_unflagged_images_can_only_be_browsed():
    d = assess_pair(summary("a", calibrated=False), summary("b", hours=2, has_flags=False))
    assert reasons(d, Capability.MEASUREMENT) == (Reason.UNCALIBRATED_UNIT, Reason.NO_FLAGS)
    assert d.allowed(Capability.BROWSE)
    assert (d.fallback, d.fallback_reason) == (Capability.BROWSE, Reason.UNCALIBRATED_UNIT)


def test_pairs_without_shared_sky_or_time_cannot_be_tracked():
    apart = assess_pair(summary("a"), summary("b", ra=160.0, hours=2))
    assert reasons(apart, Capability.DIRECT_TRACKING) == (Reason.NO_OVERLAP,)
    assert apart.shared.sampled_points == 0 and apart.shared.usable_fraction is None
    assert (apart.fallback, apart.fallback_reason) == (Capability.MEASUREMENT, Reason.NO_OVERLAP)
    same = assess_pair(summary("a"), summary("b"))
    assert reasons(same, Capability.DIRECT_TRACKING) == (Reason.SAME_EPOCH,)


def test_too_few_usable_pixels_and_no_wavelength_block_differencing():
    half = np.ones((N, N), bool)
    half[:, : int(N * (1 - MIN_USABLE_FRACTION)) + 32] = False  # under half usable
    d = assess_pair(summary("a"), summary("b", hours=2, usable=half))
    assert reasons(d, Capability.DIFFERENCE) == (Reason.TOO_FEW_USABLE_PIXELS,)
    assert d.shared.usable_fraction < MIN_USABLE_FRACTION
    d = assess_pair(summary("a"), summary("b", hours=2, wave=None))
    assert reasons(d, Capability.DIFFERENCE) == (Reason.WAVELENGTH_UNAVAILABLE,)


def test_decision_is_json_ready():
    d = assess_pair(summary("a"), summary("b", dec=30.0 + 120 * PIX, hours=2.0))
    loaded = json.loads(json.dumps(d.to_dict()))
    assert loaded["fallback"] == "direct_tracking"
    assert loaded["fallback_reason"] == "passband_mismatch"
    assert loaded["decisions"]["difference"] == {"allowed": False, "reasons": ["passband_mismatch"]}


def test_summaries_are_read_from_fits(science_frame):
    full = summarize_exposure(science_frame("a").path, archive_id="level2_a1_frame_a")
    assert full.archive_id == "level2_a1_frame_a"
    assert full.calibrated and full.has_flags and full.has_variance and full.usable.all()
    assert full.wave_wcs is None and full.detector is None  # the fixture has neither
    bare = summarize_exposure(
        science_frame("b", omit=("VARIANCE",), bad_pixels=[(3, 4)]).path,
        archive_id="level2_a1_frame_b",
    )
    assert not bare.has_variance and not bare.usable[3, 4] and bare.usable.sum() == 32 * 32 - 1


SAMPLE = os.environ.get("SPHEREX_SAMPLE_FITS")
SAMPLE_2 = os.environ.get("SPHEREX_SAMPLE_FITS_2")


@pytest.mark.skipif(not (SAMPLE and SAMPLE_2), reason="set SPHEREX_SAMPLE_FITS and _2")
def test_real_pair_is_tracked_but_never_differenced():
    a, b = summarize_exposure(SAMPLE), summarize_exposure(SAMPLE_2)
    assert (a.detector, a.calibration) == (2, "l2b-v20/6.4+psffix1")
    assert (b.detector, b.calibration) == (a.detector, a.calibration)
    d = assess_pair(a, b)
    assert reasons(d, Capability.DIFFERENCE) == (Reason.PASSBAND_MISMATCH,)
    assert d.shared.passband_fraction < 0.05
    assert d.allowed(Capability.DIRECT_TRACKING) and d.allowed(Capability.MEASUREMENT)
    assert (d.fallback, d.fallback_reason) == (Capability.DIRECT_TRACKING,
                                               Reason.PASSBAND_MISMATCH)  # fmt: skip
    assert d.separation_hours == pytest.approx(129 / 3600, abs=0.01)
