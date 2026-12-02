"""Test direct-detection recovery for moving Gaussian injections in one DR1 FITS image.

This complements the catalog-level A15 Monte Carlo by adding sources to clean
pixel cutouts from a real image and running the Task 18 detector.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import astropy.units as u
import numpy as np

from spherex_reduction.association import RateWindow
from spherex_reduction.direct_detection import detect_sources
from spherex_reduction.fits_reader import read_observation
from spherex_reduction.preprocessing import PreprocessedImage, preprocess_image
from spherex_reduction.quality import NoiseArrays
from spherex_reduction.wcs import celestial_wcs, pixel_to_sky, sky_to_pixel

SNR_LEVELS = (6, 10, 20)
BASELINES_HOURS = (2, 24, 84)
DISPLACEMENTS_ARCSEC = (10, 50, 200, 1000)
PSF_SIGMA_PIX = 1.2
DETECTION_THRESHOLD = 5.0
STAMP_RADIUS = int(np.ceil(5 * PSF_SIGMA_PIX))
DETECTION_MARGIN = STAMP_RADIUS + 2
RATE_WINDOW = RateWindow(0.5, 300.0)
MIN_USABLE_PROFILE_FRACTION = 0.9


def _profile(x: float, y: float, sigma: float) -> tuple[np.ndarray, int, int]:
    center_x, center_y = round(x), round(y)
    xs = np.arange(center_x - STAMP_RADIUS, center_x + STAMP_RADIUS + 1)
    ys = np.arange(center_y - STAMP_RADIUS, center_y + STAMP_RADIUS + 1)
    radius2 = (xs[None, :] - x) ** 2 + (ys[:, None] - y) ** 2
    profile = np.exp(-0.5 * radius2 / sigma**2)
    profile /= profile.sum()
    return profile, int(xs[0]), int(ys[0])


def _cutout(image: PreprocessedImage, x: float, y: float, snr: float):
    center_x, center_y = round(x), round(y)
    x0, x1 = center_x - DETECTION_MARGIN, center_x + DETECTION_MARGIN + 1
    y0, y1 = center_y - DETECTION_MARGIN, center_y + DETECTION_MARGIN + 1
    ys, xs = slice(y0, y1), slice(x0, x1)
    science = image.science[ys, xs].copy()
    noise = image.noise
    valid = noise.valid[ys, xs]
    sigma = noise.sigma[ys, xs]
    profile, px0, py0 = _profile(x, y, PSF_SIGMA_PIX)
    profile_y = slice(py0 - y0, py0 - y0 + profile.shape[0])
    profile_x = slice(px0 - x0, px0 - x0 + profile.shape[1])
    local_noise = NoiseArrays(
        valid=valid,
        variance=noise.variance[ys, xs],
        sigma=sigma,
        weight=noise.weight[ys, xs],
    )
    profile_valid = profile * local_noise.valid[profile_y, profile_x]
    peak_y, peak_x = np.unravel_index(np.argmax(profile_valid), profile.shape)
    peak_profile = float(profile[peak_y, peak_x])
    peak_sigma = float(sigma[profile_y.start + peak_y, profile_x.start + peak_x])
    science[profile_y, profile_x] += snr * peak_sigma * profile / peak_profile
    overflow = None if image.overflow is None else image.overflow[ys, xs]
    injected = PreprocessedImage(
        science=science,
        noise=local_noise,
        unit=image.unit,
        background=image.background,
        background_pixel_count=image.background_pixel_count,
        overflow=overflow,
    )
    found = detect_sources(injected, threshold=DETECTION_THRESHOLD)
    return found, x0, y0


def _positions(wcs, x: float, y: float, displacement: float):
    start = pixel_to_sky(wcs, x, y)
    fractions = (0.0, 0.5, 1.0)
    skies = [
        start.directional_offset_by(90 * u.deg, fraction * displacement * u.arcsec)
        for fraction in fractions
    ]
    return [tuple(map(float, sky_to_pixel(wcs, sky))) for sky in skies]


def _clean_path(image: PreprocessedImage, positions) -> bool:
    for x, y in positions:
        cx, cy = round(x), round(y)
        y0, y1 = cy - STAMP_RADIUS, cy + STAMP_RADIUS + 1
        x0, x1 = cx - STAMP_RADIUS, cx + STAMP_RADIUS + 1
        valid = image.noise.valid[y0:y1, x0:x1]
        if valid.shape != (2 * STAMP_RADIUS + 1, 2 * STAMP_RADIUS + 1):
            return False
        profile, _, _ = _profile(x, y, PSF_SIGMA_PIX)
        if float(profile[valid].sum()) < MIN_USABLE_PROFILE_FRACTION:
            return False
        science = image.science[y0:y1, x0:x1]
        sigma = image.noise.sigma[y0:y1, x0:x1]
        snr = np.full(science.shape, -np.inf)
        np.divide(science, sigma, out=snr, where=valid)
        if float(np.max(snr)) >= DETECTION_THRESHOLD:
            return False
    return True


def run(
    fits_path: Path,
    output: Path,
    *,
    trials: int = 50,
    seed: int = 15016,
) -> None:
    if trials < 1:
        raise ValueError("Trial count must be positive.")
    observation = read_observation(fits_path)
    image = preprocess_image(observation)
    wcs = celestial_wcs(observation.science_header)
    height, width = image.science.shape
    rng = np.random.default_rng(seed)
    rows = []

    for baseline in BASELINES_HOURS:
        for displacement in DISPLACEMENTS_ARCSEC:
            rate = displacement / baseline
            recovered_epoch_count = {snr: 0 for snr in SNR_LEVELS}
            recovered_full = {snr: 0 for snr in SNR_LEVELS}
            accepted_paths = 0
            for _ in range(trials):
                positions = None
                for _ in range(20_000):
                    x = float(rng.integers(DETECTION_MARGIN, width - DETECTION_MARGIN))
                    y = float(rng.integers(DETECTION_MARGIN, height - DETECTION_MARGIN))
                    candidate = _positions(wcs, x, y, displacement)
                    if all(
                        DETECTION_MARGIN <= px < width - DETECTION_MARGIN
                        and DETECTION_MARGIN <= py < height - DETECTION_MARGIN
                        for px, py in candidate
                    ) and _clean_path(image, candidate):
                        positions = candidate
                        break
                if positions is None:
                    continue
                accepted_paths += 1
                for snr in SNR_LEVELS:
                    detected_epochs = 0
                    for x, y in positions:
                        detections, x0, y0 = _cutout(image, x, y, snr)
                        match = any(
                            np.hypot(d.peak_x + x0 - x, d.peak_y + y0 - y) <= 2 for d in detections
                        )
                        detected_epochs += bool(match)
                    recovered_epoch_count[snr] += detected_epochs
                    recovered_full[snr] += detected_epochs == len(positions)

            for snr in SNR_LEVELS:
                denominator = accepted_paths
                rows.append(
                    {
                        "fits_file": fits_path.name,
                        "seed": seed,
                        "trials_requested": trials,
                        "trials_with_clean_paths": denominator,
                        "snr": snr,
                        "baseline_hours": baseline,
                        "end_displacement_arcsec": displacement,
                        "rate_arcsec_per_hour": rate,
                        "detector_threshold": DETECTION_THRESHOLD,
                        "epoch_injections": denominator * 3,
                        "recovered_epochs": recovered_epoch_count[snr],
                        "epoch_recovery_percent": (
                            100 * recovered_epoch_count[snr] / (denominator * 3)
                            if denominator
                            else ""
                        ),
                        "full_trajectory_recoveries": recovered_full[snr],
                        "full_trajectory_recovery_percent": (
                            100 * recovered_full[snr] / denominator if denominator else ""
                        ),
                        "within_default_rate_window": RATE_WINDOW.allows(rate),
                    }
                )

    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fits", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--trials", type=int, default=50)
    parser.add_argument("--seed", type=int, default=15016)
    args = parser.parse_args()
    run(args.fits, args.output, trials=args.trials, seed=args.seed)
