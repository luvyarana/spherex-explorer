# A20 findings: when spectral epochs may be compared

**Acceptance criterion:** incompatible response or calibration blocks
quantitative comparison; separate spectra are still available when valid.

**Code:** `workers/reduction/spherex_reduction/spectral_comparison.py`.
**Tests:** `tests/test_spectral_comparison.py` (21 on constructed
measurements, and 3 shared fixtures on the real l2b-v20 products).

## Why a rule is needed

SPHEREx sees a different wavelength at each detector row (A19). Two images
of one source therefore measure it at different wavelengths unless it lands
on nearly the same row. A difference between two such measurements can be
the source's colour, not a change in the source. Light curves (A21) and
cross-epoch spectra (here) need one rule for when two numbers measure the
same thing. It was agreed with Sainy on PR #17, and A21 will call this
function instead of using explicit passband keys.

## The rule

`compatibility(a, b)` returns every reason that blocks a comparison:

| # | Requirement | Reason when it fails |
| --- | --- | --- |
| 1 | Both measured (`value_status`) | `not_measured` |
| 2 | Same detector (IMAGE `DETECTOR`) | `different_detector` |
| 3 | Same calibration: product version from the file name and pipeline `VERSION`, e.g. `l2b-v20/6.4+psffix1` | `different_calibration` |
| 4 | Same unit, method, aperture radius and ePSF correction | `different_unit`, `different_method`, `different_aperture`, `different_epsf_correction` |
| 5 | Both wavelengths from the measured pixel (`local_response`) | `wavelength_not_local` |
| 6 | Bandpasses overlap by at least **80%** of the narrower one | `insufficient_overlap` |
| 7 | Bandwidths differ by at most **10%** of the narrower one | `bandwidth_mismatch` |

The two limits are provisional. Each result also reports the overlap, the
bandwidth difference, the fractional wavelength offset |Δλ|/λ and the
response used. A source with spectral slope α changes by about
|α|·Δλ/λ between the two wavelengths: up to about 1% at the overlap limit
for |α| ≤ 2. The response is the products' embedded preview calibration
(`WCS-WAVE`) until the dedicated spectral calibration product is used.

`compare(a, b)` gives the flux difference, its uncertainty (independent
errors in quadrature) and its significance, only for a compatible pair.

`compare_spectra(first, second)` matches two spectra sample by sample, each
sample at most once, closest overlap first. It compares only compatible
matches, lists every unmatched sample (each spectrum stays valid on its
own), and reports the matched wavelength support: where both spectra can
be compared. Nothing is interpolated.

## Shared regression fixtures (agreed with Sainy)

| Fixture | Data | Result |
| --- | --- | --- |
| Compatible | Real 1D2 lookup at (1000, 1000) and (1000, 1005): 1.34301 and 1.34162 µm, bandwidths 0.03241 and 0.03238 µm | Compatible: 95.8% overlap, 0.10% bandwidth difference, Δλ/λ = 0.10% |
| Incompatible calibration | The same pair with one calibration set to `l2b-v21` | Only `different_calibration`; the wavelengths still match |
| Insufficient overlap | The A19 star in 1D2 (1.3685 µm) and 2D2 (1.4009 µm) | Only `insufficient_overlap`: 2.6% overlap, Δλ/λ = 2.3% |

Sainy's DR1 M101 shortlist pairs pass the bandpass limits (91.45% and
91.34% overlap), but both epochs are masked with the current aperture
settings, so they would give `not_measured`. She keeps them for a full-frame
check on an isolated star.

## Limits

- A real compatible pair of *measured* epochs is still needed: the
  compatible fixture uses the real lookup with constructed fluxes.
- The 80% and 10% limits should be checked once such a pair exists: the
  colour term at the limit can exceed the error of a bright star (0.64%
  for the A19 star).
- Uncertainties are combined as independent. Two measurements from one
  exposure, or sharing a calibration error, would need their covariance.
