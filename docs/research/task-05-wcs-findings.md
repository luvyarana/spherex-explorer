# Task 5 WCS Coordinate Research

Four SPHEREx Level 2 images, two from pipeline l2b-v20 and two from DR1
(l2b-v27), round-trip pixel → sky → pixel to within 6.9 × 10⁻⁷ pixel
everywhere on the detector, far inside the agreed tolerance of 0.001
pixel. IRSA's MOST times are exposure starts, not midpoints. The
conventions below are implemented in
`workers/reduction/spherex_reduction/wcs.py` and tested in `tests/test_wcs.py`.

## Files examined

Two consecutive exposures of one sequence on detector D2, pipeline version
l2b-v20 (not DR1). The [Task 4 audit](task-04-fits-structure.md) covers two DR1
(l2b-v27) files with the same WCS keywords. Sainy repeated the round trip
and the timing check on two full DR1 frames of 171 Ophelia; see
[Task 6](task-06-observation-pairs.md#full-frame-dr1-wcs-and-timing-verification)
and the tables below.

| File | Exposure midpoint (UTC, `DATE-AVG`) |
| --- | --- |
| `level2_2025W17_4B_0001_1D2_spx_l2b-v20-2025-240.fits` | 2025-04-24 18:02:03.402 |
| `level2_2025W17_4B_0001_2D2_spx_l2b-v20-2025-240.fits` | 2025-04-24 18:04:12.333 |

The midpoints are 128.931 seconds apart, consistent with the roughly
129-second spacing of the exposure sequences in the
[Task 6 screening](task-06-observation-pairs.md).

## Coordinate conventions

| Item | Finding | How the code handles it |
| --- | --- | --- |
| Celestial frame | `RADESYS = ICRS`, no `EQUINOX` (ICRS has none) | `celestial_wcs` rejects any other frame |
| Projection | `RA---TAN-SIP` / `DEC--TAN-SIP` | Kept as is |
| Distortion | SIP polynomials of order 3 (`A`, `B`), with inverse terms of order 3 (`AP`, `BP`) | Kept; see the next section |
| Reference pixel | `CRPIX1 = CRPIX2 = 1020.5`, one-based, the detector centre | Zero-based pixel 1019.5 in code |
| Pixel origin | Zero-based in code: the first pixel's centre is (0, 0) | `pixel_to_sky` / `sky_to_pixel` |
| Axis order | x = FITS axis 1 (columns), y = FITS axis 2 (rows); arrays read `image[y, x]` | Documented in the module |
| Pixel scale | 6.134″ × 6.141″ (1D2) and 6.134″ × 6.144″ (2D2) at the reference pixel | Not hard-coded; read from each header |
| Orientation | The image is rotated about −155° from north-up | Never assume "up" is north |
| RA range | Returned in [0°, 360°) | Tested across the 0°/360° seam |
| Spectral WCS | Separate alternate WCS with key `W` (`WAVE-TAB`) for local wavelength | Not used here; the celestial WCS only |

## Distortion must not be ignored

Dropping the SIP terms and using plain TAN moves sky positions by a median of
10.3″ and 11.2″ across the two images, and by up to 65.6″ and 66.3″ near the
corners: about 11 pixels. Any code that builds a WCS by hand, or copies only the
TAN keywords, will mismatch detections across epochs by that much.

## Round-trip accuracy

Each file's points were sent pixel → sky → pixel with the helpers in
`wcs.py` (Astropy 8.0.3). Astropy inverts the SIP distortion iteratively,
so this tests the full model.

| File | Pipeline | Points | Maximum round-trip error (pixel) | In arcseconds |
| --- | --- | ---: | ---: | ---: |
| `2025W17_4B_0001_1D2` | l2b-v20 | 14,404 | 6.1 × 10⁻⁷ | about 4 × 10⁻⁶ |
| `2025W17_4B_0001_2D2` | l2b-v20 | 14,404 | 5.3 × 10⁻⁷ | about 3 × 10⁻⁶ |
| `2025W31_1A_0538_4D2` | DR1, l2b-v27 | 14,641 | 5.95 × 10⁻⁷ | about 4 × 10⁻⁶ |
| `2025W31_2A_0552_1D2` | DR1, l2b-v27 | 14,641 | 6.89 × 10⁻⁷ | about 4 × 10⁻⁶ |

The l2b-v20 rows use a 17-pixel grid plus the four corners; the DR1 rows,
measured by Sainy, use a 17-pixel grid that includes every detector edge.
The DR1 result closes the earlier open point that the measurement had only
been made on l2b-v20 files.

This checks that each WCS inverts consistently. It does not measure
absolute astrometry or how well two epochs register; those belong to
tasks 13 and A11.

**Agreed tolerance: 0.001 pixel (about 0.006″).** This is three orders of
magnitude above the measured error and three orders below the scatter in the
Task 6 cross-epoch check (median 0.588″). Luvya proposed it and Sainy agreed
on 1 December 2026, so it is the "agreed tolerance" in the Task 5 acceptance
criteria. `ROUND_TRIP_TOLERANCE_PIX` in `wcs.py` holds it.

Synthetic tests cover what these four images do not: an image straddling RA
0°/360° and an image containing the celestial pole both round-trip within the
same tolerance.

## Time conventions

| Item | Finding |
| --- | --- |
| Time scale | `TIMESYS = UTC` |
| Keywords | `DATE-BEG`, `DATE-AVG`, `DATE-END` (ISO), plus `MJD-AVG` |
| Exposure span | `DATE-END` − `DATE-BEG` = 115.118 s in both files, as in the Task 4 audit |
| `EXPTIME` | Absent |
| Epoch for positions | Use `DATE-AVG`, the exposure midpoint; `observation_midpoint` raises if it is missing |
| Consistency | `MJD-AVG` and `DATE-AVG` agree (60789.751428261 is 18:02:03.40 UTC) |

**MOST times are exposure starts (confirmed).** The Task 6 Vesta check found
IRSA MOST times about 58 seconds earlier than the FITS midpoints. Half the
exposure span is 57.559 s, which suggested that MOST tabulates the exposure
start (`DATE-BEG`). Sainy confirmed it on the two DR1 Ophelia files:

| File | `DATE-BEG` (UTC) | `DATE-AVG` (UTC) | MOST − `DATE-BEG` | MOST − `DATE-AVG` |
| --- | --- | --- | ---: | ---: |
| `2025W31_1A_0538_4D2` | 2025-07-30 21:07:24.387 | 2025-07-30 21:08:21.946 | −0.001 s | −57.560 s |
| `2025W31_2A_0552_1D2` | 2025-08-03 06:27:03.237 | 2025-08-03 06:28:00.796 | −0.001 s | −57.560 s |

`MJD-AVG` agrees with `DATE-AVG` within 0.3 ms in both files. So positions
predicted by MOST belong to the exposure start. Request predictions at
`DATE-AVG` (or shift them to it) before comparing them with measured
positions (tasks 21 and A12). For Ophelia in this pair, the mean rate is
1893.28″ ÷ 81.327 h = 23.28″ per hour, so the 57.56 s offset moves the
predicted position by 23.28 × 57.56 ÷ 3600 = 0.37″.

For comparisons with JPL ephemerides, convert UTC to TDB with Astropy
(`Time.tdb`); the code keeps the header's own scale and never relabels it.

## Status

All Task 5 acceptance criteria are met: known points round-trip within the
agreed tolerance on l2b-v20 and DR1 files, and the frame (ICRS), epoch
convention (`DATE-AVG`, the exposure midpoint) and time scale (UTC, from
`TIMESYS`) are explicit.

Closed on 1 December: the round trip on DR1 (l2b-v27) files and MOST times
being exposure starts (Sainy's DR1 checks), and the tolerance (agreed by
Sainy).
