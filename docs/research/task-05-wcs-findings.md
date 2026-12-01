# Task 5 WCS Coordinate Research

Two SPHEREx Level 2 images round-trip pixel → sky → pixel to within
6.1 × 10⁻⁷ pixel everywhere on the detector, far inside the proposed
tolerance of 0.001 pixel. The conventions below are implemented in
`workers/reduction/spherex_reduction/wcs.py` and tested in `tests/test_wcs.py`.

## Files examined

Two consecutive exposures of one sequence on detector D2, pipeline version
l2b-v20 (not DR1). The [Task 4 audit](task-04-fits-structure.md) covers two DR1
(l2b-v27) files with the same WCS keywords.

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

For each file, 14,404 points (a 17-pixel grid plus the four corners) were sent
pixel → sky → pixel with Astropy 8.0.3. Astropy inverts the SIP distortion
iteratively, so this tests the full model.

| File | Maximum round-trip error (pixel) | In arcseconds |
| --- | ---: | ---: |
| 1D2 | 6.1 × 10⁻⁷ | about 4 × 10⁻⁶ |
| 2D2 | 5.3 × 10⁻⁷ | about 3 × 10⁻⁶ |

**Proposed tolerance: 0.001 pixel (about 0.006″).** This is three orders of
magnitude above the measured error and three orders below the scatter in the
Task 6 cross-epoch check (median 0.588″). It needs Sainy's agreement to become the
"agreed tolerance" in the task 5 acceptance criteria.

Synthetic tests cover what these two images do not: an image straddling RA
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

**Likely explanation of the 58-second offset.** The Task 6 Vesta check found
IRSA MOST times about 58 seconds earlier than the FITS midpoints. Half the
exposure span is 57.559 s, so MOST likely tabulates the exposure start
(`DATE-BEG`), not the midpoint. To confirm, compare MOST times with `DATE-BEG`
for the Vesta and Ophelia files. Until then, convert predictions to `DATE-AVG`
before comparing them with measured positions (tasks 21 and A12).

For comparisons with JPL ephemerides, convert UTC to TDB with Astropy
(`Time.tdb`); the code keeps the header's own scale and never relabels it.

## Open points

- Sainy to confirm the proposed 0.001-pixel tolerance.
- Repeat the round-trip check on a DR1 (l2b-v27) file. The WCS keywords match
  the Task 4 audit, but this measurement used l2b-v20 files.
- Confirm that MOST times are exposure starts, as above.
