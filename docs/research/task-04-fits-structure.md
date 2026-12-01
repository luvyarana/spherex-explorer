# Task 4 FITS Structure Analysis

Two full SPHEREx DR1 Level 2 spectral images from detector D2 cover the M101
reference position (ICRS RA 210.80227°, Dec +54.34895°). Both passed Astropy FITS
structure verification. The results below apply to these two files.

| Observation ID | Start (UTC, FITS DATE-BEG) | Midpoint (UTC, FITS DATE-AVG) | SHA-256 |
| --- | --- | --- | --- |
| `2025W19_2B_0346_1` | 2025-05-10 17:04:37.741 | 2025-05-10 17:05:35.300 | `fba39ecd1930274aea655a744287908d6d677daeec59c8efe1ebbcffb844be90` |
| `2025W20_2D_0065_1` | 2025-05-15 20:59:51.768 | 2025-05-15 21:00:49.327 | `aeb303ed43da9719f8fbebb1f8c1e4ab14d4d2f6aacfc0f5a899d2e424ac2278` |

Full archive products: [May 10](https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/2025W19_2B/l2b-v27-2026-198/2/level2_2025W19_2B_0346_1D2_spx_l2b-v27-2026-198.fits) and
[May 15](https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/2025W20_2D/l2b-v27-2026-198/2/level2_2025W20_2D_0065_1D2_spx_l2b-v27-2026-198.fits).

## HDU inventory

Both files have the same seven HDUs.

| HDU | Structure | Meaning |
| --- | --- | --- |
| 0 `PRIMARY` | Header only, `NAXIS=0` | Product metadata |
| 1 `IMAGE` | 2040 × 2040 float32, MJy/sr | Science image |
| 2 `FLAGS` | 2040 × 2040 integer, unitless | Pixel quality bitmask |
| 3 `VARIANCE` | 2040 × 2040 float32, (MJy/sr)² | Pixel variance |
| 4 `ZODI` | 2040 × 2040 float32, MJy/sr | Zodiacal light model |
| 5 `EPSF` | Binary table, 441 rows, 33 × 33 kernel per row | Effective PSF grid with detector positions and wavelength metadata |
| 6 `WCS-WAVE` | Binary table, one row, 11 × 11 grid of two spectral values | Lookup table for local wavelength and bandwidth |

The science array has two spatial axes. FITS axis 1 is x, axis 2 is y, and
the NumPy array is indexed as `[y, x]`. There is one science plane per
file. If the application uses `primary` as its default selector, resolve
that selector to the named `IMAGE` extension for these products.

`IMAGE` and `VARIANCE` each have 193 nonfinite pixels on May 10 and 121 on
May 15. No finite variance values were zero or negative. The flag arrays
contain multiple bit values. Selecting which bits invalidate a given
operation requires the release flag definitions and is pending. The
`EXPTIME` keyword is absent from both science headers. Keep the native
`DATE-BEG`, `DATE-END`, `DATE-AVG`, and `TIMESYS=UTC` metadata. The
start-to-end span is 115.118 seconds in each file.

## WCS handoff and spectral comparison

The science headers specify ICRS and celestial `RA---TAN-SIP` /
`DEC--TAN-SIP`. I used Astropy 8.0.1 to transform the target into
zero-based pixels and evaluate the alternate spectral WCS (key `W`)
against the full HDU list. As in the [IRSA tutorial](https://caltech-ipac.github.io/irsa-tutorials/spherex-cutouts/),
SIP is retained for celestial WCS and cleared on the spectral WCS object.

| Observation | Target pixel (x, y) | Local wavelength (µm) | Local bandwidth (µm) |
| --- | --- | --- | --- |
| May 10 | (1782.921, 474.498) | 1.506421 | 0.036953 |
| May 15 | (1114.457, 1576.606) | 1.193836 | 0.028848 |

Both positions are on the science arrays. The local central wavelengths
differ by about 0.313 µm. These are useful layout samples, but the
wavelengths at M101 make them unsuitable as a matched-passband pair
for subtraction there. Task 5 should verify WCS round trips across the
image against an agreed tolerance. Full flag policy, EPSF use and
other product families remain outside this sample audit.
