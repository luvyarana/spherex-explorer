"""Pixel quality masks and noise arrays for SPHEREx Level 2 images (tracker task 9).

The FLAGS extension stores one 32-bit integer per pixel; each set bit is a
condition. The bit numbers are documented in the FLAGS header itself as
``MP_<NAME> = <bit>`` keywords, so they are read from each file rather than
hard-coded. DR1 instead uses numbered ``MSKN####`` / ``MSKM####`` cards.

The Classical V1 default keeps only the informational flags MP_SOURCE,
MP_FULLSAMPLE and MP_DICHROIC. All other set bits, including MP_TRANSIENT
and undocumented bits, make a pixel unusable.

Sky (background) estimation uses a stricter, named policy: the same, but
MP_SOURCE is also rejected, because a star would bias the sky level. Pass
``reject=sky_reject(bits)`` to :func:`reject_mask` or :func:`noise_arrays`.

Variance, standard deviation and weight are kept distinct:

* variance  ``V``              (image unit squared, e.g. (MJy/sr)^2)
* sigma     ``sqrt(V)``        (image unit)
* weight    ``1 / V``          (inverse variance)

An invalid pixel gets NaN variance and sigma and a weight of exactly 0, so it
can never be mistaken for a noiseless (zero-variance) measurement.

These functions take plain NumPy arrays and a FITS header, so they work with
any FITS reader (task 8 provides the project's).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from astropy.io import fits

#: Known legacy reject names. The default policy uses INFORMATIONAL instead.
DEFAULT_REJECT: frozenset[str] = frozenset(
    {
        "MP_TRANSIENT",
        "MP_OVERFLOW",
        "MP_SUR_ERROR",
        "MP_PHANTOM",
        "MP_REFERENCE",
        "MP_NONFUNC",
        "MP_MISSING_DATA",
        "MP_HOT",
        "MP_COLD",
        "MP_PHANMISS",
        "MP_NONLINEAR",
        "MP_PERSIST",
        "MP_OUTLIER",
    }
)


#: Flags that describe a pixel without making it unusable (source measurement).
INFORMATIONAL = frozenset({"MP_SOURCE", "MP_FULLSAMPLE", "MP_DICHROIC"})

#: Flags kept when estimating the sky background (task 10): MP_SOURCE is
#: excluded because a known star would bias the sky level. Agreed 1 Dec 2026.
SKY_INFORMATIONAL = INFORMATIONAL - {"MP_SOURCE"}


def sky_reject(bits: dict[str, int]) -> set[str]:
    """Documented flag names to reject when estimating the sky background.

    Use as ``noise_arrays(image, variance, flags, bits, reject=sky_reject(bits))``.
    Every documented flag except MP_FULLSAMPLE and MP_DICHROIC is rejected, and
    undocumented set bits are always rejected by :func:`reject_mask`.
    """
    return set(bits) - SKY_INFORMATIONAL


def flag_bits(header: fits.Header) -> dict[str, int]:
    """Map flag names to bit positions across legacy and DR1 FITS headers."""
    bits = {k: int(header[k]) for k in header if k.startswith("MP_")}
    for key in header:
        suffix = key.removeprefix("MSKN")
        if not key.startswith("MSKN") or len(suffix) != 4 or not suffix.isdecimal():
            continue
        bit = int(suffix)
        if not 0 <= bit < 32 or header.get(f"MSKM{suffix}") != 1 << bit:
            raise ValueError(f"Invalid bit mask for {key}")
        name = f"MP_{str(header[key]).strip()}"
        if name in bits and bits[name] != bit:
            raise ValueError(f"Conflicting bit positions for {name}")
        bits[name] = bit
    for name, bit in bits.items():
        if not 0 <= bit < 32:
            raise ValueError(f"{name} = {bit} is not a bit of a 32-bit flag word")
    return bits


def _as_uint32(flags) -> np.ndarray:
    # FITS stores the flag word as signed int32; bit 31 would read as negative.
    return np.asarray(flags).astype(np.int64) & 0xFFFFFFFF


def reject_mask(flags, bits: dict[str, int], reject=None) -> np.ndarray:
    """Boolean array, True where a pixel must be rejected because of its flags.

    By default, only flags in INFORMATIONAL are kept. An explicit ``reject``
    selects documented names to reject. Undocumented set bits always reject.
    """
    if reject is None:
        reject = bits.keys() - INFORMATIONAL
    unknown = sorted(set(reject) - set(bits))
    if unknown:
        raise KeyError(f"reject names not in the FLAGS header: {unknown}")
    word = _as_uint32(flags)
    reject_word = sum(1 << bit for bit in {bits[name] for name in reject})
    documented_word = sum(1 << bit for bit in set(bits.values()))
    return ((word & reject_word) != 0) | ((word & ~documented_word & 0xFFFFFFFF) != 0)


def bit_counts(flags, bits: dict[str, int]) -> dict[str, int]:
    """Number of pixels with each bit set; undocumented bits appear as ``bit<n>``."""
    word = _as_uint32(flags)
    names = {bit: name for name, bit in bits.items()}
    counts = {}
    for bit in range(32):
        n = int(np.count_nonzero(word & (1 << bit)))
        if n:
            counts[names.get(bit, f"bit{bit}")] = n
    return counts


@dataclass(frozen=True)
class NoiseArrays:
    """Per-pixel noise in three distinct forms, plus the mask that produced them."""

    valid: np.ndarray  #: True where the pixel is usable
    variance: np.ndarray  #: V; NaN where invalid
    sigma: np.ndarray  #: sqrt(V); NaN where invalid
    weight: np.ndarray  #: 1/V; exactly 0 where invalid


def noise_arrays(image, variance, flags, bits: dict[str, int], reject=None):
    """Validate a pixel set and return its variance, sigma and weight.

    A pixel is valid only if its image value is finite, its variance is finite
    and strictly positive, and its flags pass :func:`reject_mask`. The default
    keeps only informational flags. Pass ``reject`` to override the rejection
    policy for documented bits.
    Zero or negative variance is invalid, never "no noise".
    """
    image = np.asarray(image, dtype=float)
    var = np.asarray(variance, dtype=float)
    if not (image.shape == var.shape == np.shape(flags)):
        raise ValueError(
            f"shape mismatch: image {image.shape}, variance {var.shape}, flags {np.shape(flags)}"
        )
    with np.errstate(invalid="ignore"):
        valid = np.isfinite(image) & np.isfinite(var) & (var > 0)
    valid &= ~reject_mask(flags, bits, reject)

    v = np.where(valid, var, np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        sigma = np.sqrt(v)
        weight = np.where(valid, 1.0 / np.where(valid, var, 1.0), 0.0)
    return NoiseArrays(valid=valid, variance=v, sigma=sigma, weight=weight)
