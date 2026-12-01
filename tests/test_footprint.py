"""Tests for sky footprints, overlap search and observation records (task A10).

Exact answers come from undistorted TAN images that share a tangent point: their
outlines are rectangles in the same gnomonic plane, so the solid angle of any
overlap has a closed form. A real SPHEREx pair is tested when
SPHEREX_SAMPLE_FITS and SPHEREX_SAMPLE_FITS_2 point to two overlapping Level 2
files.
"""

import os

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS
from scipy.spatial.transform import Rotation

from spherex_reduction.footprint import (
    MIN_OVERLAP_DEG2,
    Footprint,
    FootprintIndex,
    footprint_from_row,
    footprint_from_wcs,
    footprint_row,
    overlap,
    ra_dec,
)
from spherex_reduction.observation_index import index_fits, record_from_header
from spherex_reduction.wcs import celestial_wcs, pixel_to_sky, sky_to_pixel

N = 2040  # SPHEREx Level 2 image size
SCALE = 6.15 / 3600.0  # degrees per pixel
DEG2 = np.degrees(1.0) ** 2


def tan_header(ra, dec, shift_x=0.0, shift_y=0.0, n=N, rotation_deg=0.0):
    """Header of an undistorted TAN image. A shift moves the pixel grid (not the
    tangent point) by that many pixels, so shifted images share one plane."""
    w = WCS(naxis=2)
    w.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    w.wcs.crval = [ra, dec]
    w.wcs.crpix = [(n + 1) / 2 - shift_x, (n + 1) / 2 - shift_y]
    w.wcs.cdelt = [-SCALE, SCALE]
    c, s = np.cos(np.radians(rotation_deg)), np.sin(np.radians(rotation_deg))
    w.wcs.pc = [[c, -s], [s, c]]
    w.wcs.radesys = "ICRS"
    header = w.to_header()
    header["NAXIS"] = 2
    header["NAXIS1"] = n
    header["NAXIS2"] = n
    return header


def footprint(ra, dec, shift_x=0.0, shift_y=0.0, **kwargs):
    header = tan_header(ra, dec, shift_x, shift_y, **kwargs)
    return footprint_from_wcs(celestial_wcs(header), (header["NAXIS2"], header["NAXIS1"]))


def plane_edges(shift, n=N):
    """Gnomonic-plane interval (radians) covered by an image shifted by ``shift`` pixels."""
    a = np.radians(SCALE * (shift - n / 2))
    b = np.radians(SCALE * (shift + n / 2))
    return a, b


def rectangle_sr(x1, x2, y1, y2):
    """Solid angle of the gnomonic-plane rectangle [x1, x2] x [y1, y2]."""

    def f(x, y):
        return np.arctan(x * y / np.sqrt(1 + x * x + y * y))

    return f(x2, y2) - f(x1, y2) - f(x2, y1) + f(x1, y1)


def rotated(fp, rotation):
    m = rotation.as_matrix()
    return Footprint.from_vertices(fp.vertices @ m.T, fp.centre @ m.T)


# --- area and overlap against closed forms ---------------------------------


@pytest.mark.parametrize("ra, dec", [(150.0, 30.0), (0.0, 0.0), (0.0, 90.0), (270.0, -89.0)])
def test_area_matches_closed_form(ra, dec):
    x1, x2 = plane_edges(0)
    expected = rectangle_sr(x1, x2, x1, x2) * DEG2
    assert footprint(ra, dec).area_deg2 == pytest.approx(expected, rel=1e-10)


@pytest.mark.parametrize(
    "ra, dec",
    [
        (150.0, 30.0),  # ordinary sky
        (0.0, 10.0),  # the pair straddles RA 0/360
        (0.0, 90.0),  # the pair straddles the north pole
        (123.0, -90.0),  # the south pole
    ],
)
@pytest.mark.parametrize("shift_x, shift_y", [(1020, 0), (0, 1500), (700, -300), (N - 1, 5)])
def test_partial_overlap_matches_closed_form(ra, dec, shift_x, shift_y):
    a = footprint(ra, dec)
    b = footprint(ra, dec, shift_x, shift_y)
    ax1, ax2 = plane_edges(0)
    bx1, bx2 = plane_edges(shift_x)
    by1, by2 = plane_edges(shift_y)
    expected = rectangle_sr(max(ax1, bx1), min(ax2, bx2), max(ax1, by1), min(ax2, by2)) * DEG2
    shared = overlap(a, b)
    assert shared.area_deg2 == pytest.approx(expected, rel=1e-9)
    assert shared.fraction_of_a == pytest.approx(expected / a.area_deg2, rel=1e-9)
    assert overlap(b, a).area_deg2 == pytest.approx(shared.area_deg2, rel=1e-12)


def test_identical_footprints_overlap_completely():
    a = footprint(10.0, -20.0)
    shared = overlap(a, footprint(10.0, -20.0))
    assert shared.fraction_of_a == pytest.approx(1.0, abs=1e-12)
    assert shared.fraction_of_b == pytest.approx(1.0, abs=1e-12)


def test_one_pixel_strip_is_found():
    a, b = footprint(40.0, 5.0), footprint(40.0, 5.0, N - 1, 0)
    shared = overlap(a, b)
    x1, x2 = plane_edges(0)
    strip = rectangle_sr(plane_edges(N - 1)[0], x2, x1, x2) * DEG2
    assert shared.area_deg2 > MIN_OVERLAP_DEG2
    assert shared.area_deg2 == pytest.approx(strip, rel=1e-9)
    assert strip == pytest.approx(N * SCALE**2, rel=5e-3)  # about one row of pixels


def test_touching_edges_do_not_count_as_overlap():
    a, b = footprint(40.0, 5.0), footprint(40.0, 5.0, N, 0)  # shared edge
    assert overlap(a, b).area_deg2 < MIN_OVERLAP_DEG2
    index = FootprintIndex()
    index.add("b", b)
    assert index.overlapping(a) == []


def test_one_pixel_gap_is_no_overlap():
    a, b = footprint(40.0, 5.0), footprint(40.0, 5.0, N + 1, 0)
    assert overlap(a, b).area_deg2 == 0.0


def test_far_apart_footprints_skip_the_exact_test():
    assert overlap(footprint(10.0, 0.0), footprint(190.0, 0.0)).area_deg2 == 0.0


# --- RA zero and the poles --------------------------------------------------


def test_overlap_across_ra_zero_equals_the_same_geometry_elsewhere():
    # The same pair of tangent points, once straddling RA 0 and once RA 180.
    across = overlap(footprint(359.0, 10.0), footprint(1.0, 10.0))
    elsewhere = overlap(footprint(179.0, 10.0), footprint(181.0, 10.0))
    assert across.area_deg2 > 1.0
    assert across.area_deg2 == pytest.approx(elsewhere.area_deg2, rel=1e-9)


def test_overlap_across_the_pole():
    # Tangent points on opposite sides of the north pole, 2 degrees apart.
    shared = overlap(footprint(0.0, 89.0), footprint(180.0, 89.0))
    reference = overlap(footprint(90.0, 0.0, rotation_deg=0.0), footprint(90.0, 2.0))
    assert shared.area_deg2 > 1.0
    assert shared.area_deg2 == pytest.approx(reference.area_deg2, rel=1e-6)


def test_contains_across_ra_zero_and_at_the_pole():
    wrap = footprint(0.0, 0.0)
    assert wrap.contains(359.0, 0.5) and wrap.contains(1.0, -0.5)
    assert not wrap.contains(180.0, 0.0) and not wrap.contains(3.0, 0.0)
    pole = footprint(0.0, 90.0)
    ras = np.arange(0.0, 360.0, 15.0)
    assert pole.contains(ras, np.full_like(ras, 88.5)).all()
    assert pole.contains(0.0, 90.0)
    assert not pole.contains(0.0, -90.0)


@pytest.mark.parametrize("seed", range(5))
def test_overlap_does_not_depend_on_where_the_pair_is(seed):
    rng = np.random.default_rng(seed)
    a = footprint(60.0, 20.0, rotation_deg=rng.uniform(0, 90))
    b = footprint(61.5, 21.0, rotation_deg=rng.uniform(0, 90))
    base = overlap(a, b)
    for rotation in [Rotation.random(random_state=seed), _to_pole(a), _to_ra_zero(a)]:
        moved = overlap(rotated(a, rotation), rotated(b, rotation))
        assert moved.area_deg2 == pytest.approx(base.area_deg2, rel=1e-9)
        assert rotated(a, rotation).area_deg2 == pytest.approx(a.area_deg2, rel=1e-9)


def _to_pole(fp):
    """Rotation taking the footprint centre to the north pole."""
    return Rotation.align_vectors([[0.0, 0.0, 1.0]], [fp.centre])[0]


def _to_ra_zero(fp):
    """Rotation taking the footprint centre to RA 0, Dec 0."""
    return Rotation.align_vectors([[1.0, 0.0, 0.0]], [fp.centre])[0]


# --- footprint construction ---------------------------------------------------


def test_vertex_order_is_normalised():
    a = footprint(10.0, 10.0)
    reversed_a = Footprint.from_vertices(a.vertices[::-1], a.centre)
    assert reversed_a.area_deg2 == pytest.approx(a.area_deg2, rel=1e-12)


def test_not_star_shaped_is_refused():
    # A "C" shape whose centre cannot see the inside of the notch.
    ra = [0, 2, 2, 0.5, 0.5, 2, 2, 0]
    dec = [0, 0, 0.5, 0.5, 1.5, 1.5, 2, 2]
    with pytest.raises(ValueError, match="star-shaped"):
        Footprint.from_ra_dec(ra, dec, centre_ra_dec=(0.25, 1.0))


def test_too_large_is_refused():
    with pytest.raises(ValueError, match="too large"):
        Footprint.from_ra_dec([0, 120, 240], [0, 0, 0], centre_ra_dec=(0, 90))


# --- database rows (schema v2.2) ----------------------------------------------


@pytest.mark.parametrize("ra, dec", [(150.0, 30.0), (0.0, 0.0), (0.0, 90.0), (300.0, -89.0)])
def test_row_round_trip_keeps_the_footprint(ra, dec):
    fp = footprint(ra, dec, rotation_deg=17.0)
    row = footprint_row(fp)
    assert row["samples_per_edge"] == 16
    assert len(row["vertex_ra_deg"]) == len(row["vertex_dec_deg"]) == 64
    assert all(0.0 <= v < 360.0 for v in row["vertex_ra_deg"])
    assert all(-90.0 <= v <= 90.0 for v in row["vertex_dec_deg"])
    norm = row["centre_x"] ** 2 + row["centre_y"] ** 2 + row["centre_z"] ** 2
    assert abs(norm - 1) <= 1e-12  # the database allows 1e-9
    assert 0 < row["cap_radius_deg"] < 60
    back = footprint_from_row(row)
    assert back.area_deg2 == pytest.approx(fp.area_deg2, rel=1e-12)
    assert back.radius_deg == pytest.approx(row["cap_radius_deg"], abs=1e-12)
    assert overlap(back, fp).fraction_of_a == pytest.approx(1.0, abs=1e-9)


def test_ra_never_rounds_up_to_360():
    tiny_negative = np.array([[1.0, -1e-17, 0.0]])
    ra, _ = ra_dec(tiny_negative)
    assert 0.0 <= ra[0] < 360.0


def test_row_needs_four_equal_sides():
    triangle = Footprint.from_ra_dec([0, 1, 0.5], [0, 0, 1])
    with pytest.raises(ValueError, match="4 sides"):
        footprint_row(triangle)


# --- index -----------------------------------------------------------------


def _random_sky(count, seed):
    """Footprints scattered over the whole sky, with extra ones at RA 0 and the poles."""
    rng = np.random.default_rng(seed)
    base = footprint(0.0, 0.0)
    items = []
    for i in range(count):
        rotation = Rotation.random(random_state=rng)
        items.append((f"r{i}", rotated(base, rotation)))
    for i, (ra, dec) in enumerate(
        [(359.0, 0.0), (1.0, 0.5), (0.0, 89.0), (180.0, 88.5), (45.0, -89.5), (225.0, -88.0)]
    ):
        items.append((f"k{i}", footprint(ra, dec, rotation_deg=10.0 * i)))
    # dense clusters so random pairs actually overlap
    for i in range(40):
        ra, dec = rng.uniform(-3, 3) % 360, rng.uniform(-3, 3)
        items.append((f"c{i}", footprint(ra, dec, rotation_deg=rng.uniform(0, 90))))
        items.append((f"p{i}", footprint(rng.uniform(0, 360), 90 - rng.uniform(0, 3))))
    return items


def test_index_finds_exactly_the_brute_force_pairs():
    items = _random_sky(150, seed=7)
    index = FootprintIndex()
    index.extend(items)
    expected = set()
    for i, (ka, fa) in enumerate(items):
        for kb, fb in items[i + 1 :]:
            if overlap(fa, fb).area_deg2 > MIN_OVERLAP_DEG2:
                expected.add(frozenset((ka, kb)))
    found = {frozenset((ka, kb)) for ka, kb, _ in index.pairs()}
    assert found == expected
    assert frozenset(("k0", "k1")) in found  # across RA 0
    assert frozenset(("k2", "k3")) in found  # across the north pole
    assert len(found) > 100


def test_index_overlapping_is_sorted_and_excludes_far_images():
    index = FootprintIndex()
    target = footprint(0.0, 0.0)
    index.add("half", footprint(0.0, 0.0, N / 2, 0))
    index.add("most", footprint(0.0, 0.0, 100, 0))
    index.add("far", footprint(90.0, 0.0))
    found = index.overlapping(target)
    assert [key for key, _ in found] == ["most", "half"]
    assert found[1][1].fraction_of_a == pytest.approx(0.5, rel=1e-3)


def test_index_covering_matches_contains():
    items = _random_sky(60, seed=3)
    index = FootprintIndex()
    index.extend(items)
    rng = np.random.default_rng(11)
    points = [(0.2, 0.1), (359.8, -0.1), (10.0, 89.9), (0.0, -89.9)]
    points += [(rng.uniform(0, 360), np.degrees(np.arcsin(rng.uniform(-1, 1)))) for _ in range(200)]
    for ra, dec in points:
        expected = {key for key, fp in items if fp.contains(ra, dec)}
        assert set(index.covering(ra, dec)) == expected


def test_index_refuses_duplicate_keys():
    index = FootprintIndex()
    index.add("a", footprint(0.0, 0.0))
    with pytest.raises(ValueError, match="already indexed"):
        index.add("a", footprint(5.0, 0.0))


# --- observation records ----------------------------------------------------

NAME = "level2_2025W17_4B_0001_1D2_spx_l2b-v20-2025-240"


def product_header(n=N, **cards):
    header = tan_header(164.7, 29.1, n=n)
    header["DATE-AVG"] = "2025-04-24T18:02:03.402"
    header["TIMESYS"] = "UTC"
    header["OBSID"] = "2025W17_4B_0001_1"
    header["DETECTOR"] = 2
    header["XPOSURE"] = 113.5826
    for key, value in cards.items():
        if value is None:
            del header[key]
        else:
            header[key] = value
    return header


def test_record_keeps_the_native_time_text_and_scale():
    record = record_from_header(NAME, product_header())
    assert record.native_time == "2025-04-24T18:02:03.402"
    assert record.native_time_scale == "utc"
    assert record.observation_time.scale == "utc"
    assert record.native_time_as_time() == record.observation_time
    assert (record.obsid, record.detector, record.exposure_s) == ("2025W17_4B_0001_1", 2, 113.5826)


def test_non_utc_native_time_is_normalised_but_recoverable():
    record = record_from_header(NAME, product_header(TIMESYS="TDB"))
    assert record.native_time_scale == "tdb"
    assert record.observation_time.scale == "utc"
    # TDB runs about 69.18 s ahead of UTC in 2025
    offset = (record.native_time_as_time().tdb.mjd - record.observation_time.tdb.mjd) * 86400
    assert offset == pytest.approx(0.0, abs=1e-6)
    utc_text = record.observation_time.isot
    assert utc_text != record.native_time
    shift = (record.native_time_as_time().utc - record.observation_time).sec
    assert shift == pytest.approx(0.0, abs=1e-6)
    assert record.native_time_as_time().tdb.isot == "2025-04-24T18:02:03.402"


def test_observation_row_survives_microsecond_storage():
    record = record_from_header(NAME, product_header(**{"DATE-AVG": "2025-04-24T18:02:03.402345"}))
    row = record.observation_row()
    assert row["archive_id"] == NAME
    assert row["observation_time"].isoformat() == "2025-04-24T18:02:03.402345+00:00"
    assert row["native_time"] == "2025-04-24T18:02:03.402345"
    assert (row["ra_center_deg"], row["dec_center_deg"]) == pytest.approx((164.7, 29.1), abs=1e-9)


def test_missing_midpoint_is_an_error():
    with pytest.raises(KeyError, match="DATE-AVG"):
        record_from_header(NAME, product_header(**{"DATE-AVG": None}))


def test_bad_product_name_is_refused():
    with pytest.raises(ValueError, match="Level 2 product name"):
        record_from_header("image.fits", product_header())


def test_index_fits_reads_the_header_of_a_file(tmp_path):
    header = product_header(n=64)
    path = tmp_path / f"{NAME}.fits"
    image = fits.ImageHDU(np.zeros((64, 64), dtype=np.float32), header=header, name="IMAGE")
    fits.HDUList([fits.PrimaryHDU(), image]).writeto(path)
    record = index_fits(path)
    assert record.archive_id == NAME
    renamed = tmp_path / "obs1.fits"
    path.rename(renamed)
    assert index_fits(renamed, archive_id=NAME).archive_id == NAME  # a renamed download
    assert record.footprint.area_deg2 == pytest.approx(64 * 64 * SCALE**2, rel=1e-5)


# --- a real SPHEREx pair ------------------------------------------------------

SAMPLE = os.environ.get("SPHEREX_SAMPLE_FITS")
SAMPLE_2 = os.environ.get("SPHEREX_SAMPLE_FITS_2")


@pytest.mark.skipif(
    not (SAMPLE and SAMPLE_2), reason="set SPHEREX_SAMPLE_FITS and SPHEREX_SAMPLE_FITS_2"
)
def test_real_pair_overlap_agrees_with_a_pixel_count():
    a, b = index_fits(SAMPLE), index_fits(SAMPLE_2)
    shared = overlap(a.footprint, b.footprint)
    assert shared.area_deg2 > MIN_OVERLAP_DEG2, "the two sample files should overlap"
    # Independent check: map a grid of pixel centres of A through A's WCS and
    # B's inverse WCS (SIP included) and count those landing on B's pixels.
    wa = celestial_wcs(fits.getheader(SAMPLE, "IMAGE"))
    header_b = fits.getheader(SAMPLE_2, "IMAGE")
    wb = celestial_wcs(header_b)
    ny, nx = (fits.getheader(SAMPLE, "IMAGE")[k] for k in ("NAXIS2", "NAXIS1"))
    step = 4
    gx, gy = np.meshgrid(np.arange(step / 2 - 0.5, nx, step), np.arange(step / 2 - 0.5, ny, step))
    xb, yb = sky_to_pixel(wb, pixel_to_sky(wa, gx.ravel(), gy.ravel()))
    on_b = (
        (xb >= -0.5)
        & (xb <= header_b["NAXIS1"] - 0.5)
        & (yb >= -0.5)
        & (yb <= header_b["NAXIS2"] - 0.5)
    )
    assert shared.fraction_of_a == pytest.approx(on_b.mean(), abs=2e-3)
    assert a.native_time_as_time() == a.observation_time or a.native_time_scale != "utc"
