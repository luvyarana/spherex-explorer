"""Tests for spherex_reduction.quality (tracker task 9).

Synthetic arrays cover each rule exactly; a real SPHEREx Level 2 file is
tested when SPHEREX_SAMPLE_FITS points to one (FITS files are never committed).
"""

import os
import warnings

import numpy as np
import pytest
from astropy.io import fits
from astropy.io.fits.verify import VerifyWarning

from spherex_reduction.quality import (
    DEFAULT_REJECT,
    INFORMATIONAL,
    SKY_INFORMATIONAL,
    bit_counts,
    flag_bits,
    noise_arrays,
    reject_mask,
    sky_reject,
)

# The bit map in SPHEREx Level 2 FLAGS headers (l2b-v20 and DR1 l2b-v27).
BITS = {
    "MP_TRANSIENT": 0,
    "MP_OVERFLOW": 1,
    "MP_SUR_ERROR": 2,
    "MP_PHANTOM": 4,
    "MP_REFERENCE": 5,
    "MP_NONFUNC": 6,
    "MP_DICHROIC": 7,
    "MP_MISSING_DATA": 9,
    "MP_HOT": 10,
    "MP_COLD": 11,
    "MP_FULLSAMPLE": 12,
    "MP_PHANMISS": 14,
    "MP_NONLINEAR": 15,
    "MP_PERSIST": 17,
    "MP_OUTLIER": 19,
    "MP_SOURCE": 21,
}


def flags_header():
    h = fits.Header()
    h["EXTNAME"] = "FLAGS"
    with warnings.catch_warnings():
        # names longer than 8 characters become HIERARCH cards, as in real files
        warnings.simplefilter("ignore", VerifyWarning)
        for name, bit in BITS.items():
            h[name] = bit
    return h


def test_flag_bits_read_from_header():
    assert flag_bits(flags_header()) == BITS


def test_flag_bit_out_of_range_rejected():
    h = flags_header()
    h["MP_BOGUS"] = 40
    with pytest.raises(ValueError, match="MP_BOGUS"):
        flag_bits(h)


@pytest.mark.parametrize("name", sorted(DEFAULT_REJECT))
def test_each_reject_bit_masks_its_pixel(name):
    flags = np.zeros((2, 2), dtype=np.int32)
    flags[0, 1] = 1 << BITS[name]
    mask = reject_mask(flags, BITS)
    assert mask.tolist() == [[False, True], [False, False]]


@pytest.mark.parametrize("name", ["MP_SOURCE", "MP_FULLSAMPLE", "MP_DICHROIC"])
def test_informational_bits_keep_the_pixel(name):
    flags = np.full((2, 2), 1 << BITS[name], dtype=np.int32)
    assert not reject_mask(flags, BITS).any()


def test_undocumented_bit_is_rejected():
    flags = np.array([[1 << 3, 1 << 31]], dtype=np.int64).astype(np.int32)  # bit 31 reads negative
    assert reject_mask(flags, BITS).tolist() == [[True, True]]


def test_unknown_reject_name_is_an_error():
    with pytest.raises(KeyError, match="MP_NOPE"):
        reject_mask(np.zeros((1, 1), np.int32), BITS, reject={"MP_NOPE"})


def test_bit_counts_names_documented_and_undocumented_bits():
    flags = np.array([1 << 21, 1 << 21, (1 << 6) | (1 << 3)], dtype=np.int32)
    assert bit_counts(flags, BITS) == {"bit3": 1, "MP_NONFUNC": 1, "MP_SOURCE": 2}


def test_variance_sigma_and_weight_are_distinct():
    image = np.array([[1.0, 2.0]])
    var = np.array([[4.0, 0.25]])
    flags = np.zeros((1, 2), np.int32)
    n = noise_arrays(image, var, flags, BITS)
    assert n.valid.all()
    np.testing.assert_allclose(n.variance, [[4.0, 0.25]])
    np.testing.assert_allclose(n.sigma, [[2.0, 0.5]])
    np.testing.assert_allclose(n.weight, [[0.25, 4.0]])


@pytest.mark.parametrize(
    "image, var, flag",
    [
        (np.nan, 1.0, 0),  # image missing
        (1.0, np.nan, 0),  # variance missing
        (1.0, np.inf, 0),  # variance infinite
        (1.0, 0.0, 0),  # zero variance is not "no noise"
        (1.0, -1.0, 0),  # negative variance
        (1.0, 1.0, 1 << 6),  # MP_NONFUNC
    ],
    ids=["nan-image", "nan-var", "inf-var", "zero-var", "neg-var", "flagged"],
)
def test_invalid_samples_never_become_zero_noise(image, var, flag):
    n = noise_arrays(np.array([[image]]), np.array([[var]]), np.array([[flag]], np.int32), BITS)
    assert not n.valid[0, 0]
    assert np.isnan(n.variance[0, 0]) and np.isnan(n.sigma[0, 0])
    assert n.weight[0, 0] == 0.0  # contributes nothing to a weighted sum


def test_source_pixel_keeps_its_noise():
    n = noise_arrays(np.ones((1, 1)), np.full((1, 1), 9.0), np.full((1, 1), 1 << 21), BITS)
    assert n.valid[0, 0] and n.sigma[0, 0] == 3.0


def test_inputs_are_not_modified():
    image = np.array([[1.0, np.nan]])
    var = np.array([[0.0, 1.0]])
    before = (image.copy(), var.copy())
    noise_arrays(image, var, np.zeros((1, 2), np.int32), BITS)
    np.testing.assert_array_equal(image, before[0])
    np.testing.assert_array_equal(var, before[1])


def test_shape_mismatch_raises():
    with pytest.raises(ValueError, match="shape mismatch"):
        noise_arrays(np.ones((2, 2)), np.ones((2, 3)), np.zeros((2, 2), np.int32), BITS)


def test_sky_policy_rejects_source_but_keeps_other_informational_bits():
    assert SKY_INFORMATIONAL == INFORMATIONAL - {"MP_SOURCE"}
    reject = sky_reject(BITS)
    assert "MP_SOURCE" in reject and "MP_TRANSIENT" in reject
    assert not reject & {"MP_FULLSAMPLE", "MP_DICHROIC"}
    flags = np.array(
        [0, 1 << BITS["MP_SOURCE"], 1 << BITS["MP_FULLSAMPLE"], 1 << BITS["MP_DICHROIC"], 1 << 3],
        dtype=np.int32,
    )
    # source measurement (default) keeps SOURCE; sky estimation rejects it
    assert reject_mask(flags, BITS).tolist() == [False, False, False, False, True]
    assert reject_mask(flags, BITS, sky_reject(BITS)).tolist() == [False, True, False, False, True]


def test_sky_policy_on_a_dr1_style_header():
    header = fits.Header()
    for bit, name in [(0, "TRANSIENT"), (7, "DICHROIC"), (21, "SOURCE"), (26, "BLOOM")]:
        header[f"MSKN{bit:04d}"] = name
        header[f"MSKM{bit:04d}"] = 1 << bit
    bits = flag_bits(header)
    assert sky_reject(bits) == {"MP_TRANSIENT", "MP_SOURCE", "MP_BLOOM"}


SAMPLE = os.environ.get("SPHEREX_SAMPLE_FITS")


@pytest.mark.skipif(not SAMPLE, reason="set SPHEREX_SAMPLE_FITS to a SPHEREx Level 2 file")
def test_real_spherex_image():
    with fits.open(SAMPLE) as hdul:
        bits = flag_bits(hdul["FLAGS"].header)
        assert "MP_SOURCE" in bits
        single_flags = np.array([1 << bit for bit in bits.values()], dtype=np.int64)
        expected = [name not in INFORMATIONAL for name in bits]
        assert reject_mask(single_flags, bits).tolist() == expected
        n = noise_arrays(hdul["IMAGE"].data, hdul["VARIANCE"].data, hdul["FLAGS"].data, bits)
    assert 0.9 < n.valid.mean() < 1.0  # most pixels usable, some rejected
    assert np.all(n.weight[~n.valid] == 0) and np.all(n.weight[n.valid] > 0)
    assert np.all(np.isnan(n.sigma[~n.valid])) and np.all(np.isfinite(n.sigma[n.valid]))
    with fits.open(SAMPLE) as hdul:
        sky = noise_arrays(
            hdul["IMAGE"].data, hdul["VARIANCE"].data, hdul["FLAGS"].data, bits, sky_reject(bits)
        )
    assert not np.any(sky.valid & ~n.valid)  # the sky mask is stricter, never looser
    assert sky.valid.mean() < n.valid.mean()  # MP_SOURCE pixels are removed


def test_dr1_mask_cards_preserve_source_and_reject_artifacts():
    header = fits.Header()
    for bit, name in [(0, "TRANSIENT"), (21, "SOURCE"), (26, "BLOOM")]:
        header[f"MSKN{bit:04d}"] = name
        header[f"MSKM{bit:04d}"] = 1 << bit
    bits = flag_bits(header)
    assert bits == {"MP_TRANSIENT": 0, "MP_SOURCE": 21, "MP_BLOOM": 26}
    flags = np.array([0, 1, 1 << 21, 1 << 26, 1 << 30])
    assert reject_mask(flags, bits).tolist() == [False, True, False, True, True]


def test_unrecognized_documented_flag_is_rejected():
    header = fits.Header({"MSKN0006": "NON_FUNC", "MSKM0006": 1 << 6})
    bits = flag_bits(header)
    assert bits == {"MP_NON_FUNC": 6}
    assert reject_mask(np.array([0, 1 << 6]), bits).tolist() == [False, True]


def test_dr1_flag_mask_must_agree_with_plane_number():
    header = fits.Header({"MSKN0001": "OVERFLOW", "MSKM0001": 1})
    with pytest.raises(ValueError, match="Invalid bit mask"):
        flag_bits(header)
