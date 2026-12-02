"""Validate two-epoch motion recovery using independent Ophelia DR1 images.

The experiment injects the same synthetic source into two independent image
backgrounds, runs direct detection, associates the two detections and fits the
resulting provisional short arc. It does not calibrate centroid uncertainty.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import astropy.units as u
import numpy as np

if __package__:
    from .validate_motion_image_injections import (
        DETECTION_MARGIN,
        DISPLACEMENTS_ARCSEC,
        SNR_LEVELS,
        _clean_path,
        _cutout,
    )
else:  # Also support ``python scripts/validate_motion_independent_images.py``.
    from validate_motion_image_injections import (
        DETECTION_MARGIN,
        DISPLACEMENTS_ARCSEC,
        SNR_LEVELS,
        _clean_path,
        _cutout,
    )
from spherex_reduction.association import RateWindow, associate
from spherex_reduction.epoch_detections import epoch_detection
from spherex_reduction.fits_reader import read_observation
from spherex_reduction.motion import estimate_motion
from spherex_reduction.preprocessing import preprocess_image
from spherex_reduction.wcs import celestial_wcs, observation_midpoint, pixel_to_sky, sky_to_pixel

RATE_WINDOW = RateWindow(0.5, 300.0)
PIXEL_POSITION_VARIANCE = 0.25
RATE_ERROR_CHI2_68 = 2.30
RATE_ERROR_CHI2_95 = 5.99


def run(first_path: Path, second_path: Path, output: Path, *, trials: int = 50, seed: int = 15017):
    if trials < 1:
        raise ValueError("Trial count must be positive.")

    observations = [read_observation(path) for path in (first_path, second_path)]
    images = [preprocess_image(observation) for observation in observations]
    wcs_list = [celestial_wcs(observation.science_header) for observation in observations]
    midpoints = [observation_midpoint(observation.science_header) for observation in observations]
    baseline = float((midpoints[1] - midpoints[0]).to_value(u.hour))
    if baseline <= 0 or baseline > 84:
        raise ValueError(f"The two image midpoints must be 0–84 hours apart; got {baseline:.3f} h.")

    rng = np.random.default_rng(seed)
    height, width = images[0].science.shape
    rows = []
    for displacement in DISPLACEMENTS_ARCSEC:
        rate = displacement / baseline
        for snr in SNR_LEVELS:
            clean_trials = detected_both = associated = rate_recovered = 0
            absolute_rate_errors = []
            peak_position_errors_pix = []
            rate_error_chi2 = []
            for _ in range(trials):
                positions = None
                for _ in range(20_000):
                    x0 = float(rng.integers(DETECTION_MARGIN, width - DETECTION_MARGIN))
                    y0 = float(rng.integers(DETECTION_MARGIN, height - DETECTION_MARGIN))
                    sky0 = pixel_to_sky(wcs_list[0], x0, y0)
                    sky1 = sky0.directional_offset_by(90 * u.deg, displacement * u.arcsec)
                    x1, y1 = map(float, sky_to_pixel(wcs_list[1], sky1))
                    candidate = [(x0, y0), (x1, y1)]
                    if all(
                        DETECTION_MARGIN <= x < image.science.shape[1] - DETECTION_MARGIN
                        and DETECTION_MARGIN <= y < image.science.shape[0] - DETECTION_MARGIN
                        for (x, y), image in zip(candidate, images, strict=True)
                    ) and all(
                        _clean_path(image, [position])
                        for image, position in zip(images, candidate, strict=True)
                    ):
                        positions = candidate
                        break
                if positions is None:
                    continue
                clean_trials += 1

                epoch_detections = []
                for index, ((x, y), image, wcs, path) in enumerate(
                    zip(positions, images, wcs_list, (first_path, second_path), strict=True)
                ):
                    found, x_offset, y_offset = _cutout(image, x, y, snr)
                    matches = [
                        detection
                        for detection in found
                        if np.hypot(
                            detection.peak_x + x_offset - x,
                            detection.peak_y + y_offset - y,
                        )
                        <= 2
                    ]
                    if not matches:
                        epoch_detections = []
                        break
                    peak = max(matches, key=lambda detection: detection.peak_snr)
                    peak_x = float(peak.peak_x + x_offset)
                    peak_y = float(peak.peak_y + y_offset)
                    peak_position_errors_pix.append((peak_x - x, peak_y - y))
                    epoch_detections.append(
                        epoch_detection(
                            wcs,
                            archive_id=path.stem,
                            plane_selector="primary",
                            x_pixel=peak_x,
                            y_pixel=peak_y,
                            # Direct detection reports pixel peaks, not fitted
                            # centroids; use a conservative half-pixel variance.
                            pixel_covariance=(
                                PIXEL_POSITION_VARIANCE,
                                0.0,
                                PIXEL_POSITION_VARIANCE,
                            ),
                            observation_time=midpoints[index],
                            # Flux is not used by association; keep neutral placeholders.
                            flux_ujy=1.0,
                            flux_uncertainty_ujy=1.0,
                        )
                    )

                if len(epoch_detections) != 2:
                    continue
                detected_both += 1
                tracks = associate(epoch_detections, RATE_WINDOW).tracks
                target_keys = frozenset(d.key for d in epoch_detections)
                track = next((item for item in tracks if item.keys == target_keys), None)
                if track is None:
                    continue
                associated += 1
                fit = estimate_motion(track, max_span_hours=84)
                fitted_speed = float(np.hypot(fit.east_arcsec_per_hour, fit.north_arcsec_per_hour))
                absolute_rate_errors.append(abs(fitted_speed - rate))
                rate_delta = np.array([fit.east_arcsec_per_hour - rate, fit.north_arcsec_per_hour])
                rate_error_chi2.append(
                    float(rate_delta @ np.linalg.solve(fit.rate_covariance, rate_delta))
                )
                rate_recovered += RATE_WINDOW.allows(fitted_speed)

            rows.append(
                {
                    "first_image": first_path.name,
                    "second_image": second_path.name,
                    "seed": seed,
                    "trials_requested": trials,
                    "clean_pairs": clean_trials,
                    "snr": snr,
                    "baseline_hours": baseline,
                    "displacement_arcsec": displacement,
                    "true_rate_arcsec_per_hour": rate,
                    "detected_in_both": detected_both,
                    "associated_pairs": associated,
                    "fitted_rates_in_window": rate_recovered,
                    "median_abs_rate_error_arcsec_per_hour": (
                        float(np.median(absolute_rate_errors)) if absolute_rate_errors else ""
                    ),
                    "peak_position_rms_pix": (
                        float(np.sqrt(np.mean(np.sum(np.square(peak_position_errors_pix), axis=1))))
                        if peak_position_errors_pix
                        else ""
                    ),
                    "rate_error_68pct_coverage": (
                        float(np.mean(np.asarray(rate_error_chi2) <= RATE_ERROR_CHI2_68))
                        if rate_error_chi2
                        else ""
                    ),
                    "rate_error_95pct_coverage": (
                        float(np.mean(np.asarray(rate_error_chi2) <= RATE_ERROR_CHI2_95))
                        if rate_error_chi2
                        else ""
                    ),
                    "provisional_two_epoch_fit": True,
                }
            )

    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--trials", type=int, default=50)
    parser.add_argument("--seed", type=int, default=15017)
    args = parser.parse_args()
    run(args.first, args.second, args.output, trials=args.trials, seed=args.seed)
