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
