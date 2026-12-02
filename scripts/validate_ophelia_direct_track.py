"""Run a prediction-seeded Ophelia pair through direct detection and motion fit.

This is a targeted real-object feasibility check, not a blind track search.
It uses full-frame direct detections and the production Task 21/22 functions.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import astropy.units as u
import numpy as np
from astropy.coordinates import SkyCoord
from astropy.time import Time

from spherex_reduction.association import associate
from spherex_reduction.direct_detection import detect_sources
from spherex_reduction.epoch_detections import epoch_detection
from spherex_reduction.fits_reader import read_observation
from spherex_reduction.motion import estimate_motion
from spherex_reduction.preprocessing import preprocess_image
from spherex_reduction.wcs import celestial_wcs, observation_midpoint

PREDICTIONS = {
    "2025W31_1A_0538_4": {
        "ra_deg": 37.702383,
        "dec_deg": 12.115169,
        "time_utc": "2025-07-30T21:07:24.386",
    },
    "2025W31_2A_0552_1": {
        "ra_deg": 38.222978,
        "dec_deg": 12.247950,
        "time_utc": "2025-08-03T06:27:03.236",
    },
}
MAX_PREDICTION_OFFSET_ARCSEC = 5.0
PIXEL_POSITION_VARIANCE = 0.25


def _seed_detection(path: Path, threshold: float):
    observation = read_observation(path)
    archive_id = observation.science_header["OBSID"]
    if archive_id not in PREDICTIONS or observation.science_header.get("DETECTOR") != 2:
        raise ValueError(f"Expected one of the two Ophelia D2 images, got {path.name}.")

    image = preprocess_image(observation)
    wcs = celestial_wcs(observation.science_header)
    prediction = PREDICTIONS[archive_id]
    predicted_sky = SkyCoord(prediction["ra_deg"], prediction["dec_deg"], unit="deg")
    peaks = detect_sources(image, threshold=threshold)
    if not peaks:
        raise ValueError(f"No direct detections in {path.name}.")

    pixel_xy = np.array([(peak.peak_x, peak.peak_y) for peak in peaks], dtype=float)
    ra_deg, dec_deg = wcs.all_pix2world(pixel_xy, 0).T
    sky_positions = SkyCoord(ra_deg, dec_deg, unit="deg")
    offsets_arcsec = predicted_sky.separation(sky_positions).to_value(u.arcsec)
    index = int(np.argmin(offsets_arcsec))
    peak = peaks[index]
    offset = float(offsets_arcsec[index])
    if offset > MAX_PREDICTION_OFFSET_ARCSEC:
        raise ValueError(
            f"Nearest peak in {path.name} is {offset:.3f} arcsec from the MOST prediction; "
            f"limit is {MAX_PREDICTION_OFFSET_ARCSEC:.1f} arcsec."
        )

    detection = epoch_detection(
        wcs,
        archive_id=path.stem,
        plane_selector="primary",
        x_pixel=peak.peak_x,
        y_pixel=peak.peak_y,
        # These are integer peak locations, not fitted centroids.
        pixel_covariance=(PIXEL_POSITION_VARIANCE, 0.0, PIXEL_POSITION_VARIANCE),
        observation_time=observation_midpoint(observation.science_header),
        flux_ujy=1.0,
        flux_uncertainty_ujy=1.0,
    )
    return detection, {
        "archive_id": archive_id,
        "fits_file": path.name,
        "midpoint_utc": detection.observation_time.isot,
        "most_prediction_utc": prediction["time_utc"],
        "most_ra_deg": prediction["ra_deg"],
        "most_dec_deg": prediction["dec_deg"],
        "detected_ra_deg": detection.ra_deg,
        "detected_dec_deg": detection.dec_deg,
        "offset_from_most_arcsec": offset,
        "peak_snr": peak.peak_snr,
        "peak_pixels": peak.pixel_count,
        "touches_unusable_pixel": peak.touches_unusable_pixel,
        "touches_overflow": peak.touches_overflow,
        "touches_edge": peak.touches_edge,
        "full_frame_detection_count": len(peaks),
    }


def run(first: Path, second: Path, *, threshold: float = 5.0) -> dict:
    if not np.isfinite(threshold) or threshold <= 0:
        raise ValueError("Detection threshold must be finite and positive.")
    detections_and_rows = sorted(
        (_seed_detection(path, threshold) for path in (first, second)),
        key=lambda item: item[0].observation_time.mjd,
    )
    detections = [item[0] for item in detections_and_rows]
    rows = [item[1] for item in detections_and_rows]
    if {row["archive_id"] for row in rows} != set(PREDICTIONS):
        raise ValueError("Supply one July 30 and one August 3 Ophelia D2 product.")

    [track] = associate(detections).tracks
    estimate = estimate_motion(track, max_span_hours=84)
    reference_times = [Time(row["most_prediction_utc"], scale="utc") for row in rows]
    reference_positions = [
        SkyCoord(row["most_ra_deg"], row["most_dec_deg"], unit="deg") for row in rows
    ]
    reference_span_hours = float((reference_times[1] - reference_times[0]).to_value(u.hour))
    reference_rate = float(
        reference_positions[0].separation(reference_positions[1]).to_value(u.arcsec)
        / reference_span_hours
    )
    fitted_rate = float(np.hypot(estimate.east_arcsec_per_hour, estimate.north_arcsec_per_hour))
    return {
        "status": "prediction_seeded_real_object_track",
        "blind_search": False,
        "detection_threshold_snr": threshold,
        "reference_rate_arcsec_per_hour": reference_rate,
        "reference_span_hours": reference_span_hours,
        "fitted_east_arcsec_per_hour": estimate.east_arcsec_per_hour,
        "fitted_north_arcsec_per_hour": estimate.north_arcsec_per_hour,
        "fitted_speed_arcsec_per_hour": fitted_rate,
        "speed_difference_arcsec_per_hour": fitted_rate - reference_rate,
        "track_provisional": estimate.provisional,
        "degrees_of_freedom": estimate.dof,
        "chi2": estimate.chi2,
        "members": rows,
        "caveat": (
            "Target detections were selected as the nearest full-frame direct-detection peaks "
            "to known MOST positions. Peak locations are integer pixels, not fitted centroids; "
            "the first peak group touches an unusable pixel. This does not validate blind "
            "recovery or calibrated positional uncertainty."
        ),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    parser.add_argument("--threshold", type=float, default=5.0)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = json.dumps(run(args.first, args.second, threshold=args.threshold), indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output)
    else:
        print(output, end="")
