"""The run manifest: what a comparison job read, decided and produced (A25).

It is stored as JSON next to the job's other files and recorded as a
``run_manifest`` artifact with its SHA-256, so every detection and track can
be traced to input hashes, parameters and code.
"""

import json
import os
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from . import __version__
from .association import RateWindow
from .comparison import DETECTION_SNR, MAX_SOURCE_PAIRS, MAX_SPAN_HOURS, ComparisonResult
from .epoch_detections import ASTROMETRIC_FLOOR_ARCSEC
from .suitability import Capability

MANIFEST_VERSION = 1


def comparison_manifest(
    result: ComparisonResult,
    *,
    job_id: UUID,
    execution_signature: str | None,
    request: Mapping[str, Any],
) -> dict[str, Any]:
    rates = RateWindow()
    reasons = sorted(
        {
            str(reason)
            for pair in result.suitability
            for decision in pair.decisions
            if decision.capability is Capability.DIFFERENCE
            for reason in decision.reasons
        }
    )
    return {
        "manifest_version": MANIFEST_VERSION,
        "job_id": str(job_id),
        "execution_signature": execution_signature,
        "pipeline_version": __version__,
        "git_sha": os.environ.get("SPHEREX_GIT_SHA"),  # null when the build does not set it
        "request": dict(request),
        "parameters": {
            "detection_snr": DETECTION_SNR,
            "max_span_hours": MAX_SPAN_HOURS,
            "max_source_pairs": MAX_SOURCE_PAIRS,
            "min_rate_arcsec_per_hour": rates.min_arcsec_per_hour,
            "max_rate_arcsec_per_hour": rates.max_arcsec_per_hour,
            "astrometric_floor_arcsec": ASTROMETRIC_FLOOR_ARCSEC,
        },
        "inputs": [
            {"order": order, "archive_id": item.archive_id, "sha256": item.sha256}
            for order, item in enumerate(result.inputs, start=1)
        ],
        "suitability": [decision.to_dict() for decision in result.suitability],
        "mode": "direct_tracking",
        "difference_refused_by": reasons,
        "epochs": [
            {
                "archive_id": epoch.archive_id,
                "peaks": epoch.peaks,
                "detections": [d.key for d in epoch.detections],
            }
            for epoch in result.epochs
        ],
        "stationary_pairs": result.stationary_pairs,
        "tracks": [
            {
                "members": [m.detection.key for m in track.candidate.members],
                "east_arcsec_per_hour": track.motion.east_arcsec_per_hour,
                "north_arcsec_per_hour": track.motion.north_arcsec_per_hour,
                "chi2": track.motion.chi2,
                "dof": track.motion.dof,
                "flags": [str(flag) for flag in track.quality.flags],
                "missing_epochs": list(track.candidate.missing_epochs),
                "alternatives": {k: list(v) for k, v in track.candidate.alternatives.items()},
            }
            for track in result.tracks
        ],
    }


def manifest_bytes(manifest: Mapping[str, Any]) -> bytes:
    """The stored form: the same manifest always gives the same bytes."""
    return (json.dumps(manifest, sort_keys=True, indent=1, allow_nan=False) + "\n").encode()
