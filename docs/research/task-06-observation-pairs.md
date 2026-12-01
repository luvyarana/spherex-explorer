# Task 6 Observation Pair Selection

## Initial screening for M101

The [Task 4 FITS audit](task-04-fits-structure.md) verifies that both full
SPHEREx DR1 Level 2 D2 images cover the M101 reference position
(ICRS RA 210.80227°, Dec +54.34895°).

| IRSA observation ID | Exposure midpoint (UTC) | Target pixel (x, y, zero-based) | Local wavelength (µm) | Local bandwidth (µm) |
| --- | --- | --- | ---: | ---: |
| `2025W19_2B_0346_1` | 2025-05-10 17:05:35.300 | (1782.921, 474.498) | 1.506421 | 0.036953 |
| `2025W20_2D_0065_1` | 2025-05-15 21:00:49.327 | (1114.457, 1576.606) | 1.193836 | 0.028848 |

**Decision.** Exclude this pair from matched-passband subtraction at M101.
The exposure midpoints are 5 days, 3 hours, 55 minutes, and 14.027 seconds
apart, and the local central wavelengths differ by 0.312585 µm, substantially
more than either local bandwidth.

Coverage is verified at the reference coordinate. The extent of usable
shared coverage, target-pixel quality, and motion feasibility still need
evaluation for any shortlisted pair. No moving target or centroid precision
estimate has been established for this screening.

## Expanded screening of the May 10 and May 15 sequences

I screened all four D2 exposures from each of the two selected sequences.
The original exposures were checked as full FITS files. For the six
additional exposures, I used [IRSA cutouts](https://irsa.ipac.caltech.edu/data/SPHEREx/docs/cutout_tool.html)
centered on the same M101 coordinate with `size=0.1` degrees. The
[IRSA archive query](https://irsa.ipac.caltech.edu/SIA?COLLECTION=spherex_dr1&POS=circle+210.80227+54.34895+0.000001&RESPONSEFORMAT=HTML)
provides the full product links. Wavelength and bandwidth were evaluated
at the target using the alternate spectral WCS, as in the Task 4 audit.

| IRSA observation ID | Exposure midpoint (UTC) | Local wavelength (µm) | Local bandwidth (µm) |
| --- | --- | ---: | ---: |
| `2025W19_2B_0346_1` | 2025-05-10 17:05:35.300 | 1.506421 | 0.036953 |
| `2025W19_2B_0346_2` | 2025-05-10 17:07:44.231 | 1.542886 | 0.037654 |
| `2025W19_2B_0346_3` | 2025-05-10 17:09:53.161 | 1.580191 | 0.038215 |
| `2025W19_2B_0346_4` | 2025-05-10 17:12:02.092 | 1.618063 | 0.038835 |
| `2025W20_2D_0065_1` | 2025-05-15 21:00:49.327 | 1.193836 | 0.028848 |
| `2025W20_2D_0065_2` | 2025-05-15 21:02:58.259 | 1.222354 | 0.029394 |
| `2025W20_2D_0065_3` | 2025-05-15 21:05:07.189 | 1.251695 | 0.030035 |
| `2025W20_2D_0065_4` | 2025-05-15 21:07:16.119 | 1.281404 | 0.030713 |

All eight target positions had finite science values and finite positive
variance at the nearest pixel. Each nearest pixel had raw flag
`0x00200000`. Suitability under the release-specific flag policy remains
unverified.

**Result.** All 16 cross-date combinations from these two sequences are
excluded for matched-passband subtraction at M101. Even the closest
pair, `0346_1` and `0065_4`, differs by 0.225017 µm in central wavelength.
Other observation sequences remain candidates. The final shortlist
still requires verification of usable shared coverage, WCS, and motion
feasibility for a chosen moving target.

## Provisional shortlist from later dates

I added eight DR1 D2 cutouts from the May 24, 26, and 29 archive results,
using the same M101 coordinate, cutout size, and wavelength method as
above. This gives 16 exposures and 100 cross-date combinations. As an
initial screen, I approximated each band by its central wavelength plus
or minus half its local bandwidth. Seven combinations overlapped by this
measure. The table lists them in descending order of overlap.

| Earlier observation | Later observation | Central wavelength gap (µm) | Approximate overlap (µm) | Midpoint separation (days) |
| --- | --- | ---: | ---: | ---: |
| `2025W19_2B_0346_4` | `2025W22_1B_0584_2` | 0.003462 | 0.035514 | 18.682 |
| `2025W19_2B_0346_3` | `2025W22_1B_0584_1` | 0.003395 | 0.034904 | 18.682 |
| `2025W21_2C_0401_4` | `2025W22_1B_0129_1` | 0.028463 | 0.006007 | 1.831 |
| `2025W19_2B_0346_3` | `2025W22_1B_0584_2` | 0.034409 | 0.004257 | 18.683 |
| `2025W19_2B_0346_2` | `2025W22_1B_0584_1` | 0.033911 | 0.004108 | 18.683 |
| `2025W19_2B_0346_1` | `2025W22_1B_0129_2` | 0.035551 | 0.001004 | 16.037 |
| `2025W20_2D_0065_4` | `2025W21_2C_0401_1` | 0.030670 | 0.000446 | 9.032 |

Advance the two May 10–May 29 pairs to the next check. The other five
combinations have much smaller approximate overlap. The proxy ranks
candidates and leaves the response-curve and calibration checks open.

All eight new target pixels had finite science values and positive finite
variance. Usable shared coverage still requires a quality-mask check
over a region, with the WCS validated under Task 5. M101 is the pointing
reference for this screen. A moving target or expected rate and a
centroid precision estimate are still needed for a motion feasibility
decision.

## Shared coverage near M101

For the two leading May 10–May 29 pairs, I sampled a 41 × 41 sky grid
centered on M101, extending 100 arcseconds in each direction with a
5-arcsecond step. I projected the same sky positions into each cutout
with its celestial TAN-SIP WCS and sampled the nearest native pixel.
These counts describe sampled sky positions within this grid.

The screening mask required finite science data, finite positive
variance, and flags of either zero or SOURCE-only (bit 21). IRSA
identifies SOURCE as a known-source marker that may be nominal depending
on the operation. This screen excludes every other set bit. A separate
check requires zero flags to show the effect of excluding SOURCE pixels.
[IRSA flag definitions](https://irsa.ipac.caltech.edu/onlinehelp/spherex/spherex/sp.html)

| Pair | In both cutouts | Finite science and positive variance in both | Pass screening mask in both | Zero flags in both |
| --- | ---: | ---: | ---: | ---: |
| `0346_4` / `0584_2` | 1681/1681 | 1681/1681 | 1644/1681 (97.80%) | 0/1681 |
| `0346_3` / `0584_1` | 1681/1681 | 1681/1681 | 1514/1681 (90.07%) | 0/1681 |

`0346_4` / `0584_2` remains the lead pair by approximate passband overlap
and shared coverage under this mask. Every sampled pixel in these four
cutouts has SOURCE set, so these counts do not establish usable
source-free background for subtraction near M101. They also do not
verify cross-epoch image registration.

For an independent, equal per-epoch centroid uncertainty of σ arcsec
along the direction of motion, the displacement uncertainty is √2 × σ.
At a provisional 3σ threshold over 18.682 days, the minimum detectable
rate would be approximately 0.227 × σ arcsec/day, before adding
registration uncertainty. Applying this estimate requires a moving
target or expected rate, a measured centroid precision, and Task 5 WCS
validation.

## Preliminary cross-epoch position check

I used the existing cutouts to estimate the scale of apparent positional
offsets among candidate reference peaks. In each cutout I found local
maxima in a 7 × 7 pixel window. I kept peaks at least five pixels from
an edge whose full 7 × 7 stamp passed the coverage mask. I subtracted
the median of stamp pixels at radius ≥3 pixels, required the peak
signal to exceed ten times the square root of its variance, and used
nonnegative background-subtracted weights inside a radius of 2.5 pixels
to estimate the centroid. This is a peak-selection rule, not a
measurement of integrated source signal-to-noise.

I transformed the centroids with each cutout's celestial WCS and kept
mutual nearest-neighbor matches separated by less than 3 arcseconds.
For each pair I subtracted the component-wise median east/north offset
and summarized the remaining radial offsets.

| Pair | Peaks per epoch | Matches | Median east/north offset (arcsec) | Median radial residual (arcsec) |
| --- | ---: | ---: | ---: | ---: |
| `0346_4` / `0584_2` | 7 / 7 | 6 | −0.187 / +0.523 | 0.588 |
| `0346_3` / `0584_1` | 7 / 3 | 2 | +1.414 / −0.505 | 0.332 |

The leading pair's largest residual was about 2.74 arcseconds, which
corresponds to about 0.15 arcsec/day over 18.682 days. This is a scale
comparison only. It combines centroid scatter, WCS differences and
possible matching errors. The small sample and the 3-arcsecond match
cutoff limit what it can establish. The runner-up's two matches are
insufficient for a comparative precision estimate.

The lead pair is suitable for further testing. Task 5 WCS validation,
independent reference-source matches, and a specified moving object or
expected motion rate are required before deciding motion feasibility.

## Known-object check with 4 Vesta

An [IRSA MOST search for Vesta](https://irsa.ipac.caltech.edu/cgi-bin/MOST/nph-most?catalog=spherex&input_type=name_input&obj_name=20000004&obs_begin=2025+08+01&obs_end=2025+08+31&output_mode=Regular)
returned eight DR1 image matches in August 2025. I selected two D6
exposures at different times for a first check. MOST's tabulated
positions are predictions. Their separation is 636.17 arcseconds in
13.05 hours, or about 48.75 arcseconds per hour.

| Exposure | MOST time (UTC) | Predicted ICRS RA, Dec (deg) | Local wavelength (µm) | Local bandwidth (µm) | Core pixels passing screen |
| --- | --- | --- | ---: | ---: | ---: |
| `2025W32_1A_0105_1D6` | 2025-08-04 11:04:03.539 | 222.866022, −11.907528 | 4.647436 | 0.036586 | 0/19 |
| `2025W32_1A_0225_1D6` | 2025-08-05 00:07:01.931 | 223.024527, −11.992267 | 4.677170 | 0.036901 | 1/16 |

Both full FITS files passed the Astropy structure check. Both predicted
sky positions are on both science arrays. In a 5 × 5 window around
the other epoch’s prediction, the peak was only 0.74 MJy/sr on
August 4 and 0.97 MJy/sr on August 5.

The brightest image pixel within four pixels of each prediction is
within one pixel of the predicted position and exceeds 1,100 MJy/sr
against a local background of about 1 MJy/sr. These are bright features
consistent with Vesta. Both brightest pixels have BLOOM and OUTLIER
set, as defined in the [IRSA flag guide](https://irsa.ipac.caltech.edu/onlinehelp/spherex/spherex/sp.html).
The first also has OVERFLOW, while the second has TRANSIENT and
SUR_ERROR. Within 2.5 pixels of the predicted position, the same
conservative mask used for M101 leaves zero or one usable pixel.
The MOST times are about 58 seconds earlier than the FITS exposure
midpoints, so this check uses the positions as tabulated and does
not attempt a midpoint astrometric fit.

The local central wavelengths differ by 0.029735 µm. The approximate
interval overlap is 0.007009 µm, about 19% of the narrower bandwidth.
This pair demonstrates a bright moving-object candidate but is unsuitable
as the clean Vesta validation pair for quantitative centroiding,
photometry, or matched-passband subtraction under this screen.

[August 4 full FITS](https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/2025W32_1A/l2b-v27-2026-226/6/level2_2025W32_1A_0105_1D6_spx_l2b-v27-2026-226.fits) ·
[August 5 full FITS](https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/2025W32_1A/l2b-v27-2026-226/6/level2_2025W32_1A_0225_1D6_spx_l2b-v27-2026-226.fits)

## Direct motion benchmark with 171 Ophelia

The [SPHEREx science team](https://www.hou.usra.edu/meetings/lpsc2026/pdf/1833.pdf#page=2)
has measured Ophelia in mission data. An [IRSA MOST search](https://irsa.ipac.caltech.edu/cgi-bin/MOST/nph-most?catalog=spherex&input_type=name_input&obj_name=20000171&obs_begin=2025+05+01&obs_end=2025+11+01&output_mode=Regular)
returned 129 matching image rows for May through October 2025. I
screened 14 D2 exposures with the predicted target within 1.55 degrees
of the image center. The following DR1 pair combines clean peak pixels,
usable target cores, and the closest local wavelengths among the
different-date D2 pairs with clean peaks in that subset.

| Exposure | MOST time (UTC) | Predicted ICRS RA, Dec (deg) | Fitted ICRS RA, Dec (deg) | Core pixels passing mask | Wavelength / bandwidth (µm) |
| --- | --- | --- | --- | ---: | ---: |
| `2025W31_1A_0538_4D2` | 2025-07-30 21:07:24.386 | 37.702383, 12.115169 | 37.702474, 12.115217 | 20/21 | 1.251589 / 0.029967 |
| `2025W31_2A_0552_1D2` | 2025-08-03 06:27:03.236 | 38.222978, 12.247950 | 38.223216, 12.247938 | 20/20 | 1.282172 / 0.030778 |

I used 0.1-degree IRSA cutouts centered independently on each MOST
prediction. Both passed the FITS structure check. Peak pixels had only
the SOURCE flag. The core mask uses the same 2.5-pixel radius and
finite-data, positive-variance, zero-or-SOURCE rules as the Vesta check.
For the centroids I fitted a variance-weighted, axis-aligned Gaussian
with a constant background to passing pixels within four pixels
of each prediction. The fitted centroids are 0.37 and 0.84 arcseconds
from the tabulated predictions.

Over 81.33 hours the fitted positions are separated by 1893.73 arcseconds
(31.56 arcminutes), compared with 1893.28 arcseconds predicted by MOST.
The 0.45 arcsecond difference is descriptive. This was a
prediction-centered test using a simple centroid model. It leaves blind
recovery, independent WCS validation, and astrometric error calibration
open. Each cutout samples a different patch, so shared usable full-frame
coverage has not been measured here.

**Decision.** Advance this pair as a direct-source motion benchmark.
The local wavelength gap is 0.030583 µm and the center ± half-bandwidth
intervals fall about 0.000211 µm short of overlapping. Keep this pair
out of matched-passband subtraction pending a separate spectral
compatibility check.

[July 30 full FITS](https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/2025W31_1A/l2b-v27-2026-222/2/level2_2025W31_1A_0538_4D2_spx_l2b-v27-2026-222.fits) ·
[August 3 full FITS](https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/2025W31_2A/l2b-v27-2026-225/2/level2_2025W31_2A_0552_1D2_spx_l2b-v27-2026-225.fits)

## Full-frame DR1 WCS and timing verification

I ran the [Task 5 WCS helpers](task-05-wcs-findings.md) on the two full
Ophelia files. Each pixel-to-sky-to-pixel check sampled 14,641 positions
on a 17-pixel grid including all detector edges. Both passed the Task 5
proposed numerical tolerance of 0.001 pixel. This tests coordinate
inversion within each WCS. Absolute astrometry and cross-epoch
registration require separate validation.

| FITS observation ID | Maximum round-trip error (pixel) | FITS start (UTC) | FITS midpoint (UTC) |
| --- | ---: | --- | --- |
| `2025W31_1A_0538_4` | 5.95 × 10⁻⁷ | 2025-07-30 21:07:24.387 | 2025-07-30 21:08:21.946 |
| `2025W31_2A_0552_1` | 6.89 × 10⁻⁷ | 2025-08-03 06:27:03.237 | 2025-08-03 06:28:00.796 |

For both files the MOST timestamp is 1 ms earlier than FITS
`DATE-BEG` and 57.560 seconds earlier than `DATE-AVG`. `MJD-AVG` agrees
with `DATE-AVG` within 0.3 ms. These rows confirm that the MOST time
matches exposure start to the tabulated precision. For astrometric
residuals, get predictions at the FITS midpoints. The earlier
comparison used the positions tabulated by MOST at the listed
times, so its sub-arcsecond agreement is descriptive.

Both predicted sky positions are within both full frames. In 5 × 5
native-pixel windows centered at those predictions, 24 or 25 pixels
passed the finite-science, positive-variance, zero-or-SOURCE screen.
At the prediction for the corresponding epoch, the peak was 4.971
and 3.821 MJy/sr, respectively. At the other epoch's prediction the
peak was 0.614 and 0.462 MJy/sr, respectively. This confirms usable
shared coverage in the two target neighborhoods. The pair remains a
direct-source motion benchmark. See the full-frame recovery check below.

## Full-frame source recovery

I generated a detection list for each full image before evaluating any
Ophelia prediction. I kept finite IMAGE data, positive finite VARIANCE,
and zero or SOURCE-only FLAGS. For background estimation only, I filled
excluded pixels with the frame-wide median of passing pixels and
applied an 11 × 11 median filter. I divided the background-subtracted
signal by the square root of variance at passing pixels. I retained
7 × 7 local maxima with peak signal at least ten times the pixel noise
and excluded the outer four pixels of each frame. I converted the
integer pixel centers to sky positions using the Task 5 helper.

| Exposure | Full-frame detections | Distance from nearest detection to same-epoch MOST position | Distance to nearest detection at other epoch's MOST position |
| --- | ---: | ---: | ---: |
| `2025W31_1A_0538_4` | 12,848 | 0.404 arcsec | 30.868 arcsec |
| `2025W31_2A_0552_1` | 13,835 | 2.612 arcsec | 52.697 arcsec |

The two nearest same-epoch peak pixels had signal-to-pixel-noise ratios
of 57.9 and 51.3. Their sky positions are separated by 1895.08 arcseconds
(31.58 arcminutes), compared with 1893.28 arcseconds between the MOST
predictions. The detection step was independent of the predictions.
The association was checked afterward against MOST. The measured shift
here uses integer peak pixels, and MOST positions refer to the exposure
starts. These results support choosing the pair for direct-source motion
testing. They leave blind cross-epoch association, midpoint ephemerides,
and calibrated astrometric uncertainties to later validation.
