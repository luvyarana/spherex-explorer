"""Shared seeded SPHEREx FITS fixtures."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest
from astropy import units as u
from astropy.io import fits
from astropy.wcs import WCS

from spherex_reduction.comparison import JobInput
from spherex_reduction.synthetic import inject_epoch
from spherex_reduction.wcs import celestial_wcs, pixel_to_sky

STARS = ((8, 8), (24, 9))
MOVER_START = (9, 20)
EAST_ARCSEC_PER_DAY = -36.0  # 1.5 arcsec per hour to the west, 6 pixels a day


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


@pytest.fixture
def low_signal_frame(science_frame):
    """Inject a source whose peak is below the per-pixel noise standard deviation."""
    frame = science_frame("low-signal")
    wcs = celestial_wcs(fits.getheader(frame.path, "IMAGE"))
    return frame, inject_epoch(frame.path, pixel_to_sky(wcs, 15.3, 16.7), 3)


@pytest.fixture
def blended_sources_frame(science_frame):
    """Combine two overlapping injections while retaining each source's truth."""
    frame = science_frame("blend")
    wcs = celestial_wcs(fits.getheader(frame.path, "IMAGE"))
    first = inject_epoch(frame.path, pixel_to_sky(wcs, 15, 16), 18)
    second = inject_epoch(frame.path, pixel_to_sky(wcs, 17, 16), 9)
    blended = first.science + (second.science - frame.science)
    return frame, blended, (first, second)


@pytest.fixture
def irregular_motion_frames(science_frame):
    """Inject a known sky trajectory into seeded frames at days 0, 1 and 4."""
    origin = None
    epochs = []
    for day in (0, 1, 4):
        frame = science_frame(
            f"motion-{day}", seed=42 + day, midpoint=f"2025-08-{day + 1:02d}T06:28:00"
        )
        wcs = celestial_wcs(fits.getheader(frame.path, "IMAGE"))
        if origin is None:
            origin = pixel_to_sky(wcs, 15.5, 15.5)
        sky = origin.spherical_offsets_by(day * u.arcsec, -2 * day * u.arcsec)
        epochs.append((frame, inject_epoch(frame.path, sky, 18)))
    return tuple(epochs)


def job_input(path, archive_id=None):
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return JobInput(archive_id or f"level2_{Path(path).stem}", Path(path), digest)


@pytest.fixture
def moving_field(science_frame):
    """Two fixed stars and one mover, on as many consecutive days as asked."""

    def build(days=(0, 1, 2), *, mover_missing=(), **frame):
        inputs = []
        for day in days:
            made = science_frame(
                f"field-{day}", seed=100 + day, midpoint=f"2025-08-{day + 1:02d}T06:28:00", **frame
            )
            wcs = celestial_wcs(fits.getheader(made.path, "IMAGE"))
            positions = [pixel_to_sky(wcs, *star) for star in STARS]
            if day not in mover_missing:
                start = pixel_to_sky(wcs, *MOVER_START)
                positions.append(
                    start.spherical_offsets_by(day * EAST_ARCSEC_PER_DAY * u.arcsec, 0 * u.arcsec)
                )
            with fits.open(made.path) as hdus:
                planes = fits.HDUList([hdu.copy() for hdu in hdus])
            for sky in positions:
                planes["IMAGE"].data = inject_epoch(made.path, sky, 120).science
                planes.writeto(made.path, overwrite=True)
            inputs.append(job_input(made.path))
        return inputs

    return build
