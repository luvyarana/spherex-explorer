"""Deterministic Gaussian injections for moving-object test fixtures."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from astropy.coordinates import SkyCoord
from astropy.time import Time

from spherex_reduction.fits_reader import read_observation
from spherex_reduction.wcs import celestial_wcs, observation_midpoint, sky_to_pixel


@dataclass(frozen=True)
class InjectedEpoch:
    """Science copy and injection truth. Flux is the sum of added pixel values."""

    science: np.ndarray
    midpoint: Time
    sky: SkyCoord
    x: float
    y: float
    flux: float


def inject_epoch(
    path: str | Path, sky: SkyCoord, flux: float, *, sigma_pix: float = 1.2
) -> InjectedEpoch:
    """Add a positive, normalized Gaussian at a scalar ICRS position.

    Flux uses summed native science pixel values. The synthetic profile adds
    no noise. Require its full stamp to fit on finite science pixels.
    """
    if not sky.isscalar:
        raise ValueError("Injection requires one sky position.")
    if not np.isfinite(flux) or flux <= 0 or not np.isfinite(sigma_pix) or sigma_pix <= 0:
        raise ValueError("Flux and Gaussian width must be finite and positive.")

    observation = read_observation(path)
    sky = sky.icrs
    x, y = map(float, sky_to_pixel(celestial_wcs(observation.science_header), sky))
    if not np.isfinite([x, y]).all():
        raise ValueError("Injection position does not project onto the image.")
    center_x, center_y = round(x), round(y)
    height, width = observation.science.shape
    margin = min(center_x, width - 1 - center_x, center_y, height - 1 - center_y)
    if sigma_pix > margin / 5:
        raise ValueError("Injection stamp extends beyond the image.")
    radius = int(np.ceil(5 * sigma_pix))

    xs = np.arange(center_x - radius, center_x + radius + 1)
    ys = np.arange(center_y - radius, center_y + radius + 1)
    distance_squared = (xs[None, :] - x) ** 2 + (ys[:, None] - y) ** 2
    # Shift the exponent so even a narrow profile has a nonzero normalization.
    with np.errstate(over="ignore", under="ignore"):
        distance_from_peak = distance_squared - distance_squared.min()
        profile = np.exp(-0.5 * (distance_from_peak / sigma_pix) / sigma_pix)
    science = observation.science.astype(float, copy=True)
    stamp = science[np.ix_(ys, xs)]
    if not np.isfinite(stamp).all():
        raise ValueError("Injection stamp contains nonfinite science pixels.")
    science[np.ix_(ys, xs)] = stamp + flux * (profile / profile.sum())
    return InjectedEpoch(science, observation_midpoint(observation.science_header), sky, x, y, flux)
