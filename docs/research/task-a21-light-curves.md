# A21 fixed-position light curves

`measure_light_curve_point` measures a supplied sky position in one Level 2
FITS exposure. `assemble_light_curve` combines points for one source and sorts
them by exposure midpoint, then archive ID and plane selector.

A caller supplies a passband key only after validating compatibility. Equal
known keys form one series. Without a key, the point remains visible in
`unassigned`. Detector matches and embedded wavelength estimates alone do
not establish passband compatibility.

Masked and uncovered epochs stay visible without flux. Invalid input still
raises an error. Upper-limit points retain the signed flux and matching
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
