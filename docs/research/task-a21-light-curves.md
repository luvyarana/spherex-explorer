# A21 fixed-position light curves

`measure_light_curve_point` measures a supplied sky position in one Level 2
FITS exposure. `assemble_light_curve` combines points for one source and sorts
them by exposure midpoint, then archive ID and plane selector.

A caller can supply a validated passband key. Equal explicit keys form one
series. For automatic grouping, supply the archive release to
`measure_light_curve_point`. A21 also needs a known detector, product and
pipeline versions, and local wavelength and bandwidth. Automatic groups
use the shared A20 rule and require every pair in a group to be compatible.
An epoch that fits several groups joins the first compatible group in
chronological order. Group labels are local to the assembled curve.
Gaps and points without sufficient metadata stay unassigned
unless the caller supplies an explicit key. Embedded spectral metadata
retains the A20 preview response label.

Masked and uncovered epochs stay visible without flux. Invalid input still
raises an error. Upper-limit points with sufficient metadata can join automatic passband groups.
They retain the signed flux and matching
uncertainty alongside the separate limit, its sigma multiplier, and its nominal
one-sided Gaussian confidence. The flux
method identifies whether the values are aperture sums or ePSF-corrected.
A18 uses `max(0, flux) + k × uncertainty` for its provisional upper limit.

## Full-frame DR1 check

At the prediction-seeded positions for Ophelia, the July 30 D2 exposure is
masked and the August 3 D2 exposure gives 6,138.88 µJy in the uncorrected
aperture. Both points remain unassigned. The measured epoch's embedded
wavelength and bandwidth are 1.28217 and 0.03078 µm.

Set `SPHEREX_OPHELIA_DR1_DIR` to the directory holding both full-frame FITS
files to rerun the real-file regression in `tests/test_light_curves.py`.
