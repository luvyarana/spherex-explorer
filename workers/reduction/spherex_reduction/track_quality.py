"""Review evidence for provisional and ambiguous Task 21 tracks."""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

from .association import RateWindow, TrackCandidate


class TrackQualityFlag(StrEnum):
    OUTSIDE_RATE_WINDOW = "outside_rate_window"
    POOR_FIT = "poor_fit"
    MEMBER_OUTLIERS = "member_outliers"
    PROVISIONAL = "provisional"
    MISSING_EPOCHS = "missing_epochs"
    COMPETING_DETECTIONS = "competing_detections"
    LOW_SEED_SIGNIFICANCE = "low_seed_significance"  # no member pair clears the floor by 4 sigma


def quality_mask(flags: Iterable[TrackQualityFlag]) -> int:
    """The ``candidate_track.quality_flags`` bitmask: bit i is the i-th flag above."""
    order = list(TrackQualityFlag)
    return sum(1 << order.index(flag) for flag in set(flags))


@dataclass(frozen=True)
class MemberDiagnostic:
    detection_key: str
    archive_id: str
    match_score: float


@dataclass(frozen=True)
class TrackQuality:
    flags: tuple[TrackQualityFlag, ...]
    missing_epochs: tuple[str, ...]
    alternatives: tuple[tuple[str, tuple[str, ...]], ...]
    member_outliers: tuple[MemberDiagnostic, ...]


def assess_track(
    track: TrackCandidate,
    *,
    rate_window: RateWindow | None = None,
    max_reduced_chi2: float | None = None,
    max_member_chi2: float | None = None,
) -> TrackQuality:
    """Summarize evidence without changing the chosen track membership."""
    if max_reduced_chi2 is not None and (not isfinite(max_reduced_chi2) or max_reduced_chi2 <= 0):
        raise ValueError("Maximum reduced chi-square must be finite and positive.")
    if max_member_chi2 is not None and (not isfinite(max_member_chi2) or max_member_chi2 <= 0):
        raise ValueError("Maximum member chi-square must be finite and positive.")
    flags = []
    if rate_window is not None and not rate_window.allows(track.rate_arcsec_per_hour):
        flags.append(TrackQualityFlag.OUTSIDE_RATE_WINDOW)
    if max_reduced_chi2 is not None and track.dof > 0:
        if not isfinite(track.chi2) or track.chi2 / track.dof > max_reduced_chi2:
            flags.append(TrackQualityFlag.POOR_FIT)
    alternatives = tuple(
        sorted((epoch, keys) for epoch, keys in track.alternatives.items() if keys)
    )
    if track.dof <= 0:
        flags.append(TrackQualityFlag.PROVISIONAL)
    if track.missing_epochs:
        flags.append(TrackQualityFlag.MISSING_EPOCHS)
    if alternatives:
        flags.append(TrackQualityFlag.COMPETING_DETECTIONS)
    if not track.high_confidence:
        flags.append(TrackQualityFlag.LOW_SEED_SIGNIFICANCE)
    outliers = ()
    if max_member_chi2 is not None and track.dof > 0:
        outliers = tuple(
            MemberDiagnostic(member.detection.key, member.detection.archive_id, member.match_score)
            for member in track.members
            if not isfinite(member.match_score) or member.match_score > max_member_chi2
        )
        if outliers:
            flags.append(TrackQualityFlag.MEMBER_OUTLIERS)
    return TrackQuality(tuple(flags), track.missing_epochs, alternatives, outliers)
