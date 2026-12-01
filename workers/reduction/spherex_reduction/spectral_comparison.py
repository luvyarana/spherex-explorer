"""When two spectral measurements may be compared (tracker task A20).

SPHEREx sees a different wavelength at each detector row, so two
measurements of one source are only comparable as numbers when they measure
the same thing. ``compatibility`` applies the rule agreed with Sainy on
PR #17, and A21 reuses it to group light-curve epochs:

1. both are measured (``value_status``), so gaps and limits stay what they are;
2. same detector, since each has its own filter and response;
3. same calibration: product version and pipeline version;
4. same measurement definition: unit, method, aperture radius and ePSF
   correction;
5. wavelengths from the measured pixel (``local_response``);
6. the bandpasses overlap by at least ``MIN_OVERLAP_FRACTION`` of the
   narrower one, and the bandwidths differ by at most
   ``MAX_BANDWIDTH_DIFFERENCE`` of the narrower one.

An incompatible pair gets every reason, and no quantitative comparison:
separate spectra stay available (A19). Every result also reports the
fractional wavelength offset, since a source's colour turns it into a flux
change of about |alpha| * dlambda / lambda, and names the response used:
the products' embedded preview calibration, until the dedicated spectral
calibration product is used.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import numpy as np
from astropy.io import fits

from .spectra import SpectralSample

#: provisional limits agreed with Sainy (PR #17)
MIN_OVERLAP_FRACTION = 0.80
MAX_BANDWIDTH_DIFFERENCE = 0.10
RESPONSE = "preview: IMAGE alternate WCS W / WCS-WAVE (embedded calibration)"


class Reason(StrEnum):
    NOT_MEASURED = "not_measured"
    DIFFERENT_DETECTOR = "different_detector"
    DIFFERENT_CALIBRATION = "different_calibration"
    DIFFERENT_UNIT = "different_unit"
    DIFFERENT_METHOD = "different_method"
    DIFFERENT_APERTURE = "different_aperture"
    DIFFERENT_EPSF_CORRECTION = "different_epsf_correction"
    WAVELENGTH_NOT_LOCAL = "wavelength_not_local"
    INSUFFICIENT_OVERLAP = "insufficient_overlap"
    BANDWIDTH_MISMATCH = "bandwidth_mismatch"


@dataclass(frozen=True)
class SpectralMeasurement:
    """One measurement with what the rule needs to know about it."""

    archive_id: str
    detector: int
    calibration: str  # e.g. "l2b-v20/6.4+psffix1"
    method: str  # aperture, psf, forced_fixed or forced_track
    aperture_radius_pix: float | None
    epsf_corrected: bool
    flux_unit: str
    value_status: str  # measured, masked or no_coverage
    wavelength_source: str  # local_response, nominal_band or unavailable
    wavelength_um: float | None
    bandwidth_um: float | None
    flux: float | None
    flux_uncertainty: float | None

    @property
    def interval_um(self) -> tuple[float, float] | None:
        if self.wavelength_um is None or self.bandwidth_um is None:
            return None
        half = self.bandwidth_um / 2
        return (self.wavelength_um - half, self.wavelength_um + half)


def exposure_identity(path: str | Path) -> tuple[int, str]:
    """Detector number and calibration identity of a Level 2 product.

    The calibration is the product version from the file name (``l2b-v20``)
    and the pipeline version from the primary header (``VERSION``).
    """
    path = Path(path)
    with fits.open(path, lazy_load_hdus=True) as hdus:
        detector = int(hdus["IMAGE"].header["DETECTOR"])
        pipeline = str(hdus[0].header.get("VERSION", "unknown"))
    found = re.search(r"_spx_(l\w+-v\d+)", path.name)
    product = found.group(1) if found else "unknown"
    return detector, f"{product}/{pipeline}"


def from_spectral_sample(
    sample: SpectralSample,
    *,
    detector: int,
    calibration: str,
    aperture_radius_pix: float,
    epsf_corrected: bool = False,
) -> SpectralMeasurement:
    """An A19 aperture sample; its wavelength comes from the measured pixel."""
    return SpectralMeasurement(
        archive_id=sample.archive_id,
        detector=detector,
        calibration=calibration,
        method="aperture",
        aperture_radius_pix=aperture_radius_pix,
        epsf_corrected=epsf_corrected,
        flux_unit="uJy",
        value_status=sample.status,
        wavelength_source="local_response" if sample.wavelength_um is not None else "unavailable",
        wavelength_um=sample.wavelength_um,
        bandwidth_um=sample.bandwidth_um,
        flux=sample.flux_ujy,
        flux_uncertainty=sample.flux_uncertainty_ujy,
    )


@dataclass(frozen=True)
class Compatibility:
    reasons: tuple[Reason, ...]
    overlap_fraction: float | None  # of the narrower bandpass
    bandwidth_difference: float | None  # relative to the narrower bandwidth
    fractional_offset: float | None  # |dlambda| / mean lambda
    response: str = RESPONSE

    @property
    def compatible(self) -> bool:
        return not self.reasons


def compatibility(a: SpectralMeasurement, b: SpectralMeasurement) -> Compatibility:
    """Whether two measurements may be compared quantitatively, with all reasons."""
    reasons = []
    if a.value_status != "measured" or b.value_status != "measured":
        reasons.append(Reason.NOT_MEASURED)
    if a.detector != b.detector:
        reasons.append(Reason.DIFFERENT_DETECTOR)
    if a.calibration != b.calibration:
        reasons.append(Reason.DIFFERENT_CALIBRATION)
    if a.flux_unit != b.flux_unit:
        reasons.append(Reason.DIFFERENT_UNIT)
    if a.method != b.method:
        reasons.append(Reason.DIFFERENT_METHOD)
    if a.aperture_radius_pix != b.aperture_radius_pix:
        reasons.append(Reason.DIFFERENT_APERTURE)
    if a.epsf_corrected != b.epsf_corrected:
        reasons.append(Reason.DIFFERENT_EPSF_CORRECTION)

    overlap = width = offset = None
    ia, ib = a.interval_um, b.interval_um
    local = a.wavelength_source == b.wavelength_source == "local_response"
    if not local or ia is None or ib is None:
        reasons.append(Reason.WAVELENGTH_NOT_LOCAL)
    if ia is not None and ib is not None:
        narrower = min(a.bandwidth_um, b.bandwidth_um)
        overlap = max(0.0, min(ia[1], ib[1]) - max(ia[0], ib[0])) / narrower
        width = abs(a.bandwidth_um - b.bandwidth_um) / narrower
        offset = abs(a.wavelength_um - b.wavelength_um) / ((a.wavelength_um + b.wavelength_um) / 2)
        if overlap < MIN_OVERLAP_FRACTION:
            reasons.append(Reason.INSUFFICIENT_OVERLAP)
        if width > MAX_BANDWIDTH_DIFFERENCE:
            reasons.append(Reason.BANDWIDTH_MISMATCH)
    return Compatibility(tuple(reasons), overlap, width, offset)


@dataclass(frozen=True)
class PairComparison:
    first: SpectralMeasurement
    second: SpectralMeasurement
    compatibility: Compatibility
    # quantitative results exist only for a compatible pair (else None)
    difference: float | None  # second - first, in the shared flux unit
    difference_uncertainty: float | None  # independent errors in quadrature
    significance: float | None  # difference / its uncertainty


def compare(first: SpectralMeasurement, second: SpectralMeasurement) -> PairComparison:
    """Compare two measurements, or say why they may not be compared."""
    result = compatibility(first, second)
    if not result.compatible:
        return PairComparison(first, second, result, None, None, None)
    difference = second.flux - first.flux
    if first.flux_uncertainty is None or second.flux_uncertainty is None:
        return PairComparison(first, second, result, difference, None, None)
    sigma = float(np.hypot(first.flux_uncertainty, second.flux_uncertainty))
    return PairComparison(first, second, result, difference, sigma, difference / sigma)


@dataclass(frozen=True)
class SpectralComparison:
    pairs: tuple[PairComparison, ...]  # compatible matches, by wavelength
    unmatched_first: tuple[SpectralMeasurement, ...]  # still valid as a separate spectrum
    unmatched_second: tuple[SpectralMeasurement, ...]
    matched_support_um: tuple[tuple[float, float], ...]  # where both spectra are comparable


def _by_wavelength(m: SpectralMeasurement) -> tuple:
    return (m.wavelength_um is None, m.wavelength_um or 0.0, m.archive_id)


def compare_spectra(
    first: Sequence[SpectralMeasurement], second: Sequence[SpectralMeasurement]
) -> SpectralComparison:
    """Match two spectra sample by sample and compare only compatible matches.

    Each sample is used at most once. Pairs are taken in order of decreasing
    overlap, so a sample is matched with its closest compatible partner.
    Samples with no compatible partner are listed, never dropped or
    interpolated, and the matched support is the merged intersection of the
    matched bandpasses.
    """
    candidates = []
    for i, a in enumerate(first):
        for j, b in enumerate(second):
            result = compatibility(a, b)
            if result.compatible:
                candidates.append((-result.overlap_fraction, a.archive_id, b.archive_id, i, j))
    used_first: set[int] = set()
    used_second: set[int] = set()
    pairs = []
    for *_, i, j in sorted(candidates):
        if i in used_first or j in used_second:
            continue
        used_first.add(i)
        used_second.add(j)
        pairs.append(compare(first[i], second[j]))
    pairs.sort(key=lambda p: (_by_wavelength(p.first), _by_wavelength(p.second)))

    support: list[list[float]] = []
    for lo, hi in sorted(
        (max(p.first.interval_um[0], p.second.interval_um[0]),
         min(p.first.interval_um[1], p.second.interval_um[1]))
        for p in pairs
    ):  # fmt: skip
        if support and lo <= support[-1][1]:
            support[-1][1] = max(support[-1][1], hi)
        else:
            support.append([lo, hi])
    return SpectralComparison(
        tuple(pairs),
        tuple(sorted((m for k, m in enumerate(first) if k not in used_first), key=_by_wavelength)),
        tuple(
            sorted((m for k, m in enumerate(second) if k not in used_second), key=_by_wavelength)
        ),
        tuple((lo, hi) for lo, hi in support),
    )
