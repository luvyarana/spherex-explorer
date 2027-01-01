"""The run manifest: what a science job read, decided and produced (A25).

It is stored as JSON next to the job's other files and recorded as a
``run_manifest`` artifact with its SHA-256, so every detection, track and
measurement can be traced to input hashes, parameters and code.
"""

import json
import os
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from . import __version__
from .association import RateWindow
from .comparison import (
    DETECTION_SNR,
    MAX_SOURCE_PAIRS,
    MAX_SPAN_HOURS,
    ComparisonResult,
    JobInput,
)
from .difference import SIGN_CONVENTION
from .difference_mode import LINK_RADIUS_ARCSEC, PairDifference
from .epoch_detections import ASTROMETRIC_FLOOR_ARCSEC
from .measurement import MAX_POSITION_SIGMA_PIX, MeasurementResult
from .photometry import ApertureMeasurement
from .significance_mask import THRESHOLD_SIGMA, THRESHOLD_VERSION

MANIFEST_VERSION = 2  # 2: `differences`, one entry per target


def _header(
    job_id: UUID, execution_signature: str | None, request: Mapping[str, Any]
) -> dict[str, Any]:
    return {
        "manifest_version": MANIFEST_VERSION,
        "job_id": str(job_id),
        "execution_signature": execution_signature,
        "pipeline_version": __version__,
        "git_sha": os.environ.get("SPHEREX_GIT_SHA") or None,  # null when the build does not set it
        "request": dict(request),
    }


def _files(inputs: Sequence[JobInput]) -> list[dict[str, Any]]:
    return [
        {"order": order, "archive_id": item.archive_id, "sha256": item.sha256}
        for order, item in enumerate(inputs, start=1)
    ]


def comparison_manifest(
    result: ComparisonResult,
    differences: Sequence[PairDifference],
    *,
    job_id: UUID,
    execution_signature: str | None,
    request: Mapping[str, Any],
) -> dict[str, Any]:
    rates = RateWindow()
    return {
        **_header(job_id, execution_signature, request),
        "parameters": {
            "detection_snr": DETECTION_SNR,
            "max_span_hours": MAX_SPAN_HOURS,
            "max_source_pairs": MAX_SOURCE_PAIRS,
            "min_rate_arcsec_per_hour": rates.min_arcsec_per_hour,
            "max_rate_arcsec_per_hour": rates.max_arcsec_per_hour,
            "astrometric_floor_arcsec": ASTROMETRIC_FLOOR_ARCSEC,
            "difference_threshold_sigma": THRESHOLD_SIGMA,
            "difference_threshold_version": THRESHOLD_VERSION,
            "difference_sign": SIGN_CONVENTION,
            "residual_link_radius_arcsec": LINK_RADIUS_ARCSEC,
        },
        "inputs": _files(result.inputs),
        "suitability": [decision.to_dict() for decision in result.suitability],
        # Direct tracking always runs; "difference" says a target passed every gate too.
        "mode": "difference"
        if any(pair.refused_by is None for pair in differences)
        else "direct_tracking",
        "differences": [
            {
                "archive_ids": list(pair.archive_ids),
                "refused_by": pair.refused_by,
                "gates": dict(pair.gates),
                "fits_sha256": pair.sha256,
                "residuals": [
                    {
                        "x_pixel": item.residual.x,
                        "y_pixel": item.residual.y,
                        "ra_deg": item.ra_deg,
                        "dec_deg": item.dec_deg,
                        "peak_z": item.residual.peak_z,
                        "npix": item.residual.npix,
                        "flags": [flag.name.lower() for flag in item.residual.flags],
                        "detections": list(item.detection_keys),
                    }
                    for item in pair.residuals
                ],
            }
            for pair in differences
        ],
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


def measurement_manifest(
    result: MeasurementResult,
    *,
    job_id: UUID,
    execution_signature: str | None,
    request: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        **_header(job_id, execution_signature, request),
        "parameters": {
            "sky_annulus_pix": list(result.annulus),
            "max_span_hours": MAX_SPAN_HOURS,
            "max_position_sigma_pix": MAX_POSITION_SIGMA_PIX,
        },
        "inputs": _files(result.inputs),
        # The detections a followed track was refitted from; empty for a fixed position.
        "track_members": [
            {
                "archive_id": member.file.archive_id,
                "sha256": member.file.sha256,
                "ra_deg": member.detection["ra_deg"],
                "dec_deg": member.detection["dec_deg"],
            }
            for member in result.members
        ],
        "measurements": [
            {
                "archive_id": epoch.archive_id,
                "ra_deg": epoch.ra_deg,
                "dec_deg": epoch.dec_deg,
                "status": epoch.status,
                "pixel_flags": epoch.pixel_flags,
                "aperture": None if epoch.aperture is None else _aperture(epoch.aperture),
            }
            for epoch in result.epochs
        ],
    }


def _aperture(value: ApertureMeasurement) -> dict[str, Any]:
    return {
        "flux_ujy": value.flux_ujy,
        "flux_uncertainty_ujy": value.independent_pixel_uncertainty_ujy,
        "background": value.background.value,
        "background_unit": str(value.background.unit),
        "aperture_pixels": value.aperture_pixels,
        "sky_pixels": value.sky_pixels,
        "wavelength_um": value.wavelength_um,
        "bandwidth_um": value.bandwidth_um,
        "wavelength_provenance": value.wavelength_provenance,
        # The aperture sum is what the database stores; this is the total-flux estimate.
        "epsf_throughput": value.epsf_throughput,
        "epsf_corrected_flux_ujy": value.corrected_flux_ujy,
        "epsf_corrected_uncertainty_ujy": value.corrected_independent_pixel_uncertainty_ujy,
    }


def manifest_bytes(manifest: Mapping[str, Any]) -> bytes:
    """The stored form: the same manifest always gives the same bytes."""
    return (json.dumps(manifest, sort_keys=True, indent=1, allow_nan=False) + "\n").encode()
