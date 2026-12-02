"""Build the A14 review packet for 171 Ophelia from five full DR1 D2 exposures.

Usage: ``python scripts/build_ophelia_packet.py DIRECTORY OUTPUT.json``, where
DIRECTORY holds the five ``level2_2025W31_*D2*`` products (July 30 0538_1,
0538_2, 0538_4; August 3 0552_1, 0552_3).

Each exposure is fitted with its embedded ePSF (Task 19) at a seed position
interpolated between the two IRSA MOST predictions; fits with photutils flags
are reported and left out. The clean detections, with the spacecraft position
from each header, go through Task 21 association, Task 22 motion and the A14
packet. This is prediction-seeded, not a blind search.
"""

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.time import Time

from spherex_reduction.association import TangentPlane, associate, fit_track
from spherex_reduction.epoch_detections import epoch_detection
from spherex_reduction.epsf import local_epsf
from spherex_reduction.fits_reader import read_observation
from spherex_reduction.motion import estimate_motion
from spherex_reduction.review_evidence import build_review_packet, input_plane
from spherex_reduction.source_photometry import measure_sources
from spherex_reduction.wcs import (
    celestial_wcs,
    observation_midpoint,
    observer_position_km,
    sky_to_pixel,
)

# IRSA MOST predictions at exposure start (Task 6 findings); seeds are interpolated
T0, P0 = Time("2025-07-30T21:07:24.386", scale="utc"), SkyCoord(37.702383, 12.115169, unit="deg")
T1, P1 = Time("2025-08-03T06:27:03.236", scale="utc"), SkyCoord(38.222978, 12.247950, unit="deg")


def seed(t: Time) -> SkyCoord:
    f = float((t - T0) / (T1 - T0))
    return SkyCoord(P0.ra + f * (P1.ra - P0.ra), P0.dec + f * (P1.dec - P0.dec))


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main(directory: str, output: str) -> None:
    paths = sorted(Path(directory).glob("level2_2025W31_*D2_spx_*.fits"))
    if len(paths) != 5:
        raise SystemExit(f"expected the five Ophelia D2 products, found {len(paths)}")
    with fits.open(paths[0], lazy_load_hdus=True) as hdus:  # fluxes need a normalized ePSF
        model = local_epsf(hdus["EPSF"], 1020.0, 1020.0).model
        unit_sum = float(model(*np.mgrid[1000:1041, 1000:1041][::-1]).sum())
    if not 0.95 < unit_sum < 1.05:
        raise SystemExit(f"a unit-flux ePSF sums to {unit_sum:.3f}, not 1: fluxes would be wrong "
                         "(needs the ePSF normalization fix, PR #25)")  # fmt: skip
    detections, times, planes, fits_report = [], {}, {}, []
    for path in paths:
        observation = read_observation(path)
        header = observation.science_header
        wcs = celestial_wcs(header)
        start = Time(header["DATE-BEG"], scale="utc")
        x, y = (float(v) for v in sky_to_pixel(wcs, seed(start)))
        with fits.open(path, lazy_load_hdus=True) as hdus:
            [s] = measure_sources(observation, [(x, y)], epsf=hdus["EPSF"])
        archive_id = path.stem
        times[archive_id] = observation_midpoint(header)
        planes[archive_id] = input_plane(path, sha256=sha256(path))
        fits_report.append(
            {"archive_id": archive_id, "fit_flags": s.fit_flags, "flux_ujy": s.flux_ujy,
             "x_pixel": s.x_pixel, "y_pixel": s.y_pixel}
        )  # fmt: skip
        if s.fit_flags or s.pixel_covariance is None or not s.flux_uncertainty_ujy:
            continue
        detections.append(
            epoch_detection(
                wcs, archive_id=archive_id, plane_selector="primary", x_pixel=s.x_pixel,
                y_pixel=s.y_pixel, pixel_covariance=s.pixel_covariance,
                observation_time=times[archive_id], flux_ujy=s.flux_ujy,
                flux_uncertainty_ujy=s.flux_uncertainty_ujy,
                observer_km=observer_position_km(header),
            )
        )  # fmt: skip
    tracks = associate(detections).tracks
    if not tracks:
        raise SystemExit(f"no track formed from {len(detections)} clean detections")
    track = tracks[0]
    members = [m.detection for m in track.members]
    fit = fit_track(TangentPlane(members[0].ra_deg, members[0].dec_deg), members, members[0])
    motion = estimate_motion(track, max_span_hours=120)
    packet = build_review_packet(track, detections={d.key: d for d in detections},
                                 epoch_times=times, planes=planes, motion=motion)  # fmt: skip
    w = fit.inverse_distance_au
    result = {
        "fits": fits_report,
        "distance_au": None if w is None else 1 / w,
        "distance_uncertainty_au": None if w is None else float(np.sqrt(fit.cov[4, 4])) / w**2,
        "packet": packet.to_dict(),
    }
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    Path(output).write_text(json.dumps(result, indent=1, default=str) + "\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: build_ophelia_packet.py DIRECTORY OUTPUT.json")
    main(*sys.argv[1:])
