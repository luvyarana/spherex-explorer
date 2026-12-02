"""Epoch detection records (tracker task A12).

An epoch detection is one source measured on one image (observation, plane)
at one time. This module builds those records and the links that hang off
them, matching the v2/v2.1 schema:

* **Identity.** ``EpochDetection.key`` depends only on the product
  (``archive_id``), the plane and the native pixel centroid, never on RA/Dec.
  A detection near RA 0/360 or a pole therefore keeps one identity however its
  sky position is written.
* **Sky covariance.** The pixel covariance is mapped to the sky through the
  local WCS Jacobian, in the tangent frame at the detection: east (sigma_ra,
  which includes cos dec) and north (sigma_dec), plus their correlation. These
  are the ``detection`` columns ``sigma_ra_arcsec``, ``sigma_dec_arcsec`` and
  ``ra_dec_corr``. The frame is built from unit vectors, so it is the same on
  both sides of RA 0. Exactly at a pole, where east is undefined, east is taken
  as its limit along the RA = 0 meridian (towards RA = 90 deg).
* **Astrometric floor.** A fitted centroid's formal error ignores PSF-model
  and pixel-phase systematics. ``ASTROMETRIC_FLOOR_ARCSEC`` is added in
  quadrature on each sky axis; ``pixel_covariance`` keeps the fitted value.
* **Residual evidence** (difference-image peaks) links to detections only
  through its processing artifact, and only to detections of the same job: the
  rule the database enforces with composite keys (PR #2).
* **Track membership** uses epoch detections, never residuals, and at most one
  detection per observation (the v2.1 track rule).
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np
from astropy.time import Time
from astropy.wcs import WCS

from .footprint import ra_dec, unit_vectors

ARCSEC_PER_RAD = np.degrees(1.0) * 3600.0
RESIDUAL_ARTIFACT_TYPES = ("difference_fits", "significance_fits")
_STEP_PIX = 0.5  # finite-difference step for the Jacobian


def east_north_frame(v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Unit vectors pointing east and north at unit vector ``v``."""
    east = np.array([-v[1], v[0], 0.0])
    norm = np.linalg.norm(east)
    if norm < 1e-12:  # at a pole: the limit of east along RA = 0, i.e. towards RA = 90
        east = np.array([0.0, 1.0, 0.0])
    else:
        east /= norm
    north = np.cross(v, east)
    return east, north


def sky_jacobian(wcs: WCS, x: float, y: float) -> tuple[float, float, np.ndarray]:
    """RA, Dec (deg) of pixel (x, y) and d(east, north)/d(x, y) in radians per pixel."""
    xs = np.array([x, x + _STEP_PIX, x - _STEP_PIX, x, x])
    ys = np.array([y, y, y, y + _STEP_PIX, y - _STEP_PIX])
    ra, dec = wcs.all_pix2world(xs, ys, 0)
    v = unit_vectors(ra, dec)
    centre = v[0]
    east, north = east_north_frame(centre)

    def tangent(p):  # gnomonic coordinates (east, north) of p around the centre
        w = p @ centre
        return np.array([p @ east, p @ north]) / w

    jac = np.column_stack(
        [
            (tangent(v[1]) - tangent(v[2])) / (2 * _STEP_PIX),
            (tangent(v[3]) - tangent(v[4])) / (2 * _STEP_PIX),
        ]
    )
    sky_ra, sky_dec = ra_dec(centre)
    return float(sky_ra), float(sky_dec), jac


@dataclass(frozen=True)
class EpochDetection:
    archive_id: str
    plane_selector: str
    x_pixel: float
    y_pixel: float
    pixel_covariance: tuple[float, float, float]  # (var_x, cov_xy, var_y), pixels^2
    observation_time: Time  # UTC exposure midpoint
    ra_deg: float
    dec_deg: float
    sigma_ra_arcsec: float  # east, includes cos(dec)
    sigma_dec_arcsec: float  # north
    ra_dec_corr: float
    flux_ujy: float
    flux_uncertainty_ujy: float
    # spacecraft position (km, geocentric ICRS) at the exposure midpoint, for parallax;
    # None when unknown. Not part of the identity or the stored record.
    observer_km: tuple[float, float, float] | None = None

    @property
    def key(self) -> str:
        """Identity from the product, plane and native centroid only (not RA/Dec)."""
        text = f"{self.archive_id}|{self.plane_selector}|{self.x_pixel:.6f}|{self.y_pixel:.6f}"
        return hashlib.sha256(text.encode()).hexdigest()[:32]

    @property
    def sky_covariance_arcsec2(self) -> np.ndarray:
        se, sn, r = self.sigma_ra_arcsec, self.sigma_dec_arcsec, self.ra_dec_corr
        return np.array([[se * se, r * se * sn], [r * se * sn, sn * sn]])

    @property
    def positional_uncertainty_pix(self) -> float:
        """1-sigma along the worst direction (semi-major axis), for ``detection``."""
        vx, cxy, vy = self.pixel_covariance
        return float(np.sqrt(np.linalg.eigvalsh(np.array([[vx, cxy], [cxy, vy]])).max()))

    def detection_row(self) -> dict:
        """Values for the ``detection`` columns this record fills (fluxes in uJy)."""
        return {
            "plane_selector": self.plane_selector,
            "x_pixel": self.x_pixel,
            "y_pixel": self.y_pixel,
            "flux": self.flux_ujy,
            "flux_uncertainty": self.flux_uncertainty_ujy,
            "positional_uncertainty": self.positional_uncertainty_pix,
            "ra_deg": self.ra_deg,
            "dec_deg": self.dec_deg,
            "sigma_ra_arcsec": self.sigma_ra_arcsec,
            "sigma_dec_arcsec": self.sigma_dec_arcsec,
            "ra_dec_corr": self.ra_dec_corr,
        }


# Measured on DR1 (Ophelia fields): isolated SNR 30-300 stars fitted with the
# ePSF in two exposures scatter well beyond their formal errors (~0.025 arcsec).
# The floor per detection that brings the median chi2 to its expected value is
# D1 0.115, D2 0.142-0.167, D3 0.148-0.169, D4 0.117, D5 0.118-0.124 and
# D6 0.097-0.140 arcsec, so 0.17 covers every detector (generous for D1, D4,
# D5; D3 and D6 rest on 26 and 18 stars). Provisional.
ASTROMETRIC_FLOOR_ARCSEC = 0.17


def epoch_detection(
    wcs: WCS,
    *,
    archive_id: str,
    plane_selector: str,
    x_pixel: float,
    y_pixel: float,
    pixel_covariance: tuple[float, float, float],
    observation_time: Time,
    flux_ujy: float,
    flux_uncertainty_ujy: float,
    floor_arcsec: float = ASTROMETRIC_FLOOR_ARCSEC,
    observer_km: tuple[float, float, float] | None = None,
) -> EpochDetection:
    """Build a record: sky position and covariance from the native centroid.

    ``floor_arcsec`` is added in quadrature to each sky axis (0 keeps the
    propagated pixel covariance alone).
    """
    vx, cxy, vy = pixel_covariance
    cov_pix = np.array([[vx, cxy], [cxy, vy]], dtype=float)
    if not np.all(np.isfinite(cov_pix)) or np.any(np.linalg.eigvalsh(cov_pix) < 0):
        raise ValueError("pixel covariance must be finite and positive semi-definite")
    if not (np.isfinite(flux_uncertainty_ujy) and flux_uncertainty_ujy > 0):
        raise ValueError("flux uncertainty must be positive")
    ra, dec, jac = sky_jacobian(wcs, x_pixel, y_pixel)
    if not (np.isfinite(floor_arcsec) and floor_arcsec >= 0):
        raise ValueError("astrometric floor must be finite and non-negative")
    cov_sky = jac @ cov_pix @ jac.T * ARCSEC_PER_RAD**2 + floor_arcsec**2 * np.eye(2)
    se, sn = np.sqrt(np.diag(cov_sky))
    corr = float(cov_sky[0, 1] / (se * sn)) if se > 0 and sn > 0 else 0.0
    return EpochDetection(
        archive_id=archive_id,
        plane_selector=plane_selector,
        x_pixel=float(x_pixel),
        y_pixel=float(y_pixel),
        pixel_covariance=(float(vx), float(cxy), float(vy)),
        observation_time=observation_time.utc,
        ra_deg=ra,
        dec_deg=dec,
        sigma_ra_arcsec=float(se),
        sigma_dec_arcsec=float(sn),
        ra_dec_corr=float(np.clip(corr, -1.0, 1.0)),
        flux_ujy=float(flux_ujy),
        flux_uncertainty_ujy=float(flux_uncertainty_ujy),
        observer_km=None if observer_km is None else tuple(float(c) for c in observer_km),
    )


def sky_separation_arcsec(a: EpochDetection, b: EpochDetection) -> float:
    """Angle between two detections, correct across RA 0 and at the poles."""
    va = unit_vectors(a.ra_deg, a.dec_deg)
    vb = unit_vectors(b.ra_deg, b.dec_deg)
    return float(np.arctan2(np.linalg.norm(np.cross(va, vb)), va @ vb) * ARCSEC_PER_RAD)


# --- residual evidence ---------------------------------------------------------------


@dataclass(frozen=True)
class ResidualEvidence:
    """A peak in a difference or significance image of one comparison job."""

    artifact_id: int
    job_id: int
    artifact_type: str
    x_pixel: float
    y_pixel: float
    peak_z: float

    def __post_init__(self) -> None:
        if self.artifact_type not in RESIDUAL_ARTIFACT_TYPES:
            raise ValueError(f"residual evidence must sit on one of {RESIDUAL_ARTIFACT_TYPES}")


@dataclass(frozen=True)
class JobDetection:
    """An epoch detection as stored for one comparison job."""

    job_id: int
    detection: EpochDetection


def link_residual(
    residual: ResidualEvidence, supporting: Iterable[JobDetection]
) -> list[tuple[str, int]]:
    """The (detection key, job id) links for ``residual``; all must share its job."""
    links = []
    for item in supporting:
        if item.job_id != residual.job_id:
            raise ValueError(
                f"detection {item.detection.key} belongs to job {item.job_id}, "
                f"the residual to job {residual.job_id}"
            )
        links.append((item.detection.key, residual.job_id))
    return links


# --- track membership ----------------------------------------------------------------


@dataclass(frozen=True)
class TrackMembership:
    track_key: str
    members: tuple[EpochDetection, ...]  # in time order, one per observation


def track_membership(track_key: str, members: Iterable[EpochDetection]) -> TrackMembership:
    """Validate and order the epoch detections of one candidate track."""
    members = list(members)
    for m in members:
        if not isinstance(m, EpochDetection):
            raise TypeError("track members must be epoch detections, not residuals")
    if len(members) < 2:
        raise ValueError("a track needs at least two epoch detections")
    seen: dict[str, str] = {}
    for m in members:
        if m.archive_id in seen:
            raise ValueError(f"two detections of observation {m.archive_id} in one track")
        seen[m.archive_id] = m.key
    ordered = sorted(members, key=lambda m: (m.observation_time.mjd, m.archive_id))
    return TrackMembership(track_key, tuple(ordered))
