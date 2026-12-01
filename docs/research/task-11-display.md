# Task 11: display normalization

**Acceptance criterion:** a preview fixture verifies a documented,
repeatable stretch and unchanged calibrated science arrays.

**Code:** `workers/reduction/spherex_reduction/display.py`.
**Tests:** `tests/test_display.py`, 16 tests (one on a real file).

## The stretch

1. **Range:** `vmin` and `vmax` are the 0.5th and 99.5th percentiles of the
   valid, finite pixels, unless given. A masked outlier never sets the
   range. A flat image gets a unit range centred on its level.
2. **Normalize:** `t = clip((value − vmin) / (vmax − vmin), 0, 1)`.
3. **Stretch:** `s = asinh(t / a) / asinh(1 / a)` with softening `a = 0.1`,
   or `s = t` for `linear`. Asinh shows faint sky and bright stars together.
4. **Grey level:** `round(255 × s)`, as uint8.

Masked, NaN and infinite pixels get alpha 0 (transparent), so a gap never
looks like dark sky. The preview is flipped vertically, because FITS row 0
is the bottom row.

## Repeatable and safe

- `DisplayStretch` holds every parameter. `to_dict()` stores it, for
  example in a run manifest, and `from_dict()` restores it. Applying a
  stored stretch gives the same PNG bytes.
- One stretch can be applied to two images, so a reference and a target
  appear on the same scale.
- The preview is computed from a copy. The tests run on a read-only
  science array, so any write would fail. On a real file, the SHA-256 of
  the science array is unchanged afterwards.
- PNGs are written with `zlib` alone (8-bit grey plus alpha), with no
  plotting library. The same pixels always give the same bytes. Pillow
  decodes them back to identical grey and alpha planes.

## Real file

The l2b-v20 2D2 exposure: range 0.192 to 1.072 MJy/sr, 2040 × 2040 PNG of
about 4 MB. Stars, faint horizontal striping and a bright band along the
top edge are visible.

Previews are for looking at only. All measurements use the calibrated
arrays.
