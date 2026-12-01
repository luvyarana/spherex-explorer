"""Shared seeded SPHEREx FITS fixtures."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS


@dataclass(frozen=True)
class ScienceFrame:
    path: Path
    science: np.ndarray


@pytest.fixture
def science_frame(tmp_path):
    """Build a small Level 2 FITS frame with reproducible background noise."""

    def build(name="frame", *, seed=42, midpoint="2025-08-03T06:28:00", omit=(), bad_pixels=()):
        shape = (32, 32)
        science = np.random.default_rng(seed).normal(5, 0.5, size=shape)
        wcs = WCS(naxis=2)
        wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
        wcs.wcs.crval = [120, 30]
        wcs.wcs.crpix = [16.5, 16.5]
        wcs.wcs.cdelt = [-6 / 3600, 6 / 3600]
        wcs.wcs.radesys = "ICRS"
        header = wcs.to_header()
        header["DATE-AVG"] = midpoint
        header["TIMESYS"] = "UTC"
        header["BUNIT"] = "MJy/sr"
        path = tmp_path / f"{name}.fits"
        flags = np.zeros(shape, dtype=np.int32)
        for y, x in bad_pixels:
            flags[y, x] = 1 << 6
        flags_header = fits.Header(
            {"MSKN0006": "NONFUNC", "MSKM0006": 1 << 6, "MSKN0021": "SOURCE", "MSKM0021": 1 << 21}
        )
        planes = (
            fits.ImageHDU(science, header=header, name="IMAGE"),
            fits.ImageHDU(
                np.full(shape, 0.25), header=fits.Header({"BUNIT": "MJy2 / sr2"}), name="VARIANCE"
            ),
            fits.ImageHDU(flags, header=flags_header, name="FLAGS"),
        )
        fits.HDUList([fits.PrimaryHDU(), *(hdu for hdu in planes if hdu.name not in omit)]).writeto(
            path
        )
        return ScienceFrame(path, science)

    return build
