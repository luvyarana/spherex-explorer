"""Measure false Task 21 tracks as stationary-field source density increases."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import astropy.units as u
import numpy as np
from astropy.coordinates import SkyCoord

from spherex_reduction.association import RateWindow, associate

if __package__:
    from .validate_motion_sensitivity import _detection
else:
    from validate_motion_sensitivity import _detection

SEED = 15018
SNR = 10
BASELINE_HOURS = 2.0
FIELD_AREA_DEG2 = 11.403
DEFAULT_SOURCE_COUNTS = (4, 20, 100, 500, 2000)
RATE_WINDOW = RateWindow(0.5, 300.0)
PIXEL_SCALE_ARCSEC = 6.2
PSF_SIGMA_PIX = 1.2


def _stationary_field(rng: np.random.Generator, source_count: int):
    """Create three noisy epochs of a uniform stationary field."""
    side_deg = np.sqrt(FIELD_AREA_DEG2)
    east = rng.uniform(-side_deg / 2, side_deg / 2, source_count) * u.deg
    north = rng.uniform(-side_deg / 2, side_deg / 2, source_count) * u.deg
    centre = SkyCoord(150, 30, unit="deg")
    truth = centre.spherical_offsets_by(east, north)
    sigma_arcsec = PSF_SIGMA_PIX * PIXEL_SCALE_ARCSEC / SNR
    detections = []
    source_by_key = {}

    for epoch, hours in enumerate((0.0, BASELINE_HOURS / 2, BASELINE_HOURS)):
        noisy = truth.spherical_offsets_by(
            rng.normal(0, sigma_arcsec, source_count) * u.arcsec,
            rng.normal(0, sigma_arcsec, source_count) * u.arcsec,
        )
        for source in range(source_count):
            detection = _detection(
                epoch,
                f"star{source}",
                SkyCoord(noisy.ra[source], noisy.dec[source]),
                hours,
                sigma_arcsec,
            )
            detections.append(detection)
            source_by_key[detection.key] = source
    return detections, source_by_key


def run(output: Path, *, source_counts=DEFAULT_SOURCE_COUNTS, trials: int = 20) -> None:
    if trials < 1 or any(count < 1 for count in source_counts):
        raise ValueError("Trial count and source counts must be positive.")
    rng = np.random.default_rng(SEED)
    rows = []

    for source_count in source_counts:
        false_fields = false_tracks = tracks_with_members = 0
        for _ in range(trials):
            detections, source_by_key = _stationary_field(rng, source_count)
            tracks = associate(detections, RATE_WINDOW).tracks
            false_fields += bool(tracks)
            false_tracks += len(tracks)
            tracks_with_members += len(
                {source_by_key[key] for track in tracks for key in track.keys}
            )
        rows.append(
            {
                "seed": SEED,
                "snr": SNR,
                "baseline_hours": BASELINE_HOURS,
                "field_area_deg2": FIELD_AREA_DEG2,
                "stationary_sources_per_epoch": source_count,
                "trials": trials,
                "fields_with_false_tracks": false_fields,
                "false_field_percent": 100 * false_fields / trials,
                "total_false_tracks": false_tracks,
                "mean_false_tracks_per_field": false_tracks / trials,
                "unique_stationary_sources_in_tracks": tracks_with_members,
                "source_member_percent": 100 * tracks_with_members / (source_count * trials),
            }
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--sources", type=int, nargs="+", default=DEFAULT_SOURCE_COUNTS)
    parser.add_argument("--trials", type=int, default=20)
    args = parser.parse_args()
    run(args.output, source_counts=args.sources, trials=args.trials)
