"""Run the Classical V1 gates on a cutout centred on M101."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from astropy.coordinates import SkyCoord
from astropy.nddata import Cutout2D
from astropy.nddata.utils import NoOverlapError, PartialOverlapError

from spherex_reduction.alignment import AlignmentInput, align, resample
from spherex_reduction.difference import subtract
from spherex_reduction.difference_noise import qualify
from spherex_reduction.fits_reader import read_observation
from spherex_reduction.preprocessing import preprocess_image
from spherex_reduction.psf_matching import match_psf_and_scale
from spherex_reduction.residual_alignment import check_alignment
from spherex_reduction.suitability import Capability, assess_pair, summarize_exposure

CENTRE = SkyCoord(210.8023, 54.3489, unit="deg")


def cutout(path, exposure, size):
    observation = read_observation(path)
    image = preprocess_image(observation)
    crop = Cutout2D(image.science, CENTRE, size, wcs=exposure.wcs, mode="strict")
    return AlignmentInput(
        crop.data,
        crop.wcs,
        image.noise.variance[crop.slices_original],
        image.noise.valid[crop.slices_original],
    )


def run(first: Path, second: Path, size: int) -> dict:
    reference, target = summarize_exposure(first), summarize_exposure(second)
    # Round up the nominal half-diagonal at 6.2 arcsec per pixel.
    radius_deg = size * 0.00125
    pair = assess_pair(reference, target, region=(CENTRE, radius_deg))
    outcome = {
        "cutout_pixels": size,
        "suitability_radius_deg": radius_deg,
        "suitability": pair.to_dict(),
    }
    if not pair.allowed(Capability.DIFFERENCE):
        return outcome
    try:
        a, b = cutout(first, reference, size), cutout(second, target, size)
    except (NoOverlapError, PartialOverlapError):
        outcome["cutout"] = {"allowed": False, "reason": "incomplete_cutout_coverage"}
        return outcome
    gate = check_alignment(a, b)
    outcome["alignment"] = gate.diagnostics()
    if not gate.open:
        return outcome
    result = align([a])
    match = match_psf_and_scale(
        result.grid, result.images[0], resample(b, result.grid, gate.offset)
    )
    outcome["psf_match"] = match.diagnostics()
    if match.open:
        noise = qualify(subtract(result.grid, pair, gate, match)).qualification
        outcome["significance"] = asdict(noise)
    return outcome


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--size", type=int, choices=(200, 400), default=200)
    args = parser.parse_args()
    print(json.dumps(run(args.reference, args.target, args.size), indent=2))
