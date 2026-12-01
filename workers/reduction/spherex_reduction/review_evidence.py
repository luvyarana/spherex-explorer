"""Evidence packet for reviewing one candidate track (tracker task A14).

A reviewer deciding whether a Task 21 track is a real moving object needs to
see, for each epoch, what was found and what was expected:

* **Members** are traced to their input: archive ID, image plane and pixel
  centroid, with the sky position and its covariance, the flux, and the
  chi-square of the offset from the fitted track (``match_score``). The
  packet also gives the position the fit predicts at that time and the
  east/north residual in arcsec.
* **Alternatives** are the other detections that fell inside the
  association gate at an epoch (A13 ``competing_detections``). Each is shown
  with its own pixel and sky position and its chi-square against the
  prediction, so the reviewer can see how close the choice was.
* **Missing epochs** get the predicted position and its uncertainty, so the
  reviewer can look where the object should have been.
* **Flags** are A13's track-quality flags plus the review flags of this
  module.

The packet never changes the track: its member keys are the track's.
Rates are arcsec per hour, offsets arcsec, fluxes microjansky.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass

import numpy as np
from astropy.time import Time

from .association import (
    GATE_CHI2,
    RateWindow,
    TangentPlane,
    TrackCandidate,
    chi_square,
    fit_constant_velocity,
)
from .epoch_detections import ARCSEC_PER_RAD, EpochDetection
from .track_quality import assess_track

FORMAT_VERSION = "1.0"


@dataclass(frozen=True)
class SkyPrediction:
    ra_deg: float
    dec_deg: float
    covariance_arcsec2: tuple[tuple[float, float], tuple[float, float]]  # east, north


@dataclass(frozen=True)
class DetectionEvidence:
    key: str
    archive_id: str
    plane_selector: str
    observation_time_utc: str
    x_pixel: float
    y_pixel: float
    ra_deg: float
    dec_deg: float
    sigma_ra_arcsec: float  # east, includes cos(dec)
    sigma_dec_arcsec: float
    ra_dec_corr: float
    flux_ujy: float
    flux_uncertainty_ujy: float
    predicted: SkyPrediction  # where the fitted track puts the object at this time
    residual_east_arcsec: float
    residual_north_arcsec: float
    chi2: float  # members: match_score; alternatives: against the prediction


@dataclass(frozen=True)
class MissingEpoch:
    archive_id: str
    observation_time_utc: str | None  # None when the epoch's time was not supplied
    predicted: SkyPrediction | None


@dataclass(frozen=True)
class ReviewPacket:
    format_version: str
    track_keys: tuple[str, ...]  # member detection keys, time order
    rate_arcsec_per_hour: float
    position_angle_deg: float
    chi2: float
    dof: int
    flags: tuple[str, ...]
    members: tuple[DetectionEvidence, ...]
    alternatives: tuple[tuple[str, tuple[DetectionEvidence, ...]], ...]  # by epoch
    unresolved_alternatives: tuple[str, ...]  # keys whose detections were not supplied
    missing_epochs: tuple[MissingEpoch, ...]

    def to_dict(self) -> dict:
        """JSON-ready form (tuples become lists)."""
        return asdict(self)


def _utc(t: Time) -> str:
    return t.utc.isot + "Z"


class _Fit:
    """The track's constant-velocity fit, with predictions in the sky."""

    def __init__(self, track: TrackCandidate) -> None:
        detections = [m.detection for m in track.members]
        self.origin = detections[0]
        self.plane = TangentPlane(self.origin.ra_deg, self.origin.dec_deg)
        self.p0, self.v, self.cov = fit_constant_velocity(self.plane, detections, self.origin)

    def predict(self, t: Time) -> tuple[np.ndarray, np.ndarray]:
        hours = (t - self.origin.observation_time).to_value("hour")
        a = np.array([[1, 0, hours, 0], [0, 1, 0, hours]], dtype=float)
        return a @ np.concatenate([self.p0, self.v]), a @ self.cov @ a.T

    def to_sky(self, xy: np.ndarray, cov: np.ndarray) -> SkyPrediction:
        v = self.plane.centre + (xy[0] * self.plane.east + xy[1] * self.plane.north) / (
            ARCSEC_PER_RAD
        )
        v = v / np.linalg.norm(v)
        ra = float(np.degrees(np.arctan2(v[1], v[0])) % 360.0)
        dec = float(np.degrees(np.arcsin(np.clip(v[2], -1.0, 1.0))))
        return SkyPrediction(ra, dec, tuple(tuple(float(c) for c in row) for row in cov))

    def evidence(self, d: EpochDetection, chi2: float | None = None) -> DetectionEvidence:
        predicted, predicted_cov = self.predict(d.observation_time)
        residual = self.plane.xy(d) - predicted
        if chi2 is None:  # an alternative: its offset from the prediction
            chi2 = chi_square(residual, d.sky_covariance_arcsec2 + predicted_cov)
        return DetectionEvidence(
            key=d.key,
            archive_id=d.archive_id,
            plane_selector=d.plane_selector,
            observation_time_utc=_utc(d.observation_time),
            x_pixel=d.x_pixel,
            y_pixel=d.y_pixel,
            ra_deg=d.ra_deg,
            dec_deg=d.dec_deg,
            sigma_ra_arcsec=d.sigma_ra_arcsec,
            sigma_dec_arcsec=d.sigma_dec_arcsec,
            ra_dec_corr=d.ra_dec_corr,
            flux_ujy=d.flux_ujy,
            flux_uncertainty_ujy=d.flux_uncertainty_ujy,
            predicted=self.to_sky(predicted, predicted_cov),
            residual_east_arcsec=float(residual[0]),
            residual_north_arcsec=float(residual[1]),
            chi2=float(chi2),
        )


def build_review_packet(
    track: TrackCandidate,
    *,
    detections: Mapping[str, EpochDetection] | None = None,
    epoch_times: Mapping[str, Time] | None = None,
    rate_window: RateWindow | None = None,
    max_reduced_chi2: float | None = None,
    max_member_chi2: float | None = GATE_CHI2,
) -> ReviewPacket:
    """Package the evidence for one track.

    ``detections`` (key -> detection) resolves alternative keys; any that are
    not supplied are listed as unresolved rather than dropped. ``epoch_times``
    (archive ID -> exposure midpoint) lets missing epochs carry a predicted
    position. The limits are passed to A13's ``assess_track``.
    """
    if len(track.members) < 2:
        raise ValueError("a track has at least two members")
    detections = detections or {}
    epoch_times = epoch_times or {}
    fit = _Fit(track)
    members = tuple(fit.evidence(m.detection, m.match_score) for m in track.members)

    alternatives = []
    unresolved = []
    for epoch, keys in sorted(track.alternatives.items()):
        found = []
        for key in keys:
            if key in detections:
                found.append(fit.evidence(detections[key]))
            else:
                unresolved.append(key)
        if found:
            alternatives.append((epoch, tuple(sorted(found, key=lambda e: (e.chi2, e.key)))))

    missing = []
    for archive_id in track.missing_epochs:
        t = epoch_times.get(archive_id)
        predicted = None if t is None else fit.to_sky(*fit.predict(t))
        missing.append(MissingEpoch(archive_id, None if t is None else _utc(t), predicted))

    quality = assess_track(
        track,
        rate_window=rate_window,
        max_reduced_chi2=max_reduced_chi2,
        max_member_chi2=max_member_chi2,
    )
    return ReviewPacket(
        format_version=FORMAT_VERSION,
        track_keys=tuple(m.detection.key for m in track.members),
        rate_arcsec_per_hour=track.rate_arcsec_per_hour,
        position_angle_deg=track.position_angle_deg,
        chi2=track.chi2,
        dof=track.dof,
        flags=tuple(str(f) for f in quality.flags),
        members=members,
        alternatives=tuple(alternatives),
        unresolved_alternatives=tuple(unresolved),
        missing_epochs=tuple(missing),
    )
