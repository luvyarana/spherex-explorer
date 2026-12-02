"""Image subtraction: D = B - kA - c on matched inputs (tracker task 15).

The difference is formed only when every earlier check has agreed:

1. **A1 suitability** allows differencing (same detector and calibration,
   matching passbands, enough usable shared sky);
2. **A11 alignment** gate is open (held-out stars within the residual limit);
3. **Task 14 matching** gate is open (PSF, background and flux scale
   validated on held-out stars and stationary injections).

Each is a required argument, so subtraction cannot run without them; a
closed gate raises ``SubtractionRefused`` with that gate's reason code.

**Sign.** D is the target (later image) minus the scaled reference, so a
source that brightened is positive and one that faded is negative.

**Uncertainty.** Both matched inputs must carry variance ("verified input
uncertainty"). The difference keeps them, with k and its uncertainty, for
Task 16, which propagates the difference variance and qualifies it on blank
sky before any significance is released. Task 15 releases no significance.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .alignment import AlignedImage, Grid
from .psf_matching import MatchResult
from .residual_alignment import GateDecision
from .suitability import Capability, SuitabilityDecision

SIGN_CONVENTION = "target minus scaled reference: brightening is positive"


class SubtractionRefused(RuntimeError):
    """A gate before subtraction is closed; ``reason`` says which and why."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class DifferenceImage:
    science: np.ndarray  # D = B - kA - c, NaN where either input is masked
    valid: np.ndarray
    scale: float  # k
    scale_uncertainty: float
    background_offset: float  # c
    grid_id: str
    archive_ids: tuple[str, str]  # (reference, target)
    sign_convention: str
    reference: AlignedImage  # matched inputs, with variance, for Task 16
    target: AlignedImage
    match: dict  # Task 14 diagnostics: kernel, scale, residuals, limits
    alignment: dict  # A11 diagnostics

    @property
    def coverage_fraction(self) -> float:
        return float(self.valid.mean())


def subtract(
    grid: Grid,
    suitability: SuitabilityDecision,
    alignment: GateDecision,
    match: MatchResult,
) -> DifferenceImage:
    """Form B - kA - c, or raise ``SubtractionRefused`` naming the closed gate."""
    if not suitability.allowed(Capability.DIFFERENCE):
        raise SubtractionRefused(f"suitability:{suitability.fallback_reason}")
    if not alignment.open:
        raise SubtractionRefused(f"alignment:{alignment.reason}")
    if not match.open or match.reference is None or match.target is None:
        raise SubtractionRefused(f"psf_match:{match.reason}")
    a, b = match.reference, match.target
    if a.variance is None or b.variance is None:
        raise SubtractionRefused("input_uncertainty:missing_variance")
    if a.science.shape != grid.shape or b.science.shape != grid.shape:
        raise ValueError("matched images are not on the given grid")

    valid = a.valid & b.valid & np.isfinite(a.science) & np.isfinite(b.science)
    valid &= np.isfinite(a.variance) & np.isfinite(b.variance)
    k, c = match.scale, match.background_offset
    science = np.where(valid, b.science - k * a.science - c, np.nan)
    return DifferenceImage(
        science=science,
        valid=valid,
        scale=k,
        scale_uncertainty=match.scale_uncertainty,
        background_offset=c,
        grid_id=grid.grid_id,
        archive_ids=suitability.archive_ids,
        sign_convention=SIGN_CONVENTION,
        reference=a,
        target=b,
        match=match.diagnostics(),
        alignment={k_: v for k_, v in alignment.diagnostics().items() if k_ != "stars"},
    )
