# Task 10 astronomical preprocessing

The preprocessing step reads aligned IMAGE, VARIANCE and FLAGS planes and uses
the flag definitions in the file. It estimates a constant sky level as the
median of valid pixels after excluding pixels marked SOURCE. Source pixels can
remain valid for measurements. Rejected pixels have NaN science values and
zero weight. The input science array is preserved.

## Verification

The synthetic fixture must recover a known background of 5 MJy/sr within
a proposed absolute tolerance of **1e-12 MJy/sr**. The test uses zero relative
tolerance. This threshold applies to the noiseless fixture. The fixture
includes a flagged artifact, a source, a nonfinite science value and a pixel
with zero variance.

| DR1 D2 exposure | Sky level (MJy/sr) | Pixels used for sky | Valid science pixels |
| --- | ---: | ---: | ---: |
| M101 `2025W19_2B_0346_1` | 0.152259 | 2,629,063 | 96.12% |
| M101 `2025W20_2D_0065_1` | 0.148341 | 2,742,332 | 95.56% |
| Ophelia `2025W31_1A_0538_4` | 0.419186 | 2,672,540 | 96.71% |
| Ophelia `2025W31_2A_0552_1` | 0.399081 | 2,669,337 | 96.57% |

The four frames verify that valid output pixels are finite and rejected
pixels have NaN science values and zero weights. The synthetic fixture
verifies recovery against a known sky level. Cross-epoch background matching
is covered by Task 14.

## Limits of a constant sky estimate

In Luvya's l2b-v20 2D2 exposure, median sky levels in 255 × 255-pixel
blocks ranged from 0.2258 to 0.2611 MJy/sr. The spread of about
0.035 MJy/sr is about twice the median per-pixel noise of 0.0178 MJy/sr.
The ZODI model alone ranged from 0.192 to 0.212 MJy/sr across the detector.

A single median leaves position-dependent residuals that can bias faint
photometry and affect image differencing. Use this implementation as a
baseline. For a follow-up, test a coarse median mesh for image-wide sky
subtraction and a local annulus for aperture photometry. Validate both
against masked, source-free regions before using them quantitatively.
