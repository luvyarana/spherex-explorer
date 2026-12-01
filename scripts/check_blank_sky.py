"""Compare aperture noise estimates with blank-sky scatter in DR1 exposures."""

import argparse
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
from astropy import units as u

from spherex_reduction.fits_reader import read_observation
from spherex_reduction.forced_photometry import gaussian_aperture_upper_limit
from spherex_reduction.photometry import measure_aperture
from spherex_reduction.quality import flag_bits, reject_mask, sky_reject
from spherex_reduction.wcs import celestial_wcs, local_pixel_solid_angle, pixel_to_sky


def check_file(path: Path, *, injection_coverage: bool = False) -> dict:
    observation = read_observation(path)
    wcs = celestial_wcs(observation.science_header)
    bits = flag_bits(observation.flags_header)
    veto = reject_mask(observation.flags, bits, reject=sky_reject(bits))
    height, width = veto.shape
    rng = np.random.default_rng(42)
    levels = (2.0, 3.0, 5.0)  # injected aperture flux / local predicted sigma
    covered = dict.fromkeys(levels, 0)
    if injection_coverage:
        injected = replace(observation, science=observation.science.astype(float, copy=True))
        unit = u.Unit(observation.science_header["BUNIT"])
        offset = np.arange(-6, 7)
        distance_squared = offset[:, None] ** 2 + offset**2
        profile = np.exp(-distance_squared / (2 * 1.2**2))
        profile /= profile[distance_squared < 2.5**2].sum()
    fluxes = []
    scores = []
    trials = [(x, y) for y in range(12, height - 12, 21) for x in range(12, width - 12, 21)]
    for index in rng.permutation(len(trials)):
        x, y = trials[index]
        if veto[y - 3 : y + 4, x - 3 : x + 4].any():
            continue
        position = pixel_to_sky(wcs, x, y)
        result = measure_aperture(observation, position, radius=2.5, annulus=(5, 9))
        sigma = result.independent_pixel_uncertainty_ujy
        if sigma is None or sigma <= 0:
            continue
        fluxes.append(result.flux_ujy)
        scores.append(result.flux_ujy / sigma)
        if injection_coverage:
            scale = (unit * local_pixel_solid_angle(wcs, x, y)).to_value(u.uJy)
            cut = np.s_[y - 6 : y + 7, x - 6 : x + 7]
            for level in levels:
                truth = level * sigma
                injected.science[cut] = observation.science[cut] + profile * (truth / scale)
                measurement = measure_aperture(injected, position, radius=2.5, annulus=(5, 9))
                limit = gaussian_aperture_upper_limit(measurement, sigma_multiplier=1.645)
                if limit is None:
                    raise RuntimeError("A usable control aperture unexpectedly lost its limit.")
                covered[level] += int(limit.flux_ujy >= truth)
            injected.science[cut] = observation.science[cut]
        if len(scores) == 256:
            break

    if not scores:
        raise ValueError(f"No usable blank-sky apertures in {path.name}.")
    scores = np.asarray(scores)
    center = np.median(scores)
    report = {
        "file": path.name,
        "apertures": len(scores),
        "median_flux_ujy": float(np.median(fluxes)),
        "median_flux_over_sigma": float(center),
        "robust_scatter_over_sigma": float(1.4826 * np.median(np.abs(scores - center))),
        "fraction_below_minus_3_sigma": float(np.mean(scores < -3)),
        "fraction_above_plus_3_sigma": float(np.mean(scores > 3)),
    }
    if injection_coverage:
        report["positive_injection_coverage"] = {
            str(level): {"covered": count, "trials": len(scores)}
            for level, count in covered.items()
        }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fits", nargs="+", type=Path)
    parser.add_argument("--injection-coverage", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps(
            [check_file(path, injection_coverage=args.injection_coverage) for path in args.fits],
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
