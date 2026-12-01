"""Display previews of calibrated images (tracker task 11).

A preview is for looking at, never for measuring. It is computed from a COPY
of the science array; the calibrated array is never modified.

The stretch is documented and repeatable. ``DisplayStretch`` holds every
parameter, so the same stretch can be stored and applied again, for example
to show a reference and a target on the same scale:

1. ``vmin`` and ``vmax`` are percentiles of the valid, finite pixels
   (default 0.5 and 99.5), unless given explicitly.
2. ``t = clip((value - vmin) / (vmax - vmin), 0, 1)``.
3. ``asinh`` stretch: ``s = asinh(t / a) / asinh(1 / a)`` with softening
   ``a`` (default 0.1); ``linear`` uses ``s = t``.
4. Grey level ``round(255 * s)`` as uint8.

Invalid pixels (masked, NaN or infinite) get grey level 0 and are transparent
in the alpha channel (0), so they are never shown as dark sky. The image is
flipped vertically for display, since FITS row 0 is the bottom row.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import asdict, dataclass

import numpy as np

STRETCHES = ("asinh", "linear")


@dataclass(frozen=True)
class DisplayStretch:
    vmin: float
    vmax: float
    stretch: str = "asinh"
    softening: float = 0.1
    percentiles: tuple[float, float] | None = (0.5, 99.5)

    def __post_init__(self) -> None:
        if self.stretch not in STRETCHES:
            raise ValueError(f"stretch must be one of {STRETCHES}")
        if not (np.isfinite(self.vmin) and np.isfinite(self.vmax) and self.vmax > self.vmin):
            raise ValueError("vmin and vmax must be finite with vmax > vmin")
        if not self.softening > 0:
            raise ValueError("softening must be positive")

    def to_dict(self) -> dict:
        """Parameters to store with a preview, e.g. in a run manifest."""
        return asdict(self)

    @classmethod
    def from_dict(cls, values: dict) -> DisplayStretch:
        values = dict(values)
        if values.get("percentiles") is not None:
            values["percentiles"] = tuple(values["percentiles"])
        return cls(**values)


@dataclass(frozen=True)
class Preview:
    grey: np.ndarray  # uint8, display orientation (top row first)
    alpha: np.ndarray  # uint8, 255 valid / 0 invalid
    stretch: DisplayStretch

    def png(self) -> bytes:
        """Grey + alpha PNG bytes (deterministic for the same pixels)."""
        return _png_grey_alpha(self.grey, self.alpha)


def _valid(science: np.ndarray, valid: np.ndarray | None) -> np.ndarray:
    good = np.isfinite(science)
    if valid is not None:
        if valid.shape != science.shape:
            raise ValueError("valid mask must match the science shape")
        good &= valid
    return good


def choose_stretch(
    science: np.ndarray,
    valid: np.ndarray | None = None,
    *,
    percentiles: tuple[float, float] = (0.5, 99.5),
    stretch: str = "asinh",
    softening: float = 0.1,
) -> DisplayStretch:
    """Pick vmin and vmax from percentiles of the valid pixels."""
    low, high = percentiles
    if not 0 <= low < high <= 100:
        raise ValueError("percentiles must satisfy 0 <= low < high <= 100")
    values = np.asarray(science, dtype=float)[_valid(science, valid)]
    if values.size == 0:
        raise ValueError("no valid pixels to set the display range")
    vmin, vmax = (float(v) for v in np.percentile(values, [low, high]))
    if vmax <= vmin:  # a flat image: centre a unit range on its level
        vmin, vmax = vmin - 0.5, vmin + 0.5
    return DisplayStretch(vmin, vmax, stretch, softening, (low, high))


def render(
    science: np.ndarray, stretch: DisplayStretch, valid: np.ndarray | None = None
) -> Preview:
    """Apply a stretch to a copy of ``science``."""
    good = _valid(science, valid)
    values = np.array(science, dtype=float, copy=True)
    t = np.clip((values - stretch.vmin) / (stretch.vmax - stretch.vmin), 0.0, 1.0)
    t[~good] = 0.0
    if stretch.stretch == "asinh":
        a = stretch.softening
        s = np.arcsinh(t / a) / np.arcsinh(1.0 / a)
    else:
        s = t
    grey = np.rint(255.0 * s).astype(np.uint8)
    grey[~good] = 0
    alpha = np.where(good, 255, 0).astype(np.uint8)
    return Preview(np.flipud(grey).copy(), np.flipud(alpha).copy(), stretch)


def preview(science: np.ndarray, valid: np.ndarray | None = None, **options) -> Preview:
    """Choose a stretch from the image itself and render it."""
    return render(science, choose_stretch(science, valid, **options), valid)


def _png_grey_alpha(grey: np.ndarray, alpha: np.ndarray) -> bytes:
    if grey.shape != alpha.shape or grey.ndim != 2:
        raise ValueError("grey and alpha must be 2-D and the same shape")
    height, width = grey.shape
    pixels = np.dstack([grey, alpha]).astype(np.uint8)
    raw = b"".join(b"\x00" + pixels[row].tobytes() for row in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return (
            struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 4, 0, 0, 0)  # 8-bit grey + alpha
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
