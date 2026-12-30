"""Difference imaging inside a comparison job, where every gate passes (A25, decision D2).

For each target against the reference, in this order: A1 suitability, full
coverage of the cutout in both images, star alignment (A11), PSF and flux
matching (Task 14), blank-sky noise (Task 16) and blank-sky tails (Task 17).
The first closed gate ends that pair. Nothing is stored for it except the
reason, as ``gate:reason``, and the diagnostics of the gates that ran. Direct
tracking always runs, so the job then rests on it alone.

A pair that passes gives one ``difference_fits`` file and its signed
residuals, each linked to the epoch detections at its position. Residuals
never enter tracks.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import astropy.units as u
from astropy.coordinates import SkyCoord
from astropy.nddata import Cutout2D
from astropy.nddata.utils import NoOverlapError, PartialOverlapError

from .alignment import AlignmentInput, align, resample
from .comparison import ComparisonResult, Cutout, JobInput
from .difference import SubtractionRefused, subtract
from .difference_noise import SignificanceRefused, qualify, write_difference_fits
from .epoch_detections import EpochDetection
from .fits_reader import read_observation
from .preprocessing import preprocess_image
from .psf_matching import match_psf_and_scale
from .residual_alignment import check_alignment
from .residuals import Residual, group_residuals
from .significance_mask import significance_mask
from .suitability import Capability, SuitabilityDecision
from .wcs import celestial_wcs, pixel_to_sky

#: A detection supports a residual within 1.5 pixels: the peak pixel's centre
#: is up to 0.7 pixel from the source, and matching blurs the difference.
LINK_RADIUS_ARCSEC = 9.2


@dataclass(frozen=True)
class SkyResidual:
    residual: Residual
    ra_deg: float
    dec_deg: float
    detection_keys: tuple[str, ...]  # epoch detections of either image at this position


@dataclass(frozen=True)
class PairDifference:
    archive_ids: tuple[str, str]  # (reference, target)
    refused_by: str | None  # the first closed gate and its reason; None when all passed
    gates: Mapping[str, Any]  # diagnostics of each gate that ran on the pixels
    path: Path | None = None
    sha256: str | None = None
    residuals: tuple[SkyResidual, ...] = ()


def _load(item: JobInput, cutout: Cutout | None) -> AlignmentInput:
    """The background-subtracted image, cut to the cutout.

    The cut follows the pixel axes, not north. Its corners still lie on the
    circle A1 checked (``Cutout.region``), so A1 covers every pixel used here.
    """
    observation = read_observation(item.path)
    image = preprocess_image(observation)
    wcs = celestial_wcs(observation.science_header)
    if cutout is None:
        return AlignmentInput(image.science, wcs, image.noise.variance, image.noise.valid)
    size = cutout.width_arcmin * u.arcmin
    try:
        cut = Cutout2D(image.science, cutout.centre, size, wcs=wcs, mode="strict")
    except (NoOverlapError, PartialOverlapError) as error:
        raise SubtractionRefused("coverage:incomplete_cutout") from error
    box = cut.slices_original
    return AlignmentInput(cut.data, cut.wcs, image.noise.variance[box], image.noise.valid[box])


def difference_pair(
    reference: JobInput,
    target: JobInput,
    suitability: SuitabilityDecision,
    detections: tuple[EpochDetection, ...],
    cutout: Cutout | None,
    path: Path,
) -> PairDifference:
    """Subtract one pair and write ``path``, or say which gate closed."""
    gates: dict[str, Any] = {}
    try:
        if not suitability.allowed(Capability.DIFFERENCE):
            raise SubtractionRefused(f"suitability:{suitability.fallback_reason}")
        a, b = _load(reference, cutout), _load(target, cutout)
        alignment = check_alignment(a, b)
        gates["alignment"] = {k: v for k, v in alignment.diagnostics().items() if k != "stars"}
        if not alignment.open:
            raise SubtractionRefused(f"alignment:{alignment.reason}")
        aligned = align([a])
        grid = aligned.grid
        match = match_psf_and_scale(
            grid, aligned.images[0], resample(b, grid, offset=alignment.offset)
        )
        gates["psf_match"] = match.diagnostics()
        qualified = qualify(subtract(grid, suitability, alignment, match))
        gates["noise"] = asdict(qualified.qualification)
        mask = significance_mask(qualified)
        gates["tails"] = [asdict(tail) for tail in mask.tails]
    except (SubtractionRefused, SignificanceRefused) as refusal:
        return PairDifference(suitability.archive_ids, refusal.reason, gates)

    difference = qualified.difference
    found = group_residuals(qualified.significance(), mask, difference.valid)
    known = SkyCoord([d.ra_deg for d in detections], [d.dec_deg for d in detections], unit="deg")
    residuals = []
    for residual in found:
        sky = pixel_to_sky(grid.wcs, residual.x, residual.y)
        near = sky.separation(known).arcsec <= LINK_RADIUS_ARCSEC
        keys = tuple(d.key for d, close in zip(detections, near, strict=True) if close)
        residuals.append(SkyResidual(residual, float(sky.ra.deg), float(sky.dec.deg), keys))
    path.parent.mkdir(parents=True, exist_ok=True)
    write_difference_fits(qualified, path, wcs=grid.wcs)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return PairDifference(suitability.archive_ids, None, gates, path, digest, tuple(residuals))


def difference_targets(
    result: ComparisonResult, cutout: Cutout | None, directory: Path
) -> tuple[PairDifference, ...]:
    """Run the difference path for every target of a finished direct-tracking run."""
    reference, *targets = result.inputs
    first, *others = result.epochs
    return tuple(
        difference_pair(
            reference,
            target,
            suitability,
            first.detections + epoch.detections,
            cutout,
            directory / f"difference_{order}.fits",
        )
        for order, (target, suitability, epoch) in enumerate(
            zip(targets, result.suitability, others, strict=True), start=2
        )
    )
