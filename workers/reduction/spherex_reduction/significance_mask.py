"""Significance mask with a versioned threshold (tracker task 17).

Input: a difference whose variance qualified on blank sky (task 16). Task 16
checks the median and a robust spread of Z, which ignore rare outliers; a
detection threshold lives in the tails, so before any mask is made the
blank-sky tails are checked against a Gaussian:

* **Noise-tail policy** (provisional, to agree with Sainy): at |Z| >= 3 and
  |Z| >= 4, the number of blank pixels may be at most ``TAIL_FACTOR`` times
  the Gaussian expectation plus ``TAIL_SLACK``. Heavier tails (cosmic rays,
  bad pixels, an underestimated variance in the wings) refuse the mask.
* **Threshold.** Pixels with Z >= ``THRESHOLD_SIGMA`` form the positive mask
  (brightened: D = B - kA - c is positive) and Z <= -``THRESHOLD_SIGMA`` the
  negative mask (faded). The threshold carries ``THRESHOLD_VERSION`` so every
  mask can be traced to the rule that made it.

Grouping masked pixels into candidates is task 18 (residual mode).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.stats import norm

from .difference_noise import QualifiedDifference, SignificanceRefused

THRESHOLD_VERSION = "t17-v1"
THRESHOLD_SIGMA = 5.0
TAIL_LEVELS = (3.0, 4.0)
TAIL_FACTOR = 2.0
TAIL_SLACK = 10


@dataclass(frozen=True)
class TailCheck:
    level: float  # |Z| at or above
    observed: int  # blank pixels beyond it
    expected: float  # Gaussian expectation for the same number of pixels
    allowed: float

    @property
    def passed(self) -> bool:
        return self.observed <= self.allowed


@dataclass(frozen=True)
class SignificanceMask:
    positive: np.ndarray  # Z >= threshold: brightened
    negative: np.ndarray  # Z <= -threshold: faded
    threshold_sigma: float
    threshold_version: str
    tails: tuple[TailCheck, ...]
    limits: dict = field(
        default_factory=lambda: {
            "threshold_sigma": THRESHOLD_SIGMA,
            "tail_levels": list(TAIL_LEVELS),
            "tail_factor": TAIL_FACTOR,
            "tail_slack": TAIL_SLACK,
        }
    )


def tail_checks(qd: QualifiedDifference) -> tuple[TailCheck, ...]:
    """Blank-sky counts beyond each tail level against a Gaussian."""
    z = np.abs(qd.difference.science[qd.blank] / np.sqrt(qd.variance[qd.blank]))
    checks = []
    for level in TAIL_LEVELS:
        expected = z.size * 2 * norm.sf(level)
        checks.append(TailCheck(level, int((z >= level).sum()), expected,
                                TAIL_FACTOR * expected + TAIL_SLACK))  # fmt: skip
    return tuple(checks)


def significance_mask(qd: QualifiedDifference) -> SignificanceMask:
    """Positive and negative masks at the versioned threshold, or SignificanceRefused."""
    z = qd.significance()  # refuses unless task 16 qualified the variance
    tails = tail_checks(qd)
    failed = [t for t in tails if not t.passed]
    if failed:
        raise SignificanceRefused(f"noise:tail_too_heavy_at_{failed[0].level:g}_sigma")
    with np.errstate(invalid="ignore"):
        positive = np.nan_to_num(z, nan=0.0) >= THRESHOLD_SIGMA
        negative = np.nan_to_num(z, nan=0.0) <= -THRESHOLD_SIGMA
    return SignificanceMask(positive, negative, THRESHOLD_SIGMA, THRESHOLD_VERSION, tails)
