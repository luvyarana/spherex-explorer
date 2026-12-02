# A1 findings: the scientific suitability gate

**Acceptance criterion:** evaluate browse, direct-source tracking,
differencing and measurement separately. Incompatible pairs never reach
subtraction. The selected fallback has a stable reason code.

**Code:** `workers/reduction/spherex_reduction/suitability.py`.
**Tests:** `tests/test_suitability.py` (11 on constructed exposures, and one
on the real l2b-v20 pair).

## Why a gate

Two SPHEREx images can always be subtracted, but the result is only
meaningful when both measure the same thing. SPHEREx sees a different
wavelength at each detector row, so two images of one patch of sky are
usually at different wavelengths. The plan (section 1.4) asks for every
pair to be judged before processing, one capability at a time, so a pair
that cannot be differenced can still be browsed, measured or tracked.

## How it decides

`summarize_exposure(path)` reads what the gate needs from one product: time,
detector, calibration identity (as A20), units, whether FLAGS and VARIANCE
are present, the usable-pixel mask (task 9 policy), the celestial WCS, the
wavelength map and the footprint (A10). `assess_pair(a, b, region=None)`
then decides:

| Capability | Needs | Reasons when refused |
| --- | --- | --- |
| `browse` | A readable image with a celestial WCS (every summary has one) | none |
| `measurement` | Calibrated units and FLAGS in each image | `uncalibrated_unit`, `no_flags` |
| `direct_tracking` | The above, VARIANCE in each, shared sky, two different times | also `no_variance`, `no_overlap`, `same_epoch` |
| `difference` | All of tracking, same detector and calibration, ≥ 50% of the sampled shared area usable in both, and the A20 passband rule met at every usable sampled point | also `different_detector`, `different_calibration`, `too_few_usable_pixels`, `wavelength_unavailable`, `passband_mismatch` |

The shared area is sampled on a 32-pixel grid of the first image, keeping
points that fall inside the second. A detector or calibration that cannot be
read counts as different. `region` (centre, radius in degrees) limits the
shared-area checks to a cutout: a full-frame difference usually fails the
passband rule, while a cutout around a target can pass it.

**Fallback.** The best allowed capability, in the order difference, direct
tracking, measurement, browse, with `fallback_reason` = the first reason
differencing was refused. Reasons are listed in a fixed order, so the same
pair always gives the same code. `to_dict()` gives the JSON form for the API
(a refused job's reason code, plan section on 409 and rejected states).

**Checked later, on the pixels:** PSF matching (Task 14) and residual
alignment (A11) can still close the difference path when the job runs.

## Results

**Real l2b-v20 pair** (1D2 and 2D2, 129 s apart), in 0.1 s:

| Check | Result |
| --- | --- |
| Shared sky | 11.42 deg², 3,840 sampled points |
| Usable in both | 94.2% |
| Passband compatible | 0% |
| Decisions | browse, measurement and direct tracking allowed; difference refused: `passband_mismatch` |
| Fallback | `direct_tracking`, reason `passband_mismatch` |

The two exposures point at nearly the same sky, but the second is shifted
along the detector's wavelength direction by about one bandwidth, so no
part of the shared area matches. This agrees with A19 and A20, which found
2.6% bandpass overlap for the star at the centre.

**Real DR1 M101 pair** (`0346_4D2` / `0584_2D2`, 448 h apart, both
detector 2, l2b-v27/7.0.5), the check Sainy proposed in her A1 review:

| Region | Sampled points | Usable in both | Passband compatible | Difference |
| --- | ---: | ---: | ---: | --- |
| Full shared sky (1.94 deg²) | 668 | 92.8% | 44.5% | refused, `passband_mismatch` |
| Within 0.25° of the nucleus | 66 | 89.4% | 64.4% | refused |
| Within 0.15° | 24 | 95.8% | 82.6% | refused |
| Within 0.10° | 10 | 100% | 100% | **allowed** |

Browse, measurement and direct tracking are allowed in every case. The
region option does what it is for: a target cutout can be differenced where
the full frame cannot. Within 0.1° there are too few isolated stars for the
later gates (Task 16 findings), so this pair still yields no difference
image.

**Constructed pairs** cover each reason on its own, a 6-row pointing shift
that keeps the passband, a 120-row shift that loses it everywhere, a cutout
where two opposite wavelength maps meet, unknown detectors, and reading
summaries from FITS files.

## Limits

- The 50% usable-pixel limit is provisional, like the A20 limits.
- Quality is judged on the sampled grid, not every pixel; a mask feature
  smaller than 32 pixels can be missed by the share, though it stays masked
  in processing.
- Images without a celestial WCS cannot be summarized (`summarize_exposure`
  raises); the caller reports them as unreadable.
