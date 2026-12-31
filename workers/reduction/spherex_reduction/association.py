"""Cross-epoch association of epoch detections into candidate tracks (task 21).

Inputs are A12 ``EpochDetection`` records from several epochs (observations at
different times). Positions are compared in the gnomonic tangent plane around
each seed, built from unit vectors, so association works across RA 0/360 and
near the poles.

1. **Seeds.** Every pair of detections from two different epochs. A pair is
   **stationary** if zero motion fits it (chi-square of the offset under the
   combined covariances at most ``STATIONARY_CHI2``). Stationary pairs are
   recorded as controls. A detection with stationary partners in at least two
   other epochs (or in the only other epoch) is a FIXED source, like a star:
   it never seeds or joins a track. One coincidence, such as two movers
   crossing, is not enough. Otherwise a pair's rate must lie in the allowed
   window (``RateWindow``); faster or slower pairs are excluded.
2. **Extension.** A seed defines a straight-line motion. At every other epoch
   the predicted position is compared with that epoch's detections. The best
   one within the gate (chi-square of the offset at most ``GATE_CHI2``, with the
   detection covariance plus the prediction's uncertainty) joins the track. The
   other detections inside the gate are kept as competing alternatives for
   review (task A13). An epoch with no detection inside the gate is a MISSING
   epoch, recorded and not filled.
3. **Fit.** Each track is refitted by weighted least squares (constant
   velocity in the tangent plane). Each member's ``match_score`` is the
   chi-square of its offset from the fit (schema decision 7). Identical member
   sets from different seeds are reported once.

Rates are in arcsec per hour. Track membership follows the A12 rule: epoch
detections only, at most one per observation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations

import numpy as np
from astropy.time import Time
from scipy.spatial import cKDTree

from .epoch_detections import ARCSEC_PER_RAD, EpochDetection, east_north_frame
from .footprint import ra_dec, unit_vectors

#: 3 sigma for one degree of freedom per axis pair (2-D chi-square, ~99%).
STATIONARY_CHI2 = 11.8
GATE_CHI2 = 11.8
#: A fixed source repeats in at least this many other epochs.
FIXED_PARTNER_EPOCHS = 2
#: A candidate is high-confidence when some pair of its members has a rate that
#: clears the rate floor by this many sigma (agreed with Sainy on PR #23, from the
#: A15 stationary controls). Below it the candidate is kept and flagged for review,
#: never dropped: 3 sigma barely reduced false tracks, 4 sigma cut them sharply.
SEED_SIGNIFICANCE_SIGMA = 4.0


@dataclass(frozen=True)
class RateWindow:
    """Allowed apparent rates, arcsec per hour."""

    min_arcsec_per_hour: float = 0.5
    max_arcsec_per_hour: float = 300.0

    def allows(self, rate: float) -> bool:
        return self.min_arcsec_per_hour <= rate <= self.max_arcsec_per_hour


@dataclass(frozen=True)
class Member:
    detection: EpochDetection
    match_score: float  # chi-square of the offset from the fitted motion


@dataclass(frozen=True)
class TrackCandidate:
    members: tuple[Member, ...]  # time order, one per epoch
    rate_arcsec_per_hour: float
    position_angle_deg: float  # direction of motion, east of north
    chi2: float
    dof: int
    missing_epochs: tuple[str, ...]  # archive ids of epochs with no detection in the gate
    alternatives: dict[str, tuple[str, ...]] = field(default_factory=dict)  # epoch -> other keys
    high_confidence: bool = True  # some member pair clears the rate floor by 4 sigma

    @property
    def keys(self) -> frozenset[str]:
        return frozenset(m.detection.key for m in self.members)

    @property
    def ambiguous(self) -> bool:
        return any(self.alternatives.values())


@dataclass(frozen=True)
class AssociationResult:
    tracks: tuple[TrackCandidate, ...]  # most members first, then lowest chi2/dof
    stationary_pairs: tuple[tuple[str, str], ...]  # detection keys
    rejected_rate_pairs: int


class TangentPlane:
    """Gnomonic coordinates (arcsec, east and north) around one sky position.

    Public: also used by task 22 (``motion.py``).
    """

    def __init__(self, ra: float, dec: float) -> None:
        self.centre = unit_vectors(ra, dec)
        self.east, self.north = east_north_frame(self.centre)

    def xy(self, d: EpochDetection) -> np.ndarray:
        v = unit_vectors(d.ra_deg, d.dec_deg)
        w = v @ self.centre
        return np.array([v @ self.east, v @ self.north]) / w * ARCSEC_PER_RAD

    def sky(self, xy: np.ndarray) -> tuple[float, float]:
        """RA and Dec (deg) of an offset in arcsec, the inverse of ``xy``."""
        east, north = np.asarray(xy, dtype=float) / ARCSEC_PER_RAD
        v = self.centre + east * self.east + north * self.north
        ra, dec = ra_dec(v / np.linalg.norm(v))
        return float(ra), float(dec)


def hours_between(d: EpochDetection, t0: EpochDetection) -> float:
    """Time of ``d`` after ``t0``, in hours (negative if earlier)."""
    return (d.observation_time - t0.observation_time).to_value("hour")


def chi_square(offset: np.ndarray, cov: np.ndarray) -> float:
    """Chi-square of a 2-D offset under covariance ``cov``: offset^T cov^-1 offset."""
    return float(offset @ np.linalg.solve(cov, offset))


AU_KM = 1.495978707e8
#: prior on the inverse distance w (1/AU), centred on 0: an object is most likely
#: beyond ~1 AU. It lets a two-member fit widen its prediction by the plausible
#: parallax instead of ignoring it; three or more members then fix w from the data.
#: Provisional (main belt and beyond); near-Earth objects need a wider prior.
INVERSE_DISTANCE_PRIOR_SIGMA = 1.0


def parallax_shift(plane: TangentPlane, observer_km) -> np.ndarray:
    """Apparent (east, north) shift in arcsec, per 1/AU of inverse distance, seen
    from ``observer_km`` (geocentric) instead of the Earth's centre. Zero if unknown."""
    if observer_km is None:
        return np.zeros(2)
    r = np.asarray(observer_km, dtype=float) / AU_KM
    return -np.array([r @ plane.east, r @ plane.north]) * ARCSEC_PER_RAD


@dataclass(frozen=True)
class TrackFit:
    """p(t) = p0 + v t + w * parallax_shift(observer), in a tangent plane.

    ``w`` is the inverse distance in 1/AU. SPHEREx moves ~1,900 km in 4 minutes,
    which shifts a main-belt object by ~1 arcsec, so exposures from one orbit do
    not lie on a straight line. ``w`` is fitted when the observer positions are known.
    """

    plane: TangentPlane
    t0: Time
    params: np.ndarray  # p0 (2), v (2) [, w]
    cov: np.ndarray

    @property
    def v(self) -> np.ndarray:
        return self.params[2:4]

    @property
    def inverse_distance_au(self) -> float | None:
        return float(self.params[4]) if self.params.size == 5 else None

    def rows(self, hours: float, observer_km=None) -> np.ndarray:
        a = np.array([[1, 0, hours, 0], [0, 1, 0, hours]], dtype=float)
        if self.params.size == 5:
            a = np.hstack([a, parallax_shift(self.plane, observer_km)[:, None]])
        return a

    def predict(self, t: Time, observer_km=None) -> tuple[np.ndarray, np.ndarray]:
        a = self.rows((t - self.t0).to_value("hour"), observer_km)
        return a @ self.params, a @ self.cov @ a.T

    def residual(self, d: EpochDetection) -> np.ndarray:
        return self.plane.xy(d) - self.predict(d.observation_time, d.observer_km)[0]


def fit_track(plane: TangentPlane, members: list[EpochDetection], t0: EpochDetection) -> TrackFit:
    """Weighted least squares. When every member carries the observer position the
    inverse distance is fitted too, with a Gaussian prior (INVERSE_DISTANCE_PRIOR_SIGMA)."""
    with_parallax = all(d.observer_km is not None for d in members)
    size = 5 if with_parallax else 4
    normal, rhs = np.zeros((size, size)), np.zeros(size)
    for d in members:
        t = hours_between(d, t0)
        a = np.array([[1, 0, t, 0], [0, 1, 0, t]], dtype=float)
        if with_parallax:
            a = np.hstack([a, parallax_shift(plane, d.observer_km)[:, None]])
        w = np.linalg.inv(d.sky_covariance_arcsec2)
        normal += a.T @ w @ a
        rhs += a.T @ w @ plane.xy(d)
    if with_parallax:
        normal[4, 4] += INVERSE_DISTANCE_PRIOR_SIGMA**-2  # the prior stands in for a 5th datum
    cov = np.linalg.inv(normal)
    return TrackFit(plane, t0.observation_time, cov @ rhs, cov)


def clears_rate_floor(
    a: EpochDetection, b: EpochDetection, rates: RateWindow, sigma: float = SEED_SIGNIFICANCE_SIGMA
) -> bool:
    """Whether the pair's speed minus ``sigma`` times its largest rate uncertainty
    still reaches the rate floor: the motion is clearly not noise on a fixed source."""
    hours = abs(hours_between(b, a))
    if hours == 0:
        return False
    offset, _ = _offset_chi2(a, b)
    rate_cov = (a.sky_covariance_arcsec2 + b.sky_covariance_arcsec2) / hours**2
    sigma_max = float(np.sqrt(np.linalg.eigvalsh(rate_cov)[-1]))
    return float(np.hypot(*offset)) / hours - sigma * sigma_max >= rates.min_arcsec_per_hour


def _offset_chi2(a: EpochDetection, b: EpochDetection) -> tuple[np.ndarray, float]:
    plane = TangentPlane(a.ra_deg, a.dec_deg)
    offset = plane.xy(b) - plane.xy(a)
    return offset, chi_square(offset, a.sky_covariance_arcsec2 + b.sky_covariance_arcsec2)


def _candidate_pairs(epochs, order, rates: RateWindow):
    """Pairs from different epochs close enough to be stationary or within the rate window.

    Both tests measure the gnomonic offset, which is never shorter than the
    angle, so a pair farther apart than the fastest allowed motion and the
    stationary reach fails both: dropping it changes no result.
    """
    vectors, reach_var = {}, {}
    for k in order:
        members = epochs[k]
        vectors[k] = unit_vectors([d.ra_deg for d in members], [d.dec_deg for d in members])
        reach_var[k] = max(np.linalg.eigvalsh(d.sky_covariance_arcsec2)[-1] for d in members)
    pairs = []
    for i, j in combinations(range(len(order)), 2):
        a_epoch, b_epoch = epochs[order[i]], epochs[order[j]]
        hours = abs(hours_between(b_epoch[0], a_epoch[0]))
        stationary = np.sqrt(STATIONARY_CHI2 * (reach_var[order[i]] + reach_var[order[j]]))
        angle = max(rates.max_arcsec_per_hour * hours, stationary) / ARCSEC_PER_RAD
        chord = 2 * np.sin(min(angle * (1 + 1e-6), np.pi) / 2) + 1e-12
        tree = cKDTree(vectors[order[j]])
        for a, near in zip(a_epoch, tree.query_ball_point(vectors[order[i]], chord), strict=True):
            pairs += [(a, b_epoch[n]) for n in sorted(near)]
    return pairs


def associate(
    detections: list[EpochDetection], rates: RateWindow | None = None
) -> AssociationResult:
    """Link detections from different epochs into candidate tracks."""
    rates = rates or RateWindow()
    epochs: dict[str, list[EpochDetection]] = {}
    for d in sorted(detections, key=lambda d: d.key):  # input order never matters
        epochs.setdefault(d.archive_id, []).append(d)
    order = sorted(epochs, key=lambda k: (epochs[k][0].observation_time.mjd, k))
    times = {k: epochs[k][0] for k in order}  # any detection gives the epoch's time
    pairs = _candidate_pairs(epochs, order, rates)

    # Pass 1: stationary pairs (zero motion fits). A detection with stationary
    # partners in at least FIXED_PARTNER_EPOCHS other epochs (or in the only
    # other epoch) is a fixed source: a control, never a seed or a member. One
    # coincidence, such as two movers crossing, is not enough.
    stationary = sorted(
        (a.key, b.key) for a, b in pairs if _offset_chi2(a, b)[1] <= STATIONARY_CHI2
    )
    by_key = {d.key: d for members in epochs.values() for d in members}
    partner_epochs: dict[str, set[str]] = {}
    for ka, kb in stationary:
        partner_epochs.setdefault(ka, set()).add(by_key[kb].archive_id)
        partner_epochs.setdefault(kb, set()).add(by_key[ka].archive_id)
    needed = min(FIXED_PARTNER_EPOCHS, len(order) - 1)
    fixed = {k for k, seen in partner_epochs.items() if len(seen) >= needed}
    moving = {
        epoch: [d for d in members if d.key not in fixed] for epoch, members in epochs.items()
    }

    # Pass 2: seeds from pairs of moving detections at an allowed rate. Pairs
    # never formed (too far apart) count as rejected, as before.
    counts = [len(moving[k]) for k in order]
    rejected = sum(counts[i] * counts[j] for i, j in combinations(range(len(order)), 2))
    rejected -= sum(1 for a, b in pairs if a.key not in fixed and b.key not in fixed)
    found: dict[frozenset[str], TrackCandidate] = {}
    for a, b in pairs:
        if a.key in fixed or b.key in fixed:
            continue
        offset, _ = _offset_chi2(a, b)
        hours = abs(hours_between(b, a))
        if hours == 0 or not rates.allows(float(np.hypot(*offset)) / hours):
            rejected += 1
            continue
        track = _extend(a, b, moving, order, times, rates)
        if track is not None and track.keys not in found:
            found[track.keys] = track
    # more members first: a two-detection track always fits perfectly (dof 0),
    # so it must not outrank a longer one; then the better fit; then a fixed order
    tracks = sorted(
        found.values(),
        key=lambda t: (-len(t.members), t.chi2 / max(t.dof, 1), sorted(t.keys)),
    )
    return AssociationResult(tuple(tracks), tuple(stationary), rejected)


def _extend(a, b, epochs, order, times, rates: RateWindow) -> TrackCandidate | None:
    plane = TangentPlane(a.ra_deg, a.dec_deg)
    members = [a, b]
    alternatives: dict[str, tuple[str, ...]] = {}
    missing: list[str] = []
    for epoch in order:
        if epoch in (a.archive_id, b.archive_id):
            continue
        fit = fit_track(plane, members, a)
        at = times[epoch]
        predicted, predicted_cov = fit.predict(at.observation_time, at.observer_km)
        scored = []
        for d in epochs[epoch]:
            chi2 = chi_square(plane.xy(d) - predicted, d.sky_covariance_arcsec2 + predicted_cov)
            if chi2 <= GATE_CHI2:
                scored.append((chi2, d.key, d))
        if not scored:
            missing.append(epoch)
            continue
        scored.sort(key=lambda s: (s[0], s[1]))
        members.append(scored[0][2])
        alternatives[epoch] = tuple(s[1] for s in scored[1:])

    members.sort(key=lambda d: (d.observation_time.mjd, d.archive_id))
    fit = fit_track(plane, members, a)
    v = fit.v
    rate = float(np.hypot(*v))
    if not rates.allows(rate):
        return None
    scored_members = []
    total = 0.0
    for d in members:
        chi2 = chi_square(fit.residual(d), d.sky_covariance_arcsec2)
        scored_members.append(Member(d, chi2))
        total += chi2
    dof = 2 * len(members) - 4  # the inverse-distance prior balances its own parameter
    angle = float(np.degrees(np.arctan2(v[0], v[1])) % 360)  # east of north
    confident = any(clears_rate_floor(x, y, rates) for x, y in combinations(members, 2))
    return TrackCandidate(
        tuple(scored_members), rate, angle, total, dof, tuple(missing),
        {k: alt for k, alt in alternatives.items() if alt}, confident,
    )  # fmt: skip
