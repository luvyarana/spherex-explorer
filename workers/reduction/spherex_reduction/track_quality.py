"""Review evidence for provisional and ambiguous Task 21 tracks."""

from dataclasses import dataclass
from enum import StrEnum

from .association import TrackCandidate


class TrackQualityFlag(StrEnum):
    PROVISIONAL = "provisional"
    MISSING_EPOCHS = "missing_epochs"
    COMPETING_DETECTIONS = "competing_detections"


@dataclass(frozen=True)
class TrackQuality:
    flags: tuple[TrackQualityFlag, ...]
    missing_epochs: tuple[str, ...]
    alternatives: tuple[tuple[str, tuple[str, ...]], ...]


def assess_track(track: TrackCandidate) -> TrackQuality:
    """Summarize evidence without changing the chosen track membership."""
    flags = []
    alternatives = tuple(
        sorted((epoch, keys) for epoch, keys in track.alternatives.items() if keys)
    )
    if track.dof <= 0:
        flags.append(TrackQualityFlag.PROVISIONAL)
    if track.missing_epochs:
        flags.append(TrackQualityFlag.MISSING_EPOCHS)
    if alternatives:
        flags.append(TrackQualityFlag.COMPETING_DETECTIONS)
    return TrackQuality(tuple(flags), track.missing_epochs, alternatives)
