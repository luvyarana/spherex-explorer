"""Tests for the difference variance and its blank-sky qualification (task 16).

Scenes reuse the Task 15 pair: the reference has FWHM 2.0 px and the target
2.6 px, so Task 14 smooths the reference with a kernel, which correlates its
noise. The input noise is known exactly (NOISE), so the propagated variance
can be checked against it.
"""

from dataclasses import replace

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import Sip
from test_difference import ALIGNED, ALLOWED, NEW, scene
from test_psf_matching import grid

from spherex_reduction.alignment import AlignedImage
from spherex_reduction.difference import subtract
from spherex_reduction.difference_noise import (
    MAX_MEDIAN_Z,
    SCATTER_RANGE,
    NoiseReason,
    SignificanceRefused,
    difference_variance,
    qualify,
    write_difference_fits,
)
from spherex_reduction.psf_matching import match_psf_and_scale, model_error_variance
from spherex_reduction.wcs import celestial_wcs


def difference():
    _, ref, tgt = scene()
    g = grid()
    return subtract(g, ALLOWED, ALIGNED, match_psf_and_scale(g, ref, tgt))


def test_the_variance_qualifies_and_significance_is_released():
    qd = qualify(difference())
    q = qd.qualification
    assert q.open and q.reason is NoiseReason.OPEN, q
    assert abs(q.median_z) <= MAX_MEDIAN_Z
    assert q.scatter_z == pytest.approx(1.0, abs=0.06)
    z = qd.significance()
    assert np.nanmax(z[int(NEW[1]) - 2 : int(NEW[1]) + 3, int(NEW[0]) - 2 : int(NEW[0]) + 3]) > 20
    assert np.nanstd(z[qd.blank]) == pytest.approx(1.0, abs=0.1)


def test_the_variance_adds_both_inputs_the_scale_and_both_model_errors():
    d = difference()
    var = difference_variance(d)
    a, b = d.reference, d.target
    sky = np.nanmedian(a.science[d.valid])
    expected = b.variance + d.scale**2 * a.variance + ((a.science - sky) * d.scale_uncertainty) ** 2
    # this pair needs none (the pixel kernel matches it); set both terms to see them added
    d = replace(d, match={**d.match, "model_error_pix": 0.2, "profile_error": 0.05})
    var = difference_variance(d)
    expected += model_error_variance(d.scale * a.science, 0.2, 0.05)
    assert np.allclose(var[d.valid], expected[d.valid], equal_nan=True)
    assert np.isfinite(var[d.valid]).all()  # a mask does not blank its neighbours
    assert np.isnan(var[~d.valid]).all()
    # the reference was smoothed: its per-pixel variance fell, as the kernel says
    assert np.nanmedian(a.variance) < np.nanmedian(b.variance)


def test_correlated_noise_shows_in_aperture_sums_not_in_pixels():
    q = qualify(difference()).qualification
    assert q.apertures >= 50
    # each matched reference pixel shares noise with its neighbours, so sums of
    # D over an aperture scatter more than independent pixels predict
    assert q.aperture_scatter_z > 1.1 and q.scatter_z < 1.06


def test_an_underestimated_variance_is_refused():
    # understated inputs already close Task 14's chi-square gate, so understate
    # the matched variances after subtraction to reach Task 16's own check
    d = difference()
    shrink = lambda img: AlignedImage(img.science, 0.4 * img.variance, img.valid)  # noqa: E731
    qd = qualify(replace(d, reference=shrink(d.reference), target=shrink(d.target)))
    assert not qd.qualification.open
    assert qd.qualification.reason is NoiseReason.SCATTER_OUT_OF_RANGE
    assert qd.qualification.scatter_z > SCATTER_RANGE[1]
    with pytest.raises(SignificanceRefused, match="noise:scatter_out_of_range"):
        qd.significance()


def test_a_background_offset_left_in_the_difference_is_refused():
    d = difference()
    shifted = replace(d, science=d.science + 0.3 * np.sqrt(np.nanmedian(difference_variance(d))))
    q = qualify(shifted).qualification
    assert q.reason is NoiseReason.OFFSET_TOO_LARGE and q.median_z > MAX_MEDIAN_Z


def test_too_little_blank_sky_is_refused():
    d = difference()
    valid = np.zeros_like(d.valid)
    valid[:20, :20] = True
    q = qualify(replace(d, valid=valid)).qualification
    assert q.reason is NoiseReason.TOO_LITTLE_BLANK_SKY and not q.open


def test_the_artifact_carries_variance_mask_and_provenance(tmp_path):
    qd = qualify(difference())
    path = write_difference_fits(qd, tmp_path / "diff.fits", wcs=grid().wcs)
    with fits.open(path) as hdus:
        h = hdus["DIFF"].header
        assert (h["REF_ID"], h["TGT_ID"]) == qd.difference.archive_ids
        assert h["NOISE_OK"] is True and h["NOISEWHY"] == "open"
        assert h["SCALE_K"] == pytest.approx(qd.difference.scale)
        assert h["CTYPE1"] == "RA---TAN"
        assert np.array_equal(hdus["VALID"].data.astype(bool), qd.difference.valid)
        assert np.allclose(hdus["VARIANCE"].data, qd.variance, equal_nan=True, rtol=1e-6)
    with pytest.raises(OSError):
        write_difference_fits(qd, path)  # never overwrites


def test_the_artifact_keeps_the_detector_distortion(tmp_path):
    distorted = grid().wcs
    distorted.wcs.ctype = ["RA---TAN-SIP", "DEC--TAN-SIP"]
    a = np.zeros((3, 3))
    a[2, 0] = 1e-5  # 0.2 pixels at the image edge
    distorted.sip = Sip(a, np.zeros((3, 3)), None, None, distorted.wcs.crpix)
    path = write_difference_fits(qualify(difference()), tmp_path / "sip.fits", wcs=distorted)
    stored = celestial_wcs(fits.getheader(path, "DIFF"))
    # 1e-7 degree is 0.0004 arcsec; the distortion here is about 1.5 arcsec
    assert np.allclose(
        stored.all_pix2world(5, 300, 0), distorted.all_pix2world(5, 300, 0), rtol=0, atol=1e-7
    )


def test_the_scale_error_does_not_charge_the_sky():
    # c is fitted after k, so a brighter sky in the reference must not add
    # noise through k's uncertainty: only light above the sky carries it
    d = replace(difference(), scale_uncertainty=0.05)
    bright = replace(
        d,
        reference=AlignedImage(d.reference.science + 10.0, d.reference.variance, d.reference.valid),
    )
    assert np.allclose(difference_variance(bright), difference_variance(d), equal_nan=True)
