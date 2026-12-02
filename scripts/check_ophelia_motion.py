"""Check a prediction-seeded two-epoch Ophelia motion fit on full DR1 images."""

import argparse
import json
from pathlib import Path

import numpy as np
from astropy.coordinates import SkyCoord
from astropy.io import fits

from spherex_reduction.association import associate
from spherex_reduction.epoch_detections import epoch_detection
from spherex_reduction.fits_reader import read_observation
from spherex_reduction.motion import estimate_motion
from spherex_reduction.source_photometry import measure_sources
from spherex_reduction.wcs import (
    celestial_wcs,
    observation_midpoint,
    observer_position_km,
    sky_to_pixel,
)

PREDICTIONS = {
    "2025W31_1A_0538_4": (37.702383, 12.115169),
    "2025W31_2A_0552_1": (38.222978, 12.247950),
}


def measure_epoch(path: Path):
    observation = read_observation(path)
    header = observation.science_header
    obsid = header["OBSID"]
    if obsid not in PREDICTIONS or header.get("DETECTOR") != 2:
        raise ValueError(f"Unexpected Ophelia D2 exposure: {path.name}.")
    wcs = celestial_wcs(header)
    prediction = SkyCoord(*PREDICTIONS[obsid], unit="deg")
    xy = tuple(map(float, sky_to_pixel(wcs, prediction)))
    with fits.open(path, lazy_load_hdus=True) as hdus:
        [source] = measure_sources(observation, [xy], epsf=hdus["EPSF"])
    if source.fit_flags or source.pixel_covariance is None or source.flux_uncertainty_ujy is None:
        return obsid, source.fit_flags, None
    detection = epoch_detection(
        wcs,
        archive_id=path.stem,
        plane_selector="primary",
        x_pixel=source.x_pixel,
        y_pixel=source.y_pixel,
        pixel_covariance=source.pixel_covariance,
        observation_time=observation_midpoint(header),
        flux_ujy=source.flux_ujy,
        flux_uncertainty_ujy=source.flux_uncertainty_ujy,
        observer_km=observer_position_km(header),
    )
    return obsid, source.fit_flags, detection


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fits", nargs=2, type=Path)
    args = parser.parse_args()
    measured = {obsid: (flags, det) for obsid, flags, det in map(measure_epoch, args.fits)}
    if measured.keys() != PREDICTIONS.keys():
        parser.error("Supply one full FITS file for each of the two Ophelia observations.")
    flagged = {obsid: flags for obsid, (flags, det) in measured.items() if det is None}
    if flagged:
        print(json.dumps({"status": "fit_rejected", "fit_flags": flagged}, indent=2))
        raise SystemExit(1)
    [track] = associate([det for _, det in measured.values() if det is not None]).tracks
    estimate = estimate_motion(track, max_span_hours=84)
    first, second = [member.detection for member in track.members]
    midpoint_span = float((second.observation_time - first.observation_time).to_value("hour"))
    print(
        json.dumps(
            {
                "midpoint_span_hours": midpoint_span,
                "east_arcsec_per_hour": estimate.east_arcsec_per_hour,
                "north_arcsec_per_hour": estimate.north_arcsec_per_hour,
                "speed_arcsec_per_hour": float(
                    np.hypot(estimate.east_arcsec_per_hour, estimate.north_arcsec_per_hour)
                ),
                "rate_covariance_arcsec2_per_hour2": estimate.rate_covariance.tolist(),
                "provisional": estimate.provisional,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
