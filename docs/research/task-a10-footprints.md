# Task A10: footprints and observation metadata

**Acceptance criterion:** known overlaps are found, including sky coordinates
crossing RA zero; native time and scale remain recoverable.

**Code:**
- `workers/reduction/spherex_reduction/footprint.py`: footprints, exact
  overlap and an in-memory index;
- `workers/reduction/spherex_reduction/observation_index.py`: one metadata
  record per product.

**Tests:** `tests/test_footprint.py`, 47 tests.

## What a footprint is

A footprint is the outline of an image on the sky. Its vertices are points on
the outer edges of the edge pixels, mapped through the image's WCS with SIP
distortion included (the Task 5 helpers). All geometry uses 3-D unit vectors,
never raw RA/Dec numbers, so an image crossing RA 0/360 or covering a pole
needs no special case.

SPHEREx edges are not straight on the sky. On the two local l2b-v20 exposures,
the middle of each long side bows up to 46″ (7.5 pixels) away from the great
circle through its corners; the short sides bow about 4″. One side bows
outwards and the opposite one inwards, so the outline is slightly
**non-convex**. The code therefore:

- samples each side at 16 points, joined by great-circle arcs;
- does not assume convexity. It requires the weaker property that every
  vertex is visible from the image centre ("star-shaped"), which a detector
  outline always has, and refuses any footprint without it.

| Points per side | Area of 1D2 (deg²) | 1D2 area covered by 2D2 |
| ---: | ---: | ---: |
| 1 (corners only) | 12.11723 | 94.3327% |
| 4 | 12.10770 | 94.3228% |
| **16 (default)** | **12.10711** | **94.3223%** |
| 64 | 12.10707 | 94.3223% |

With 16 points per side, the area is within 3 × 10⁻⁶ of the 64-point value
and the overlap fraction within 4 × 10⁻⁷.

## How overlap is found

1. **Bounding caps.** Each footprint stores its centre and the largest
   angle from the centre to a vertex (2.48° for SPHEREx). Two footprints can
   only overlap if the angle between their centres is at most the sum of the
   radii. This one vectorised test discards almost every pair.
2. **Exact test.** The surviving pairs are projected with the gnomonic
   projection, centred between the two footprints. It maps great circles to
   straight lines, so the projected edges are exactly the spherical ones,
   not an approximation.
3. **Clipping.** One footprint is cut into triangles fanning out from its
   centre; the other is clipped against each triangle.
4. **Area.** The pieces are mapped back to the sphere and their solid angles
   added. The result is a true sky area in deg², with each image's covered
   fraction.

Overlaps below 10⁻⁶ deg² (about a third of a pixel) count as "touching", not
overlapping (`MIN_OVERLAP_DEG2`).

## Results

**Exact cases.** Two undistorted TAN images that share a tangent point are
rectangles in the same gnomonic plane, so their overlap has a closed-form
solid angle. The tests compare against it:

| Case | Agreement |
| --- | --- |
| Area of one image, at four positions including the north pole and 1° from the south pole | 10⁻¹⁰ relative |
| 4 partial overlaps × 4 positions: ordinary sky, straddling RA 0, straddling the north pole, at the south pole | 10⁻⁹ relative |
| A 1-pixel strip | found, 10⁻⁹ relative |
| Shared edge | below the threshold, not reported |
| 1-pixel gap | exactly 0 |

**Invariance.** A pair moved anywhere on the sky (a random rotation, a
rotation to the pole, a rotation to RA 0) keeps its overlap to 10⁻⁹. A pair
straddling RA 0 matches the same pair placed at RA 180.

**The index.** 236 footprints were spread over the whole sky, with clusters
at RA 0 and the north pole. `FootprintIndex.pairs()` finds exactly the same
1,489 overlapping pairs as testing all 27,730 pairs one by one. In a second
set of 146 footprints, `covering()` finds exactly the footprints containing
each of 204 test points, including points at RA 0 and both poles.

**Real data.** The two local exposures `2025W17_4B_0001_1D2` and `…_2D2`
(same detector, taken 2 minutes apart) are a known overlap:

- the footprint method says 2D2 covers **94.322%** of 1D2 (11.42 deg²);
- an independent count agrees at **94.314%**. It maps every 4th pixel of
  1D2 through 1D2's WCS and 2D2's inverse WCS and counts those landing on
  2D2. The difference is within the 4-pixel grid's resolution;
- the footprint area, 12.107 deg², equals 2040² pixels times the 6.137″ ×
  6.142″ pixel size;
- indexing both files takes 18 ms (headers only), and one exact overlap
  takes about 4 ms.

This test runs when `SPHEREX_SAMPLE_FITS` and `SPHEREX_SAMPLE_FITS_2` point
to two overlapping files.

## Observation metadata and native time

`index_fits(path)` reads only the IMAGE header and returns an
`ObservationRecord`:

| Field | Source |
| --- | --- |
| `archive_id` | File name without `.fits` (schema decision 1); anything not `level2_…` is refused |
| `observation_time` | `DATE-AVG` (exposure midpoint), converted to UTC |
| `native_time` | `DATE-AVG` text exactly as in the header |
| `native_time_scale` | `TIMESYS` in lower case (`utc` for every SPHEREx file seen so far) |
| `obsid`, `detector`, `exposure_s` | `OBSID`, `DETECTOR`, `XPOSURE` |
| `footprint`, centre RA/Dec | As above |

`observation_row()` gives the values for the `observation` columns, and
`native_time_as_time()` rebuilds the original time from the two stored text
fields alone. The tests cover:

- a UTC header: the native and normalized times are identical;
- a TDB header: `observation_time` is the UTC equivalent, while the native
  text and scale give back the original TDB time to the microsecond;
- microsecond precision surviving the `timestamptz` column;
- a missing `DATE-AVG`, which is an error rather than a silent fallback to
  another keyword.

## Storing footprints in the database (proposal, to agree)

`spatial_footprint.sky_region` is a PostgreSQL `polygon` of (RA, Dec) pairs,
which treats the sky as flat. The column comment in `schema.sql` already
warns that it breaks at RA 0/360 and the poles. A footprint straddling RA 0
would come out as a polygon 360° wide.

Proposal for a later migration (v2.2):

- Store the vertices as two `double precision[]` columns (RA and Dec, in
  order). Also store the centre as a unit vector (`cx`, `cy`, `cz`) and the
  cap radius in degrees.
- **Database prefilter:** `cx*:x + cy*:y + cz*:z >= cos(radians(radius + :r))`
  returns the candidates, with no extension needed.
- **Exact test:** done in Python with `footprint.py`, the code tested above.
- **Retire `sky_region`**, or keep it only for display.

pgSphere or PostGIS would give true spherical indexes inside the database,
but both are extensions, which the schema has avoided so far. At project
scale (thousands of images), the in-memory index is fast enough.

## Limits

- `FootprintIndex` lives in memory, and each query tests every stored cap
  with one vectorised operation. This is fine for thousands of images;
  millions would need a spatial index (HEALPix cells or a database index).
- Footprints with a bounding cap of 60° or more are refused. SPHEREx images
  are 2.5°.
- A `DATE-AVG` exactly on a leap second cannot be turned into a Python
  `datetime` for the database row; Astropy keeps it correctly.

## Status

Footprints, overlap search and metadata records are done and tested. Two
things remain:

1. The storage decision above, to agree with Sainy.
2. Wiring `index_fits` into ingest after the downloader (A5) stores a file.
