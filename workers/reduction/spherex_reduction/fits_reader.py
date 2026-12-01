"""Read the single science plane of an audited SPHEREx Level 2 FITS product."""

import warnings
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.io.fits.verify import VerifyError
from astropy.utils.exceptions import AstropyUserWarning


class FitsReadReason(StrEnum):
    MALFORMED_FITS = "malformed_fits"
    MISSING_SCIENCE = "missing_science"
    UNSUPPORTED_AXES = "unsupported_axes"
    SHAPE_MISMATCH = "shape_mismatch"


class FitsReadError(ValueError):
    """A FITS input failed the reader contract."""

    def __init__(self, reason: FitsReadReason, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class FitsObservation:
    """Arrays in native FITS orientation, indexed as [y, x]."""

    science: np.ndarray
    variance: np.ndarray | None
    flags: np.ndarray | None
    primary_header: fits.Header
    science_header: fits.Header
    variance_header: fits.Header | None
    flags_header: fits.Header | None


def read_observation(path: str | Path) -> FitsObservation:
    """Read IMAGE plus optional VARIANCE and FLAGS from a local FITS product."""
    try:
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "error", message=r"File may have been truncated:.*", category=AstropyUserWarning
            )
            return _read(path)
    except FitsReadError:
        raise
    except (OSError, ValueError, VerifyError, AstropyUserWarning) as error:
        raise FitsReadError(FitsReadReason.MALFORMED_FITS, f"Cannot read FITS: {path}") from error


def _read(path: str | Path) -> FitsObservation:
    with fits.open(path, memmap=False) as hdus:
        hdus.verify("exception")
        if "IMAGE" not in hdus:
            raise FitsReadError(FitsReadReason.MISSING_SCIENCE, "Missing IMAGE extension.")
        image = hdus["IMAGE"]
        if not image.is_image or image.header.get("NAXIS") != 2:
            raise FitsReadError(
                FitsReadReason.UNSUPPORTED_AXES, "IMAGE must be a two-dimensional image."
            )
        science = image.data
        if science is None or science.size == 0:
            raise FitsReadError(FitsReadReason.MISSING_SCIENCE, "IMAGE contains no data.")
        variance = _aligned_array(hdus, "VARIANCE", science.shape)
        flags = _aligned_array(hdus, "FLAGS", science.shape)
        return FitsObservation(
            science=science,
            variance=variance,
            flags=flags,
            primary_header=hdus[0].header.copy(),
            science_header=image.header.copy(),
            variance_header=hdus["VARIANCE"].header.copy() if variance is not None else None,
            flags_header=hdus["FLAGS"].header.copy() if flags is not None else None,
        )


def _aligned_array(hdus: fits.HDUList, name: str, shape: tuple[int, ...]) -> np.ndarray | None:
    if name not in hdus:
        return None
    hdu = hdus[name]
    data = hdu.data if hdu.is_image else None
    if data is None or data.shape != shape:
        raise FitsReadError(FitsReadReason.SHAPE_MISMATCH, f"{name} must match the IMAGE shape.")
    return data
