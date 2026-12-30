"""Group significant difference pixels into signed residuals (Task 18, residual mode).

The positive and negative masks of Task 17 are grouped separately, so a
residual has one sign. Every group is kept; anything that often marks an
artefact is flagged for review instead of dropped:

* ``EDGE``: the group touches the image boundary.
* ``MASKED_NEIGHBOUR``: it borders an unusable pixel. Saturated pixels are
  masked, so a residual beside one carries this flag.
* ``SPIKE``: a single pixel, as a cosmic ray or bad pixel leaves.
* ``DIPOLE``: a residual of the opposite sign lies within
  ``DIPOLE_REACH_PIX``, as a small misalignment leaves on a bright star. A
  source that moved by that little looks the same.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntFlag

import numpy as np
from scipy import ndimage

from .significance_mask import SignificanceMask

DIPOLE_REACH_PIX = 2
_EIGHT = np.ones((3, 3), dtype=bool)


class ResidualFlag(IntFlag):
    """Bits of ``difference_residual.quality_flags``."""

    EDGE = 1
    MASKED_NEIGHBOUR = 2
    SPIKE = 4
    DIPOLE = 8


@dataclass(frozen=True)
class Residual:
    x: int  # peak pixel on the difference image, zero-based
    y: int
    peak_z: float  # signed: positive brightened, negative faded
    npix: int
    flags: ResidualFlag


def group_residuals(
    z: np.ndarray, mask: SignificanceMask, valid: np.ndarray
) -> tuple[Residual, ...]:
    """The eight-connected groups of each sign, positive ones first."""
    near_masked = ndimage.binary_dilation(~valid, structure=_EIGHT)
    height, width = valid.shape
    residuals = []
    for own, other in ((mask.positive, mask.negative), (mask.negative, mask.positive)):
        near_other = ndimage.binary_dilation(other, structure=_EIGHT, iterations=DIPOLE_REACH_PIX)
        labels, _ = ndimage.label(own, structure=_EIGHT)
        for label, box in enumerate(ndimage.find_objects(labels), start=1):
            y, x = np.nonzero(labels[box] == label)
            y, x = y + box[0].start, x + box[1].start
            peak = int(np.argmax(np.abs(z[y, x])))
            flags = ResidualFlag(0)
            if x.min() == 0 or y.min() == 0 or x.max() == width - 1 or y.max() == height - 1:
                flags |= ResidualFlag.EDGE
            if near_masked[y, x].any():
                flags |= ResidualFlag.MASKED_NEIGHBOUR
            if x.size == 1:
                flags |= ResidualFlag.SPIKE
            if near_other[y, x].any():
                flags |= ResidualFlag.DIPOLE
            residuals.append(
                Residual(int(x[peak]), int(y[peak]), float(z[y[peak], x[peak]]), x.size, flags)
            )
    return tuple(residuals)
