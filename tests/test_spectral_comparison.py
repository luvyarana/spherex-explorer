"""Tests for the spectral comparison rule (task A20).

Each rule is tested on constructed measurements. The shared fixtures agreed
with Sainy (PR #17) use the real l2b-v20 products when SPHEREX_SAMPLE_FITS
and SPHEREX_SAMPLE_FITS_2 point to them:

* compatible: the real 1D2 wavelength lookup at two positions 5 px apart;
* incompatible calibration: the same pair with one calibration changed;
* insufficient overlap: the A19 star in 1D2 and 2D2, whose bandpasses
  overlap by about 2.6%.
"""

import os
from dataclasses import replace

import numpy as np
import pytest
from astropy.io import fits

from spherex_reduction.spectra import spectral_sample, spectral_wcs, wavelength_at
from spherex_reduction.spectral_comparison import (
    MAX_BANDWIDTH_DIFFERENCE,
    MIN_OVERLAP_FRACTION,
    RESPONSE,
    Reason,
    SpectralMeasurement,
    compatibility,
    exposure_identity,
    from_spectral_sample,
)


def measurement(name="a", wavelength=1.37, bandwidth=0.033, **changes):
    base = SpectralMeasurement(
        archive_id=f"level2_a20_{name}",
        detector=2,
        calibration="l2b-v20/6.4+psffix1",
        method="aperture",
        aperture_radius_pix=2.5,
        epsf_corrected=False,
        flux_unit="uJy",
        value_status="measured",
        wavelength_source="local_response",
        wavelength_um=wavelength,
        bandwidth_um=bandwidth,
        flux=100.0,
        flux_uncertainty=5.0,
    )
    return replace(base, **changes)


def test_identical_setups_at_one_wavelength_are_compatible():
    result = compatibility(measurement("a"), measurement("b"))
    assert result.compatible and result.reasons == ()
    assert result.overlap_fraction == pytest.approx(1.0)
    assert result.bandwidth_difference == 0 and result.fractional_offset == 0
    assert result.response == RESPONSE


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"value_status": "masked", "flux": None, "flux_uncertainty": None}, Reason.NOT_MEASURED),
        ({"value_status": "no_coverage", "flux": None}, Reason.NOT_MEASURED),
        ({"detector": 3}, Reason.DIFFERENT_DETECTOR),
        ({"calibration": "l2b-v21/6.5"}, Reason.DIFFERENT_CALIBRATION),
        ({"flux_unit": "mJy"}, Reason.DIFFERENT_UNIT),
        ({"method": "psf", "aperture_radius_pix": 2.5}, Reason.DIFFERENT_METHOD),
        ({"aperture_radius_pix": 3.0}, Reason.DIFFERENT_APERTURE),
        ({"epsf_corrected": True}, Reason.DIFFERENT_EPSF_CORRECTION),
        ({"wavelength_source": "nominal_band"}, Reason.WAVELENGTH_NOT_LOCAL),
    ],
)
def test_each_rule_blocks_on_its_own(changes, reason):
    result = compatibility(measurement("a"), measurement("b", **changes))
    assert result.reasons == (reason,)
    assert not result.compatible


def test_overlap_limit_is_inclusive_at_eighty_percent():
    bw = 0.04
    at_limit = compatibility(measurement(bandwidth=bw), measurement(wavelength=1.37 + 0.2 * bw,
                                                                    bandwidth=bw))  # fmt: skip
    assert at_limit.overlap_fraction == pytest.approx(MIN_OVERLAP_FRACTION)
    beyond = compatibility(measurement(bandwidth=bw), measurement(wavelength=1.37 + 0.21 * bw,
                                                                  bandwidth=bw))  # fmt: skip
    assert beyond.reasons == (Reason.INSUFFICIENT_OVERLAP,)
    assert beyond.fractional_offset == pytest.approx(0.21 * bw / (1.37 + 0.105 * bw))


def test_bandwidths_must_agree_within_ten_percent():
    near = compatibility(measurement(bandwidth=0.0330), measurement(bandwidth=0.0360))
    assert near.bandwidth_difference == pytest.approx(0.003 / 0.033)
    assert near.compatible  # 9.1%; the narrower band lies inside the wider
    far = compatibility(measurement(bandwidth=0.0330), measurement(bandwidth=0.0370))
    assert far.bandwidth_difference > MAX_BANDWIDTH_DIFFERENCE
    assert far.reasons == (Reason.BANDWIDTH_MISMATCH,)


def test_every_reason_is_reported_together():
    other = measurement("b", wavelength=1.6, detector=3, calibration="x", value_status="masked",
                        flux=None, flux_uncertainty=None)  # fmt: skip
    assert compatibility(measurement("a"), other).reasons == (
        Reason.NOT_MEASURED,
        Reason.DIFFERENT_DETECTOR,
        Reason.DIFFERENT_CALIBRATION,
        Reason.INSUFFICIENT_OVERLAP,
    )


def test_missing_wavelength_blocks_without_inventing_an_overlap():
    missing = measurement("b", wavelength_source="unavailable", wavelength=None, bandwidth=None)
    result = compatibility(measurement("a"), missing)
    assert result.reasons == (Reason.WAVELENGTH_NOT_LOCAL,)
    assert result.overlap_fraction is None and result.fractional_offset is None


def test_the_rule_is_symmetric():
    a = measurement("a", bandwidth=0.033)
    b = measurement("b", wavelength=1.375, bandwidth=0.035, aperture_radius_pix=3.0)
    assert compatibility(a, b) == compatibility(b, a)


SAMPLE = os.environ.get("SPHEREX_SAMPLE_FITS")
SAMPLE_2 = os.environ.get("SPHEREX_SAMPLE_FITS_2")
real = pytest.mark.skipif(not SAMPLE, reason="set SPHEREX_SAMPLE_FITS to a SPHEREx Level 2 file")
both = pytest.mark.skipif(
    not (SAMPLE and SAMPLE_2), reason="set SPHEREX_SAMPLE_FITS and SPHEREX_SAMPLE_FITS_2"
)


def _lookup_pair(path, x=1000.0, y=1000.0, dy=5.0):
    """Two measurements at the real 1D2 wavelengths of (x, y) and (x, y + dy)."""
    detector, calibration = exposure_identity(path)
    with fits.open(path) as hdus:
        wave = spectral_wcs(hdus, hdus["IMAGE"].header)
    first, second = (wavelength_at(wave, x, y + d) for d in (0.0, dy))
    return tuple(
        measurement(name, wavelength=w, bandwidth=b, detector=detector, calibration=calibration)
        for name, (w, b) in (("p", first), ("q", second))
    )


@real
def test_shared_fixture_compatible_pair_from_the_real_lookup():
    a, b = _lookup_pair(SAMPLE)
    result = compatibility(a, b)
    assert result.compatible, result.reasons
    assert 0.9 < result.overlap_fraction < 1.0  # 5 px moves the band ~0.0014 um
    assert a.calibration == "l2b-v20/6.4+psffix1" and a.detector == 2


@real
def test_shared_fixture_one_changed_release_is_incompatible():
    a, b = _lookup_pair(SAMPLE)
    result = compatibility(a, replace(b, calibration="l2b-v21/6.4+psffix1"))
    assert result.reasons == (Reason.DIFFERENT_CALIBRATION,)
    assert result.overlap_fraction > MIN_OVERLAP_FRACTION  # the wavelengths still match


@both
def test_shared_fixture_real_pair_has_insufficient_overlap():
    from astropy.stats import sigma_clipped_stats
    from photutils import use_future_column_names
    from photutils.detection import DAOStarFinder

    from spherex_reduction.wcs import celestial_wcs, pixel_to_sky

    with fits.open(SAMPLE) as hdus:
        science = hdus["IMAGE"].data.astype(float)
        header = hdus["IMAGE"].header
    cut = science[900:1100, 900:1100]
    _, median, noise = sigma_clipped_stats(cut[np.isfinite(cut)], sigma=3.0)
    with use_future_column_names():
        found = DAOStarFinder(threshold=30 * noise, fwhm=2.0)(np.nan_to_num(cut - median))
    best = found[np.argmax(found["peak"])]
    star = pixel_to_sky(celestial_wcs(header), 900 + best["x_centroid"], 900 + best["y_centroid"])

    a, b = (
        from_spectral_sample(
            spectral_sample(path, star, radius=2.5, annulus=(5, 9)),
            detector=exposure_identity(path)[0],
            calibration=exposure_identity(path)[1],
            aperture_radius_pix=2.5,
        )
        for path in (SAMPLE, SAMPLE_2)
    )
    result = compatibility(a, b)
    assert result.reasons == (Reason.INSUFFICIENT_OVERLAP,)
    assert result.overlap_fraction == pytest.approx(0.026, abs=0.003)
    assert result.fractional_offset == pytest.approx(0.0234, abs=0.001)
