"""Seeded Task A15 Monte Carlo for association and short-arc motion sensitivity.

This is a detection-catalog simulation, not a FITS image injection. It uses
the measured isolated-source recovery fractions from Task 20 and idealized
centroid errors to isolate the motion/association response.
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import astropy.units as u
import numpy as np
from astropy.coordinates import SkyCoord
from astropy.time import Time

from spherex_reduction.association import RateWindow, TangentPlane, associate, hours_between
from spherex_reduction.epoch_detections import EpochDetection
from spherex_reduction.motion import estimate_motion

SEED = 15015
TRIALS = 200
CONTROL_TRIALS = 1000
PIXEL_SCALE_ARCSEC = 6.2
PSF_SIGMA_PIX = 1.2
STATIONARY_SOURCE_ANGLES = (0, 90, 180, 270)
SNR_LEVELS = (6, 10, 20)
BASELINES_HOURS = (2, 24, 84)
DISPLACEMENTS_ARCSEC = (10, 50, 200, 1000)
HOURS_PER_JULIAN_YEAR = 365.25 * 24
T0 = Time("2025-08-03T00:00:00", scale="utc")
CENTRE = SkyCoord(150, 30, unit="deg")

# Task 20 isolated, threshold-5 recovery on four DR1 frames (800 attempts per SNR).
RECOVERY = {6: 756 / 800, 10: 1.0, 20: 1.0}
RATE_WINDOW = RateWindow(0.5, 300.0)
SEED_SIGNIFICANCE_SIGMA = 3.0


def _seed_clears_rate_floor(a: EpochDetection, b: EpochDetection) -> bool:
    """Whether a two-epoch seed's conservative speed bound clears the floor."""
    hours = abs(hours_between(b, a))
    if hours <= 0:
        return False
    plane = TangentPlane(a.ra_deg, a.dec_deg)
    offset = plane.xy(b) - plane.xy(a)
    speed = float(np.hypot(*offset) / hours)
    rate_covariance = (a.sky_covariance_arcsec2 + b.sky_covariance_arcsec2) / hours**2
    sigma_max = float(np.sqrt(np.linalg.eigvalsh(rate_covariance)[-1]))
    return speed - SEED_SIGNIFICANCE_SIGMA * sigma_max >= RATE_WINDOW.min_arcsec_per_hour


def _track_has_significant_pair(
    track, allowed_keys: set[str] | frozenset[str] | None = None
) -> bool:
    members = [m.detection for m in track.members]
    if allowed_keys is not None:
        members = [d for d in members if d.key in allowed_keys]
    return any(
        _seed_clears_rate_floor(a, b) for i, a in enumerate(members) for b in members[i + 1 :]
    )


def _detection(epoch: int, source: str, position: SkyCoord, hours: float, sigma: float):
    source_offset = 1 if source == "target" else 10 + 10 * int(source.removeprefix("star"))
    return EpochDetection(
        archive_id=f"level2_a15_e{epoch}",
        plane_selector="primary",
        x_pixel=float(epoch * 100 + source_offset),
        y_pixel=float(hours),
        pixel_covariance=(0.01, 0.0, 0.01),
        observation_time=T0 + hours * u.hour,
        ra_deg=float(position.ra.deg),
        dec_deg=float(position.dec.deg),
        sigma_ra_arcsec=sigma,
        sigma_dec_arcsec=sigma,
        ra_dec_corr=0.0,
        flux_ujy=100.0,
        flux_uncertainty_ujy=100.0 / 10,
    )


def _scene(
    rng, snr: int, baseline: float, displacement: float, *, include_target: bool, epochs: int = 3
):
    hours = np.linspace(0.0, baseline, epochs)
    speed = displacement / baseline
    sigma = PSF_SIGMA_PIX * PIXEL_SCALE_ARCSEC / snr
    detections = []
    target_keys = set()

    for epoch, h in enumerate(hours):
        if include_target and rng.random() < RECOVERY[snr]:
            truth = CENTRE.directional_offset_by(90 * u.deg, speed * h * u.arcsec)
            measured = truth.spherical_offsets_by(
                rng.normal(0, sigma) * u.arcsec,
                rng.normal(0, sigma) * u.arcsec,
            )
            detection = _detection(epoch, "target", measured, h, sigma)
            detections.append(detection)
            target_keys.add(detection.key)

        # Four stationary controls, well away from the simulated path.
        for star, pa in enumerate(STATIONARY_SOURCE_ANGLES):
            truth = CENTRE.directional_offset_by((pa + 45) * u.deg, (5000 + 100 * star) * u.arcsec)
            measured = truth.spherical_offsets_by(
                rng.normal(0, sigma) * u.arcsec,
                rng.normal(0, sigma) * u.arcsec,
            )
            detections.append(_detection(epoch, f"star{star}", measured, h, sigma))

    return detections, target_keys, speed


def run(output: Path, *, trials: int = TRIALS, control_trials: int = CONTROL_TRIALS) -> None:
    if trials < 1 or control_trials < 1:
        raise ValueError("Trial counts must be positive integers.")
    rng = np.random.default_rng(SEED)
    rows = []
    for snr in SNR_LEVELS:
        for baseline in BASELINES_HOURS:
            false_fields = 0
            significant_false_fields = 0
            for _ in range(control_trials):
                detections, _, _ = _scene(
                    rng, snr, baseline, DISPLACEMENTS_ARCSEC[0], include_target=False
                )
                control_tracks = associate(detections, RATE_WINDOW).tracks
                false_fields += bool(control_tracks)
                significant_false_fields += any(
                    _track_has_significant_pair(track) for track in control_tracks
                )

            for displacement in DISPLACEMENTS_ARCSEC:
                rate = displacement / baseline
                recovered = 0
                full = 0
                significant_recovered = 0
                significant_full = 0
                rate_errors = []
                normalized_rate_errors = []
                for _ in range(trials):
                    detections, target_keys, truth_rate = _scene(
                        rng, snr, baseline, displacement, include_target=True
                    )
                    result = associate(detections, RATE_WINDOW)
                    candidates = [t for t in result.tracks if t.keys & target_keys]
                    if not candidates:
                        continue
                    track = max(candidates, key=lambda t: len(t.keys & target_keys))
                    if len(track.keys & target_keys) < 2:
                        continue
                    recovered += 1
                    seed_significant = _track_has_significant_pair(track, target_keys)
                    significant_recovered += seed_significant
                    if target_keys <= track.keys:
                        full += 1
                        significant_full += seed_significant
                    estimate = estimate_motion(track, max_span_hours=baseline + 1e-6)
                    fitted_rate = float(
                        np.hypot(estimate.east_arcsec_per_hour, estimate.north_arcsec_per_hour)
                    )
                    rate_errors.append(fitted_rate - truth_rate)
                    cov = estimate.rate_covariance
                    radial_sigma = float(np.sqrt(np.linalg.eigvalsh(cov)[-1]))
                    normalized_rate_errors.append((fitted_rate - truth_rate) / radial_sigma)

                rows.append(
                    {
                        "snr": snr,
                        "baseline_hours": baseline,
                        "end_displacement_arcsec": displacement,
                        "rate_arcsec_per_hour": rate,
                        "centroid_sigma_arcsec": PSF_SIGMA_PIX * PIXEL_SCALE_ARCSEC / snr,
                        "task20_per_epoch_recovery": RECOVERY[snr],
                        "trials": trials,
                        "tracks_with_2plus_members": recovered,
                        "track_completeness_percent": 100 * recovered / trials,
                        "tracks_with_all_3_epochs": full,
                        "all_epoch_completeness_percent": 100 * full / trials,
                        "tracks_with_significant_target_seed": significant_recovered,
                        "significant_target_seed_completeness_percent": (
                            100 * significant_recovered / trials
                        ),
                        "all_3_epochs_with_significant_target_seed": significant_full,
                        "significant_full_trajectory_percent": 100 * significant_full / trials,
                        "median_rate_error_arcsec_per_hour": float(np.median(rate_errors))
                        if rate_errors
                        else "",
                        "p90_abs_rate_error_arcsec_per_hour": float(
                            np.percentile(np.abs(rate_errors), 90)
                        )
                        if rate_errors
                        else "",
                        "rate_error_pull_std": float(np.std(normalized_rate_errors, ddof=1))
                        if len(normalized_rate_errors) > 1
                        else "",
                        "stationary_control_trials": control_trials,
                        "stationary_false_track_fields": false_fields,
                        "stationary_false_track_percent": 100 * false_fields / control_trials,
                        "stationary_false_fields_after_seed_significance": significant_false_fields,
                        "stationary_false_percent_after_seed_significance": (
                            100 * significant_false_fields / control_trials
                        ),
                        "rate_in_default_window": RATE_WINDOW.allows(rate),
                    }
                )

    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run_stationary_cadence(control_trials: int = CONTROL_TRIALS) -> None:
    """Compare stationary controls at fixed two-hour span and varying cadence."""
    if control_trials < 1:
        raise ValueError("Control trial count must be positive.")
    rng = np.random.default_rng(SEED)
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(
        ("snr", "epochs", "fields", "false_fields", "stationary_sources", "sources_in_false_tracks")
    )
    source_count = len(STATIONARY_SOURCE_ANGLES)
    for snr in SNR_LEVELS:
        for epochs in (2, 3, 4):
            false_fields = 0
            false_sources = 0
            for _ in range(control_trials):
                detections, _, _ = _scene(rng, snr, 2.0, 0.0, include_target=False, epochs=epochs)
                # Each epoch emits the same four controls in source order.
                labels = {d.key: i % source_count for i, d in enumerate(detections)}
                tracks = associate(detections, RATE_WINDOW).tracks
                false_fields += bool(tracks)
                false_sources += len({labels[key] for track in tracks for key in track.keys})
            writer.writerow(
                (
                    snr,
                    epochs,
                    control_trials,
                    false_fields,
                    source_count * control_trials,
                    false_sources,
                )
            )
            sys.stdout.flush()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--trials", type=int, default=TRIALS)
    parser.add_argument("--control-trials", type=int, default=CONTROL_TRIALS)
    parser.add_argument(
        "--stationary-cadence",
        action="store_true",
        help="Print the two-hour control CSV to stdout.",
    )
    args = parser.parse_args()
    if args.stationary_cadence:
        if args.output is not None:
            parser.error("--stationary-cadence writes to stdout; omit the output path.")
        run_stationary_cadence(args.control_trials)
    else:
        if args.output is None:
            parser.error("the catalog simulation requires an output path.")
        run(args.output, trials=args.trials, control_trials=args.control_trials)
