"""Group fixed-source epoch measurements by explicitly comparable passband."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from astropy.time import Time


class LightCurveStatus(StrEnum):
    MEASURED = "measured"
    UPPER_LIMIT = "upper_limit"
    MASKED = "masked"
    NO_COVERAGE = "no_coverage"


@dataclass(frozen=True)
class LightCurvePoint:
    archive_id: str
    plane_selector: str
    observation_time: Time
    passband_key: str | None
    status: LightCurveStatus
    flux_ujy: float | None = None
    flux_uncertainty_ujy: float | None = None
    upper_limit_ujy: float | None = None
    limit_sigma: float | None = None
    flux_method: str | None = None


@dataclass(frozen=True)
class LightCurve:
    passbands: dict[str, tuple[LightCurvePoint, ...]]
    unassigned: tuple[LightCurvePoint, ...]


def assemble_light_curve(points: Iterable[LightCurvePoint]) -> LightCurve:
    """Assemble one source's points, grouping only equal known passband keys.

    Keep masked and uncovered epochs in time order. Missing passband metadata
    leaves a point unassigned, so it cannot be mistaken for a comparable sample.
    """
    groups = defaultdict(list)
    unassigned = []
    for point in sorted(points, key=lambda p: (p.observation_time, p.archive_id, p.plane_selector)):
        if point.passband_key:
            groups[point.passband_key].append(point)
        else:
            unassigned.append(point)
    return LightCurve(
        {key: tuple(value) for key, value in sorted(groups.items())}, tuple(unassigned)
    )
