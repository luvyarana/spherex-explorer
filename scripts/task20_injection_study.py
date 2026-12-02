"""Seed-2020 direct-detection injection study on checksum-verified DR1 inputs."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

import numpy as np

from spherex_reduction.direct_detection import detect_sources
from spherex_reduction.fits_reader import read_observation
from spherex_reduction.preprocessing import PreprocessedImage, preprocess_image
from spherex_reduction.quality import NoiseArrays

MANIFEST = Path(__file__).resolve().parents[1] / "docs/research/data/task20-inputs.json"


def evaluate(backgrounds, sigmas, *, seed=2020):
    """Run every setting on the same accepted cutouts, including all misses."""
    rng = np.random.default_rng(seed)
    offsets = rng.uniform(-0.5, 0.5, (len(backgrounds), 2))
    yy, xx = np.mgrid[:11, :11]
    rows = []
    for threshold in (5, 8):
        for signal in (6, 10, 20):
            for companion in (False, True):
                recovered = 0
                for background, sigma, (dx, dy) in zip(backgrounds, sigmas, offsets, strict=True):
                    x, y = 5 + dx, 5 + dy
                    profile = np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * 1.2**2))
                    profile /= profile[5, 5]
                    science = background.copy() + signal * sigma[5, 5] * profile
                    if companion:
                        neighbor = np.exp(-((xx - x - 4) ** 2 + (yy - y) ** 2) / (2 * 1.2**2))
                        neighbor /= neighbor[5, 9]
                        science += 10 * sigma[5, 9] * neighbor
                    noise = NoiseArrays(np.ones((11, 11), bool), sigma**2, sigma, 1 / sigma**2)
                    image = PreprocessedImage(science, noise, None, 0.0, 121)
                    peaks = detect_sources(image, threshold=threshold)
                    recovered += any(np.hypot(p.peak_x - x, p.peak_y - y) <= 2 for p in peaks)
                rows.append(
                    dict(
                        threshold=threshold,
                        signal_snr=signal,
                        companion=companion,
                        trials=len(backgrounds),
                        recovered=recovered,
                    )
                )
    return rows


def run(data_root: Path, output: Path, *, per_frame=200):
    if per_frame < 1:
        raise ValueError("Trials per frame must be positive.")
    rng = np.random.default_rng(2020)
    backgrounds, sigmas = [], []
    for record in json.loads(MANIFEST.read_text()):
        matches = list(data_root.rglob(record["archive_id"] + ".fits"))
        if len(matches) != 1:
            raise ValueError(f"Expected one local file for {record['archive_id']}")
        path = matches[0]
        if hashlib.sha256(path.read_bytes()).hexdigest() != record["sha256"]:
            raise ValueError(f"Checksum mismatch: {path.name}")
        image = preprocess_image(read_observation(path))
        height, width = image.science.shape
        selected = set()
        for _ in range(1_000_000):
            x, y = int(rng.integers(5, width - 5)), int(rng.integers(5, height - 5))
            if (x, y) in selected:
                continue
            cut = np.s_[y - 5 : y + 6, x - 5 : x + 6]
            if not image.noise.valid[cut].all():
                continue
            science, sigma = image.science[cut], image.noise.sigma[cut]
            if np.max(science / sigma) >= 5:
                continue
            selected.add((x, y))
            backgrounds.append(science.copy())
            sigmas.append(sigma.copy())
            if len(selected) == per_frame:
                break
        if len(selected) != per_frame:
            raise ValueError(f"Insufficient clean cutouts: {path.name}")
    rows = evaluate(backgrounds, sigmas)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.data_root, args.output)
