"""Observation metadata records for the footprint index (tracker task A10).

One record per SPHEREx Level 2 product, built from the IMAGE header alone (the
pixel data are not read). It carries what the ``observation`` table needs and
what pair search needs:

* ``archive_id``: the product file name without ``.fits`` (schema decision 1);
* ``observation_time``: the exposure midpoint ``DATE-AVG``, converted to UTC;
* ``native_time`` and ``native_time_scale``: ``DATE-AVG`` exactly as written in
  the header and the scale named by ``TIMESYS``, so the original value can be
  recovered whatever the normalization did;
* the sky footprint (see ``footprint.py``) and its centre.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from pathlib import Path

from astropy.io import fits
from astropy.time import Time

from .footprint import SAMPLES_PER_EDGE, Footprint, footprint_from_wcs
from .wcs import celestial_wcs, observation_midpoint

_ARCHIVE_ID = re.compile(r"level2_[A-Za-z0-9_-]+")


@dataclass(frozen=True, eq=False)
class ObservationRecord:
    archive_id: str
    observation_time: Time  # exposure midpoint, UTC
    native_time: str  # DATE-AVG exactly as in the header
    native_time_scale: str  # TIMESYS, lower case (an Astropy time scale)
    obsid: str | None
    detector: int | None
    exposure_s: float | None
    footprint: Footprint

    @property
    def ra_center_deg(self) -> float:
        return self.footprint.centre_ra_dec[0]

    @property
    def dec_center_deg(self) -> float:
        return self.footprint.centre_ra_dec[1]

    def native_time_as_time(self) -> Time:
        """The header time, rebuilt from the stored text and scale alone."""
        return Time(self.native_time, format="isot", scale=self.native_time_scale)

    def observation_row(self) -> dict:
        """Values for the ``observation`` columns this record fills."""
        return {
            "archive_id": self.archive_id,
            "observation_time": self.observation_time.to_datetime(timezone=dt.UTC),
            "native_time": self.native_time,
            "native_time_scale": self.native_time_scale,
            "ra_center_deg": self.ra_center_deg,
            "dec_center_deg": self.dec_center_deg,
        }


def record_from_header(
    archive_id: str, header: fits.Header, samples_per_edge: int = SAMPLES_PER_EDGE
) -> ObservationRecord:
    """Build a record from a product's IMAGE header."""
    if not _ARCHIVE_ID.fullmatch(archive_id):
        raise ValueError(f"not a SPHEREx Level 2 product name: {archive_id!r}")
    midpoint = observation_midpoint(header)  # KeyError if DATE-AVG is missing
    shape = (int(header["NAXIS2"]), int(header["NAXIS1"]))
    detector = header.get("DETECTOR")
    exposure = header.get("XPOSURE")
    obsid = header.get("OBSID")
    return ObservationRecord(
        archive_id=archive_id,
        observation_time=midpoint.utc,
        native_time=str(header["DATE-AVG"]),
        native_time_scale=midpoint.scale,
        obsid=None if obsid is None else str(obsid),
        detector=None if detector is None else int(detector),
        exposure_s=None if exposure is None else float(exposure),
        footprint=footprint_from_wcs(celestial_wcs(header), shape, samples_per_edge),
    )


def index_fits(
    path: str | Path, samples_per_edge: int = SAMPLES_PER_EDGE, *, archive_id: str | None = None
) -> ObservationRecord:
    """Read only the IMAGE header of a local product and build its record.

    Pass the stored ``archive_id`` when the local file was renamed; it
    defaults to the file name.
    """
    path = Path(path)
    name = archive_id or path.name.removesuffix(".fits")
    with fits.open(path, memmap=True, lazy_load_hdus=True) as hdus:
        header = hdus["IMAGE"].header.copy()
    return record_from_header(name, header, samples_per_edge)
