"""Create a masked science plane and estimate a constant sky background."""

from dataclasses import dataclass

import numpy as np
from astropy import units as u

from spherex_reduction.fits_reader import FitsObservation
from spherex_reduction.quality import NoiseArrays, flag_bits, noise_arrays, sky_reject


@dataclass(frozen=True)
class PreprocessedImage:
    """Background-subtracted surface brightness and per-pixel noise."""

    science: np.ndarray
    noise: NoiseArrays
    unit: u.UnitBase
    background: float
    background_pixel_count: int
    overflow: np.ndarray | None = None


def preprocess_image(observation: FitsObservation) -> PreprocessedImage:
    """Subtract a median sky level from usable pixels without changing the input."""
    if (
        observation.variance is None
        or observation.variance_header is None
        or observation.flags is None
        or observation.flags_header is None
    ):
        raise ValueError("Preprocessing requires VARIANCE and FLAGS with their headers.")
    unit = u.Unit(observation.science_header["BUNIT"])
    variance_unit = u.Unit(observation.variance_header["BUNIT"])
    if not unit.is_equivalent(u.MJy / u.sr) or not variance_unit.is_equivalent(unit**2):
        raise ValueError("Expected surface brightness and compatible variance units.")

    bits = flag_bits(observation.flags_header)
    if "MP_SOURCE" not in bits:
        raise ValueError("The FLAGS header must identify the known-source bit.")
    variance = observation.variance * variance_unit.to(unit**2)
    noise = noise_arrays(observation.science, variance, observation.flags, bits)
    sky = noise_arrays(
        observation.science, variance, observation.flags, bits, reject=sky_reject(bits)
    ).valid
    count = int(np.count_nonzero(sky))
    if count == 0:
        raise ValueError("No usable source-free pixels for background estimation.")

    background = float(np.median(observation.science[sky]))
    science = np.where(noise.valid, observation.science.astype(float) - background, np.nan)
    overflow = None
    if "MP_OVERFLOW" in bits:
        overflow = (observation.flags & (1 << bits["MP_OVERFLOW"])) != 0
    return PreprocessedImage(science, noise, unit, background, count, overflow)
