# Task A19: wavelength-aware spectra

**Acceptance criterion:** sample metadata applies at the measured position;
missing coverage is explicit and gaps remain unfilled.

**Code:** `workers/reduction/spherex_reduction/spectra.py`.
**Tests:** `tests/test_spectra.py`, 7 tests (two on real files).

## Why position matters

SPHEREx detectors are linear variable filters: every pixel sees its own
wavelength. On detector 2 of the l2b-v20 files, the `WCS-WAVE` lookup gives
1.668 µm at y = 0, 1.337 µm at the centre and 1.101 µm at y = 2039, with
the bandwidth shrinking from 0.040 to 0.026 µm. A source observed in many
exposures lands at different pixels, so its samples fall at different
wavelengths, and together they form its spectrum.

## Method

| Part | Rule |
| --- | --- |
| Flux | A17 aperture photometry (`measure_fits_aperture`), in µJy, ePSF-corrected when requested |
| Wavelength | Central wavelength and bandwidth from the image's alternate WCS `W` (`WCS-WAVE`) at the **measured pixel**. SIP is removed first, as in A17 |
| Masked aperture | Kept as a sample with status `masked` and no flux. It still records its wavelength, because the position is on the image |
| Off the image | Kept as a sample with status `no_coverage`, with no flux and no wavelength |
| Bad input | Raised, not turned into a sample |
| Spectrum | Measured samples ordered by wavelength. Covered intervals are the merged bandpasses; gaps are listed, including uncovered ends of a wanted range. Nothing is interpolated or filled |

The statuses match `source_measurement.value_status` (v2.1), so samples can
be stored directly.

## Results

**Real l2b-v20 pair**, with one bright star:

| Exposure | Measured pixel | Wavelength (µm) | Bandwidth (µm) | Flux (µJy) |
| --- | --- | ---: | ---: | ---: |
| 1D2 | (907.6, 909.2) | 1.3685 | 0.0329 | 31,143 ± 199 |
| 2D2 | (907.3, 793.8) | 1.4009 | 0.0337 | 30,938 ± 199 |

- **Wavelength:** each sample's value equals the lookup at its own measured
  pixel, and differs from the image-centre value. The two exposures are
  0.032 µm apart; their bandpasses overlap, so the spectrum covers 1.352 to
  1.418 µm with no gap.
- **Edge cases:** a position far off the image gives `no_coverage`. A
  flagged pixel gives a `masked` sample at 1.352 µm with no flux.

**Assembly** (constructed samples): ordering, merging of touching bandpasses,
explicit gaps, uncovered ends of a wanted range, masked samples covering
nothing, and repeated wavelengths kept as separate samples.

## Limits

- The `WCS-WAVE` values are the embedded preview calibration. As the A17
  notes say, quantitative spectral comparison (A20) needs the dedicated
  spectral calibration product and response provenance.
- The 0.7% flux difference between the two exposures is within 1σ of each
  measurement's uncertainty combined. A20 decides when samples at different
  wavelengths may be compared.
