"""Tests for display previews (task 11).

The preview fixture is a small image with known values, so every grey level can
be computed by hand from the documented formula. A real SPHEREx file is
previewed when SPHEREX_SAMPLE_FITS points to one.
"""

import hashlib
import io
import os
import zlib

import numpy as np
import pytest
from astropy.io import fits

from spherex_reduction.display import DisplayStretch, choose_stretch, preview, render
from spherex_reduction.quality import flag_bits, noise_arrays


@pytest.fixture
def preview_fixture():
    """4 x 5 image: a ramp from 0 to 1.9 in steps of 0.1, one NaN, one masked pixel."""
    science = np.arange(20, dtype=float).reshape(4, 5) / 10.0
    science[1, 1] = np.nan
    valid = np.ones((4, 5), bool)
    valid[2, 3] = False
    return science, valid


def expected_grey(value, vmin, vmax, a=0.1):
    t = min(max((value - vmin) / (vmax - vmin), 0.0), 1.0)
    return int(np.rint(255 * np.arcsinh(t / a) / np.arcsinh(1 / a)))


def test_stretch_matches_the_documented_formula(preview_fixture):
    science, valid = preview_fixture
    stretch = DisplayStretch(vmin=0.2, vmax=1.6)
    shown = render(science, stretch, valid)
    flipped = np.flipud(shown.grey)  # back to FITS orientation
    for (y, x), value in np.ndenumerate(science):
        if np.isfinite(value) and valid[y, x]:
            assert flipped[y, x] == expected_grey(value, 0.2, 1.6), (y, x)
    assert flipped[0, 0] == 0 and flipped[3, 4] == 255  # clipped below and above


def test_invalid_pixels_are_transparent_not_dark(preview_fixture):
    science, valid = preview_fixture
    shown = render(science, DisplayStretch(0.0, 1.9), valid)
    alpha = np.flipud(shown.alpha)
    assert alpha[1, 1] == 0 and alpha[2, 3] == 0  # NaN and masked
    assert (alpha == 255).sum() == 18


def test_display_orientation_puts_fits_row_zero_at_the_bottom(preview_fixture):
    science, valid = preview_fixture
    shown = render(science, DisplayStretch(0.0, 1.9, stretch="linear"), valid)
    assert shown.grey[-1, 0] == 0  # FITS (0, 0) = 0.0, bottom-left
    assert shown.grey[0, -1] == 255  # FITS (3, 4) = 1.9, top-right


def test_percentile_range_uses_only_valid_pixels(preview_fixture):
    science, valid = preview_fixture
    science = science.copy()
    science[2, 3] = 1e6  # masked outlier must not set the range
    stretch = choose_stretch(science, valid, percentiles=(0, 100))
    assert (stretch.vmin, stretch.vmax) == (0.0, 1.9)


def test_calibrated_science_is_unchanged(preview_fixture):
    science, valid = preview_fixture
    before = science.copy()
    science.setflags(write=False)  # any in-place write would raise
    preview(science, valid)
    assert np.array_equal(science, before, equal_nan=True)


def test_preview_is_repeatable_byte_for_byte(preview_fixture):
    science, valid = preview_fixture
    first = preview(science, valid).png()
    second = preview(science.copy(), valid.copy()).png()
    assert hashlib.sha256(first).hexdigest() == hashlib.sha256(second).hexdigest()


def test_stored_stretch_reproduces_the_preview(preview_fixture):
    science, valid = preview_fixture
    original = preview(science, valid, percentiles=(5, 95), softening=0.05)
    restored = DisplayStretch.from_dict(original.stretch.to_dict())
    assert restored == original.stretch
    assert render(science, restored, valid).png() == original.png()


def test_one_stretch_shows_two_images_on_the_same_scale(preview_fixture):
    science, valid = preview_fixture
    stretch = choose_stretch(science, valid)
    brighter = science + 0.1
    assert (
        np.flipud(render(brighter, stretch, valid).grey)
        >= np.flipud(render(science, stretch, valid).grey)
    ).all()


def test_flat_image_gets_a_usable_range():
    stretch = choose_stretch(np.full((3, 3), 0.25))
    assert stretch.vmin < 0.25 < stretch.vmax


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"vmin": 1.0, "vmax": 1.0}, "vmax > vmin"),
        ({"vmin": 0.0, "vmax": float("nan")}, "finite"),
        ({"vmin": 0.0, "vmax": 1.0, "stretch": "log"}, "stretch must be"),
        ({"vmin": 0.0, "vmax": 1.0, "softening": 0.0}, "softening"),
    ],
)
def test_bad_stretch_parameters_are_refused(kwargs, message):
    with pytest.raises(ValueError, match=message):
        DisplayStretch(**kwargs)


def test_no_valid_pixels_is_refused():
    with pytest.raises(ValueError, match="no valid pixels"):
        choose_stretch(np.full((2, 2), np.nan))


def test_png_is_well_formed(preview_fixture):
    science, valid = preview_fixture
    data = preview(science, valid).png()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    stream = io.BytesIO(data[8:])
    chunks = []
    while True:
        length = int.from_bytes(stream.read(4), "big")
        kind = stream.read(4)
        body = stream.read(length)
        crc = int.from_bytes(stream.read(4), "big")
        assert crc == zlib.crc32(kind + body) & 0xFFFFFFFF
        chunks.append((kind, body))
        if kind == b"IEND":
            break
    assert [k for k, _ in chunks] == [b"IHDR", b"IDAT", b"IEND"]
    width, height = (
        int.from_bytes(chunks[0][1][:4], "big"),
        int.from_bytes(chunks[0][1][4:8], "big"),
    )
    assert (width, height) == (5, 4)
    raw = zlib.decompress(chunks[1][1])
    assert len(raw) == height * (1 + 2 * width)


SAMPLE = os.environ.get("SPHEREX_SAMPLE_FITS")


@pytest.mark.skipif(not SAMPLE, reason="set SPHEREX_SAMPLE_FITS to a SPHEREx Level 2 file")
def test_real_preview_leaves_the_file_arrays_untouched():
    with fits.open(SAMPLE) as hdus:
        science = hdus["IMAGE"].data.astype(float)
        variance = hdus["VARIANCE"].data.astype(float)
        flags = hdus["FLAGS"].data
        bits = flag_bits(hdus["FLAGS"].header)
    digest = hashlib.sha256(science.tobytes()).hexdigest()
    valid = noise_arrays(science, variance, flags, bits).valid
    shown = preview(science, valid)
    assert hashlib.sha256(science.tobytes()).hexdigest() == digest
    assert shown.grey.shape == science.shape
    assert (shown.alpha == 255).mean() == pytest.approx(valid.mean())
    assert shown.stretch.vmin < np.nanmedian(science[valid]) < shown.stretch.vmax
