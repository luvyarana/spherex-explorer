# A9 Calibrated FITS Measurement Example

This example measures the background-subtracted flux inside a fixed
aperture on the original SPHEREx DR1 D2 science image of Ophelia.
It uses the August 3 exposure from the [Task 6 shortlist](task-06-observation-pairs.md).

From the repository root, with the locked Python environment available:

```bash
uv run --locked python scripts/measure_ophelia.py \
  data/raw/ophelia/level2_2025W31_2A_0552_1D2_spx_l2b-v27-2026-225.fits
```

| Field | Result |
| --- | --- |
| Observation | `2025W31_2A_0552_1` |
| Exposure midpoint | 2025-08-03 06:28:00.796 UTC |
| Input | Science HDU `IMAGE`, D2, DR1 |
| Target position | ICRS RA 38.222978°, Dec +12.247950°, using the Task 6 MOST prediction |
| Aperture | 2.5 native pixels, 20 pixels by center inclusion |
| Background | Mean of 171 passing pixels in a 5–9 pixel annulus, 0.423086 MJy/sr |
| Local pixel solid angle | 8.87509 × 10⁻¹⁰ sr from the celestial WCS |
| Background-subtracted aperture flux | 5.80688 mJy |
| Independent-pixel statistical uncertainty | 0.12345 mJy, 1σ |
| Total uncertainty | Unavailable |

The script permits finite science pixels with zero or SOURCE-only
flags. It converts the background-subtracted surface brightness to
flux using the local pixel solid angle. The statistical uncertainty
propagates pixel variances through the aperture sum and uncertainty
in the annulus mean, assuming independent pixels. If the variance
extension, units, shape, or selected values do not support that
calculation, the script reports this uncertainty as unavailable.

The measured flux is within the aperture. An aperture correction,
correlated pixel noise, sky modeling error, and instrument calibration
systematics are outside this example. The uncertainty estimate applies
to the stated aperture measurement. The target location comes from
the archive prediction used during Task 6.

The script prints input lineage, including the file SHA-256
`42583d0efe95e50e62e305eabc9c99c2f6abedb7dde5b389274a5de7104a6916`.
The reference run used Astropy 8.0.1 and NumPy 2.4.6 from the local
environment. The command above uses the project's locked environment.

[Full FITS product](https://irsa.ipac.caltech.edu/ibe/data/spherex/dr1/level2/2025W31_2A/l2b-v27-2026-225/2/level2_2025W31_2A_0552_1D2_spx_l2b-v27-2026-225.fits)
