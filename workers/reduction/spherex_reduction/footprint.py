"""Sky footprints of SPHEREx images and exact overlap search (tracker task A10).

A footprint is the outline of an image on the sky: a polygon whose vertices are
points on the image's outer pixel edges, mapped through the image's WCS (SIP
distortion included). Everything is computed with 3-D unit vectors on the
sphere, never with raw RA/Dec numbers, so an image crossing RA 0/360 or
covering a celestial pole needs no special case.

How overlap is computed:

* Edges between neighbouring vertices are great-circle arcs. SPHEREx edges bow
  by up to about 46 arcsec over a 3.5 degree side, so each side is sampled at
  several points (16 by default; see the A10 findings for the residual error).
* Two footprints are first compared by their bounding caps (centre plus the
  largest centre-to-vertex angle). Only pairs whose caps meet are tested
  exactly.
* The exact test uses the gnomonic projection centred between the two
  footprints. It maps great circles to straight lines, so the projected
  polygons have exactly the same edges as the spherical ones. The overlap is
  clipped in that plane and its area is computed back on the sphere, so the
  result is a true solid angle, not a flat-sky approximation.
* A footprint must be star-shaped about its centre (every vertex visible from
  the centre). Real detector outlines are, even where a distorted edge makes
  them slightly non-convex; the constructor refuses one that is not.
"""

from __future__ import annotations

from collections.abc import Hashable, Iterable
from dataclasses import dataclass

import numpy as np
from astropy.coordinates import SkyCoord
from astropy.wcs import WCS

from .wcs import pixel_to_sky

#: Overlaps smaller than this are treated as "touching", not overlapping. One
#: SPHEREx pixel covers about 2.9e-6 square degrees, so this is about a third of
#: a pixel: far below any useful shared area, far above rounding noise.
MIN_OVERLAP_DEG2 = 1e-6

#: Default number of vertices per image side.
SAMPLES_PER_EDGE = 16

_SR_TO_DEG2 = np.degrees(1.0) ** 2


def unit_vectors(ra_deg, dec_deg) -> np.ndarray:
    """ICRS RA/Dec in degrees to unit vectors, shape (..., 3)."""
    ra = np.radians(np.asarray(ra_deg, dtype=float))
    dec = np.radians(np.asarray(dec_deg, dtype=float))
    cos_dec = np.cos(dec)
    return np.stack([cos_dec * np.cos(ra), cos_dec * np.sin(ra), np.sin(dec)], axis=-1)


def ra_dec(vectors) -> tuple[np.ndarray, np.ndarray]:
    """Unit vectors to (RA in [0, 360), Dec) in degrees."""
    v = np.asarray(vectors, dtype=float)
    ra = np.degrees(np.arctan2(v[..., 1], v[..., 0])) % 360.0
    # A tiny negative angle rounds to exactly 360.0 under %; keep [0, 360).
    ra = np.where(ra >= 360.0, 0.0, ra)
    dec = np.degrees(np.arcsin(np.clip(v[..., 2], -1.0, 1.0)))
    return ra, dec


def _normalize(v: np.ndarray) -> np.ndarray:
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def _triple(a, b, c) -> np.ndarray:
    """det[a, b, c] = a . (b x c), row-wise."""
    return np.einsum("...i,...i->...", a, np.cross(b, c))


def _solid_angle(a, b, c) -> np.ndarray:
    """Signed solid angle of spherical triangles (Van Oosterom and Strackee, 1983)."""
    numerator = _triple(a, b, c)
    denominator = 1.0 + np.einsum("...i,...i->...", a, b) + np.einsum("...i,...i->...", b, c)
    denominator = denominator + np.einsum("...i,...i->...", c, a)
    return 2.0 * np.arctan2(numerator, denominator)


class _Plane:
    """Gnomonic (tangent-plane) projection centred on a unit vector."""

    def __init__(self, centre: np.ndarray) -> None:
        self.t = _normalize(np.asarray(centre, dtype=float))
        helper = np.array([0.0, 0.0, 1.0]) if abs(self.t[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
        self.e1 = _normalize(np.cross(helper, self.t))
        self.e2 = np.cross(self.t, self.e1)  # (e1, e2, t) is right-handed

    def project(self, v: np.ndarray) -> np.ndarray:
        w = v @ self.t
        if np.any(w <= 1e-6):
            raise ValueError("a vertex is 90 degrees or more from the projection centre")
        return np.stack([v @ self.e1 / w, v @ self.e2 / w], axis=-1)

    def unproject(self, p: np.ndarray) -> np.ndarray:
        return _normalize(self.t + p[..., :1] * self.e1 + p[..., 1:] * self.e2)


@dataclass(frozen=True, eq=False)
class Footprint:
    """A star-shaped spherical polygon with great-circle edges.

    ``vertices`` are unit vectors in counter-clockwise order as seen from
    outside the sphere (the interior is on the left of each edge), ``centre`` is
    an interior point every vertex is visible from, and ``radius_deg`` is the
    largest angle from ``centre`` to a vertex (the bounding cap).
    """

    vertices: np.ndarray
    centre: np.ndarray
    radius_deg: float

    @classmethod
    def from_vertices(cls, vertices, centre=None) -> Footprint:
        v = _normalize(np.asarray(vertices, dtype=float))
        if v.ndim != 2 or v.shape[1] != 3 or len(v) < 3:
            raise ValueError("a footprint needs at least three 3-D vertices")
        c = _normalize(v.mean(axis=0) if centre is None else np.asarray(centre, dtype=float))
        turns = _triple(c, v, np.roll(v, -1, axis=0))
        if turns.sum() < 0:
            v = v[::-1].copy()
            turns = _triple(c, v, np.roll(v, -1, axis=0))
        if np.any(turns <= 0):
            raise ValueError("footprint is not star-shaped about its centre")
        radius = float(np.degrees(np.arccos(np.clip(v @ c, -1.0, 1.0))).max())
        if radius >= 60.0:
            raise ValueError("footprint is too large (bounding cap of 60 degrees or more)")
        v.setflags(write=False)
        c.setflags(write=False)
        return cls(vertices=v, centre=c, radius_deg=radius)

    @classmethod
    def from_ra_dec(cls, ra_deg, dec_deg, centre_ra_dec=None) -> Footprint:
        centre = None if centre_ra_dec is None else unit_vectors(*centre_ra_dec)
        return cls.from_vertices(unit_vectors(ra_deg, dec_deg), centre)

    @property
    def ra_dec(self) -> tuple[np.ndarray, np.ndarray]:
        """Vertex RA (in [0, 360)) and Dec in degrees."""
        return ra_dec(self.vertices)

    @property
    def centre_ra_dec(self) -> tuple[float, float]:
        ra, dec = ra_dec(self.centre)
        return float(ra), float(dec)

    @property
    def area_sr(self) -> float:
        nxt = np.roll(self.vertices, -1, axis=0)
        return float(_solid_angle(self.centre, self.vertices, nxt).sum())

    @property
    def area_deg2(self) -> float:
        return self.area_sr * _SR_TO_DEG2

    def contains(self, ra_deg, dec_deg) -> np.ndarray:
        """True for each sky position inside the footprint (edges count as inside)."""
        p = unit_vectors(ra_deg, dec_deg)
        shape = p.shape[:-1]
        p = p.reshape(-1, 3)
        inside = np.zeros(len(p), dtype=bool)
        near = p @ self.centre > np.cos(np.radians(self.radius_deg)) - 1e-12
        if near.any():
            # Star-shaped: inside means inside one of the fan triangles
            # (centre, v_i, v_i+1), i.e. left of all three of its edges.
            q = p[near]
            a = self.vertices
            b = np.roll(a, -1, axis=0)
            s1 = _triple(q[:, None, :], self.centre[None, None, :], a[None, :, :])
            s2 = _triple(q[:, None, :], a[None, :, :], b[None, :, :])
            s3 = _triple(q[:, None, :], b[None, :, :], self.centre[None, None, :])
            tol = -1e-15
            inside[near] = np.any((s1 >= tol) & (s2 >= tol) & (s3 >= tol), axis=1)
        return inside.reshape(shape)

    def reaches(self, ra_deg: float, dec_deg: float, radius_deg: float) -> bool:
        """True if any part of the footprint lies within ``radius_deg`` of the position."""
        if bool(self.contains(ra_deg, dec_deg)):
            return True
        p = unit_vectors(ra_deg, dec_deg)
        a = self.vertices
        b = np.roll(a, -1, axis=0)
        n = _normalize(np.cross(a, b))  # pole of each edge's great circle
        h = p @ n.T  # sine of the distance to each great circle
        foot = _normalize(p[None, :] - h[:, None] * n)
        # the closest point of the circle lies on the edge when it is between a and b
        on_edge = (_triple(a, foot, n) >= 0) & (_triple(foot, b, n) >= 0)
        to_ends = np.minimum(np.arccos(np.clip(a @ p, -1, 1)), np.arccos(np.clip(b @ p, -1, 1)))
        distance = np.where(on_edge, np.arcsin(np.clip(np.abs(h), 0, 1)), to_ends)
        return bool(np.degrees(distance.min()) <= radius_deg)


def footprint_from_wcs(
    wcs: WCS, shape: tuple[int, int], samples_per_edge: int = SAMPLES_PER_EDGE
) -> Footprint:
    """Outline of an image of ``shape`` = (ny, nx) pixels on the sky.

    Vertices lie on the OUTER edges of the edge pixels (zero-based pixel
    coordinates -0.5 and n - 0.5), so the footprint covers whole pixels. The
    centre is the sky position of the middle of the pixel grid.
    """
    ny, nx = shape
    if samples_per_edge < 1:
        raise ValueError("samples_per_edge must be at least 1")
    sx = np.linspace(-0.5, nx - 0.5, samples_per_edge + 1)[:-1]
    sy = np.linspace(-0.5, ny - 0.5, samples_per_edge + 1)[:-1]
    x = np.concatenate(
        [sx, np.full(samples_per_edge, nx - 0.5), (nx - 1) - sx, np.full(samples_per_edge, -0.5)]
    )
    y = np.concatenate(
        [np.full(samples_per_edge, -0.5), sy, np.full(samples_per_edge, ny - 0.5), (ny - 1) - sy]
    )
    edge = pixel_to_sky(wcs, x, y)
    middle = pixel_to_sky(wcs, (nx - 1) / 2.0, (ny - 1) / 2.0)
    return Footprint.from_vertices(
        unit_vectors(edge.ra.deg, edge.dec.deg), unit_vectors(middle.ra.deg, middle.dec.deg)
    )


@dataclass(frozen=True)
class Overlap:
    """Shared sky area of two footprints."""

    area_deg2: float
    fraction_of_a: float
    fraction_of_b: float


def _clip(subject: list[np.ndarray], p: np.ndarray, q: np.ndarray) -> list[np.ndarray]:
    """Sutherland-Hodgman: keep the part of ``subject`` left of the line p -> q."""
    if not subject:
        return subject
    d = q - p
    out: list[np.ndarray] = []
    prev = subject[-1]
    prev_side = d[0] * (prev[1] - p[1]) - d[1] * (prev[0] - p[0])
    for cur in subject:
        side = d[0] * (cur[1] - p[1]) - d[1] * (cur[0] - p[0])
        if side >= 0:
            if prev_side < 0:
                out.append(prev + (cur - prev) * (prev_side / (prev_side - side)))
            out.append(cur)
        elif prev_side >= 0:
            out.append(prev + (cur - prev) * (prev_side / (prev_side - side)))
        prev, prev_side = cur, side
    return out


def overlap(a: Footprint, b: Footprint) -> Overlap:
    """Exact shared area of two footprints (zero if their bounding caps do not meet)."""
    if not caps_meet(a, b):
        return Overlap(0.0, 0.0, 0.0)
    plane = _Plane(a.centre + b.centre)
    pa = plane.project(a.vertices)
    pb = plane.project(b.vertices)
    pc = plane.project(b.centre[None, :])[0]
    lo, hi = pa.min(axis=0), pa.max(axis=0)
    subject = list(pa)
    area_sr = 0.0
    # b is star-shaped about its centre, so the fan triangles (centre, b_i,
    # b_i+1) tile it and each is convex: clip a by every triangle and add up.
    for i in range(len(pb)):
        tri = (pc, pb[i], pb[(i + 1) % len(pb)])
        t = np.array(tri)
        if np.any(t.max(axis=0) < lo) or np.any(t.min(axis=0) > hi):
            continue
        piece = subject
        for j in range(3):
            piece = _clip(piece, tri[j], tri[(j + 1) % 3])
            if not piece:
                break
        if len(piece) >= 3:
            s = plane.unproject(np.array(piece))
            area_sr += float(_solid_angle(s[0], s[1:-1], s[2:]).sum())
    area_deg2 = max(area_sr, 0.0) * _SR_TO_DEG2
    return Overlap(area_deg2, area_deg2 / a.area_deg2, area_deg2 / b.area_deg2)


def caps_meet(a: Footprint, b: Footprint) -> bool:
    """Cheap pre-test: do the bounding caps of ``a`` and ``b`` touch?"""
    separation = np.degrees(np.arccos(np.clip(a.centre @ b.centre, -1.0, 1.0)))
    return bool(separation <= a.radius_deg + b.radius_deg + 1e-9)


class FootprintIndex:
    """An in-memory index of footprints, searched by overlap or by sky position.

    Candidates are found with one vectorised cap test over every stored
    footprint; only those are tested exactly. This is plenty for thousands of
    images; a database-side index is discussed in the A10 findings.
    """

    def __init__(self) -> None:
        self._keys: list[Hashable] = []
        self._footprints: list[Footprint] = []
        self._centres = np.empty((0, 3))
        self._radii = np.empty(0)

    def __len__(self) -> int:
        return len(self._keys)

    def add(self, key: Hashable, footprint: Footprint) -> None:
        if key in self._keys:
            raise ValueError(f"key already indexed: {key!r}")
        self._keys.append(key)
        self._footprints.append(footprint)
        self._centres = np.vstack([self._centres, footprint.centre])
        self._radii = np.append(self._radii, footprint.radius_deg)

    def extend(self, items: Iterable[tuple[Hashable, Footprint]]) -> None:
        for key, footprint in items:
            self.add(key, footprint)

    def footprint(self, key: Hashable) -> Footprint:
        return self._footprints[self._keys.index(key)]

    def _candidates(self, centre: np.ndarray, radius_deg: float) -> np.ndarray:
        if not self._keys:
            return np.empty(0, dtype=int)
        separation = np.degrees(np.arccos(np.clip(self._centres @ centre, -1.0, 1.0)))
        return np.flatnonzero(separation <= self._radii + radius_deg + 1e-9)

    def overlapping(
        self, footprint: Footprint, min_area_deg2: float = MIN_OVERLAP_DEG2
    ) -> list[tuple[Hashable, Overlap]]:
        """Indexed footprints sharing over ``min_area_deg2`` with ``footprint``, largest first."""
        found = []
        for i in self._candidates(footprint.centre, footprint.radius_deg):
            shared = overlap(footprint, self._footprints[i])
            if shared.area_deg2 > min_area_deg2:
                found.append((self._keys[i], shared))
        return sorted(found, key=lambda item: -item[1].area_deg2)

    def covering(self, ra_deg: float, dec_deg: float) -> list[Hashable]:
        """Keys of the indexed footprints that contain one sky position."""
        point = unit_vectors(ra_deg, dec_deg)
        return [
            self._keys[i]
            for i in self._candidates(point, 0.0)
            if self._footprints[i].contains(ra_deg, dec_deg)
        ]

    def pairs(
        self, min_area_deg2: float = MIN_OVERLAP_DEG2
    ) -> list[tuple[Hashable, Hashable, Overlap]]:
        """Every overlapping pair of indexed footprints, each pair once, largest first."""
        found = []
        for i, fp in enumerate(self._footprints):
            for j in self._candidates(fp.centre, fp.radius_deg):
                if j > i:
                    shared = overlap(fp, self._footprints[j])
                    if shared.area_deg2 > min_area_deg2:
                        found.append((self._keys[i], self._keys[j], shared))
        return sorted(found, key=lambda item: -item[2].area_deg2)


def footprint_row(footprint: Footprint) -> dict:
    """Values for the v2.2 ``spatial_footprint`` columns (decision 8).

    The outline must come from ``footprint_from_wcs``: four sides with the
    same number of vertices each, so ``samples_per_edge`` is recorded.
    """
    count = len(footprint.vertices)
    if count % 4:
        raise ValueError("a stored footprint needs the same number of vertices on each of 4 sides")
    ra, dec = footprint.ra_dec
    x, y, z = (float(c) for c in footprint.centre)
    return {
        "vertex_ra_deg": [float(v) for v in ra],
        "vertex_dec_deg": [float(v) for v in dec],
        "centre_x": x,
        "centre_y": y,
        "centre_z": z,
        "cap_radius_deg": float(footprint.radius_deg),
        "samples_per_edge": count // 4,
    }


def footprint_from_row(row) -> Footprint:
    """Rebuild a footprint from a v2.2 ``spatial_footprint`` row (a mapping)."""
    centre = np.array([row["centre_x"], row["centre_y"], row["centre_z"]], dtype=float)
    return Footprint.from_vertices(
        unit_vectors(row["vertex_ra_deg"], row["vertex_dec_deg"]), centre
    )


def sky_of(footprint: Footprint) -> SkyCoord:
    """The footprint vertices as an ICRS SkyCoord (for plotting or export)."""
    ra, dec = footprint.ra_dec
    return SkyCoord(ra, dec, unit="deg", frame="icrs")
