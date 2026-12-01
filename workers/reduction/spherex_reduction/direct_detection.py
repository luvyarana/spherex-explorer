"""Group positive detections on one preprocessed science image."""

from dataclasses import dataclass

import numpy as np
from scipy import ndimage

from .preprocessing import PreprocessedImage


@dataclass(frozen=True)
class DirectDetection:
    peak_x: int
    peak_y: int
    peak_snr: float
    pixel_count: int
    touches_edge: bool = False
    touches_unusable_pixel: bool = False
    touches_overflow: bool = False

    @property
    def possible_spike(self) -> bool:
        """Flag a one-pixel group surrounded by usable pixels for review."""
        return self.pixel_count == 1 and not (self.touches_edge or self.touches_unusable_pixel)


def detect_sources(
    image: PreprocessedImage, *, threshold: float, min_pixels: int = 1
) -> tuple[DirectDetection, ...]:
    """Group eight-connected, usable pixels above a per-pixel SNR threshold.

    Return peak locations as zero-based pixel centers for downstream fitting.
    """
    if not np.isfinite(threshold) or threshold <= 0:
        raise ValueError("Detection threshold must be finite and positive.")
    if not isinstance(min_pixels, (int, np.integer)) or min_pixels < 1:
        raise ValueError("Minimum group size must be a positive integer.")
    valid = image.noise.valid
    snr = np.full(image.science.shape, -np.inf)
    np.divide(image.science, image.noise.sigma, out=snr, where=valid)

    neighborhood = np.ones((3, 3), dtype=bool)
    labels, _ = ndimage.label(valid & (snr >= threshold), structure=neighborhood)
    near_unusable = ndimage.binary_dilation(~valid, structure=neighborhood)
    near_overflow = None
    if image.overflow is not None:
        near_overflow = ndimage.binary_dilation(image.overflow, structure=neighborhood)
    height, width = valid.shape
    detections = []
    for label, region in enumerate(ndimage.find_objects(labels), start=1):
        yy, xx = np.nonzero(labels[region] == label)
        if yy.size < min_pixels:
            continue
        y = yy + region[0].start
        x = xx + region[1].start
        peak = int(np.argmax(snr[y, x]))
        detections.append(
            DirectDetection(
                int(x[peak]),
                int(y[peak]),
                float(snr[y[peak], x[peak]]),
                yy.size,
                touches_edge=bool(
                    np.any((x == 0) | (x == width - 1) | (y == 0) | (y == height - 1))
                ),
                touches_unusable_pixel=bool(np.any(near_unusable[y, x])),
                touches_overflow=near_overflow is not None and bool(np.any(near_overflow[y, x])),
            )
        )
    return tuple(detections)
