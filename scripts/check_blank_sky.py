"""Compare aperture noise estimates with blank-sky scatter in DR1 exposures."""

import argparse
import json
from pathlib import Path

import numpy as np

from spherex_reduction.fits_reader import read_observation
from spherex_reduction.photometry import measure_aperture
from spherex_reduction.quality import flag_bits, reject_mask, sky_reject
from spherex_reduction.wcs import celestial_wcs, pixel_to_sky


def check_file(path: Path) -> dict:
    observation = read_observation(path)
    wcs = celestial_wcs(observation.science_header)
    bits = flag_bits(observation.flags_header)
    veto = reject_mask(observation.flags, bits, reject=sky_reject(bits))
    height, width = veto.shape
    rng = np.random.default_rng(42)
    fluxes = []
    scores = []
    trials = [(x, y) for y in range(12, height - 12, 21) for x in range(12, width - 12, 21)]
    for index in rng.permutation(len(trials)):
        x, y = trials[index]
        if veto[y - 3 : y + 4, x - 3 : x + 4].any():
            continue
        result = measure_aperture(observation, pixel_to_sky(wcs, x, y), radius=2.5, annulus=(5, 9))
        sigma = result.independent_pixel_uncertainty_ujy
        if sigma is None or sigma <= 0:
            continue
        fluxes.append(result.flux_ujy)
        scores.append(result.flux_ujy / sigma)
        if len(scores) == 256:
            break

    if not scores:
        raise ValueError(f"No usable blank-sky apertures in {path.name}.")
    scores = np.asarray(scores)
    center = np.median(scores)
    return {
        "file": path.name,
        "apertures": len(scores),
        "median_flux_ujy": float(np.median(fluxes)),
        "median_flux_over_sigma": float(center),
        "robust_scatter_over_sigma": float(1.4826 * np.median(np.abs(scores - center))),
        "fraction_below_minus_3_sigma": float(np.mean(scores < -3)),
        "fraction_above_plus_3_sigma": float(np.mean(scores > 3)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fits", nargs="+", type=Path)
    args = parser.parse_args()
    print(json.dumps([check_file(path) for path in args.fits], indent=2))


if __name__ == "__main__":
    main()
