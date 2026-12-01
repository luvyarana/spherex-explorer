"""Deterministic Gaussian injections for moving-object test fixtures."""

from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.time import Time

from spherex_reduction.fits_reader import FitsObservation, read_observation
from spherex_reduction.quality import flag_bits, noise_arrays
from spherex_reduction.wcs import celestial_wcs, observation_midpoint, pixel_to_sky, sky_to_pixel


@dataclass(frozen=True)
class InjectedEpoch:
    """Science copy and injection truth in native image units and microjanskys."""

    observation: FitsObservation
    midpoint: Time
    sky: SkyCoord
    x: float
    y: float
    signal_sum: float
    signal_unit: u.UnitBase
    flux_ujy: float
    usable_fraction: float | None

    @property
    def science(self) -> np.ndarray:
        return self.observation.science


def inject_epoch(
    path: str | Path, sky: SkyCoord, signal_sum: float, *, sigma_pix: float = 1.2
) -> InjectedEpoch:
    """Add a positive, normalized Gaussian at a scalar ICRS position.

    Signal uses summed native science pixel values. The synthetic profile adds
    no noise. Require its full stamp to fit on finite science pixels.
    Usable fraction is unavailable when variance or flag data is missing.
    """
    if not sky.isscalar:
        raise ValueError("Injection requires one sky position.")
    if not all(np.isfinite(value) and value > 0 for value in (signal_sum, sigma_pix)):
        raise ValueError("Signal and Gaussian width must be finite and positive.")

    observation = read_observation(path)
    sky = sky.icrs
    wcs = celestial_wcs(observation.science_header)
    x, y = map(float, sky_to_pixel(wcs, sky))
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
    profile /= profile.sum()
    science[np.ix_(ys, xs)] = stamp + signal_sum * profile
    usable_fraction = None
    if (
        observation.variance is not None
        and observation.flags is not None
        and observation.flags_header is not None
    ):
        noise = noise_arrays(
            stamp,
            observation.variance[np.ix_(ys, xs)],
            observation.flags[np.ix_(ys, xs)],
            flag_bits(observation.flags_header),
        )
        usable_fraction = float(profile[noise.valid].sum())
    unit = u.Unit(observation.science_header["BUNIT"])
    center = pixel_to_sky(wcs, x, y)
    neighbors = pixel_to_sky(wcs, [x + 0.5, x - 0.5, x, x], [y, y, y + 0.5, y - 0.5])
    east, north = center.spherical_offsets_to(neighbors)
    offsets = np.vstack([east.rad, north.rad])
    jacobian = np.column_stack([offsets[:, 0] - offsets[:, 1], offsets[:, 2] - offsets[:, 3]])
    solid_angle = abs(np.linalg.det(jacobian)) * u.sr
    flux_ujy = (signal_sum * unit * solid_angle).to_value(u.uJy)
    midpoint = observation_midpoint(observation.science_header)
    injected = replace(observation, science=science)
    return InjectedEpoch(injected, midpoint, sky, x, y, signal_sum, unit, flux_ujy, usable_fraction)
