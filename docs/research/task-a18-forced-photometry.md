# A18 fixed-position forced photometry

`measure_fixed_position` measures a supplied sky coordinate on the original
FITS science plane using A17 aperture photometry. It retains the signed flux
in µJy even when the signal is weak or negative.

## Provisional upper limits

The caller can request a limit by supplying a positive sigma multiplier
`k`. The returned limit is `max(0, flux) + k × sigma`, where sigma is the
independent-pixel uncertainty for the same flux estimate. When ePSF
correction is requested, the limit uses the corrected flux and uncertainty
together. The result carries the multiplier and nominal one-sided Gaussian
confidence. For example, `k = 3` corresponds to about 99.865% under the
assumed Gaussian model. This confidence has yet to be calibrated against
real sky measurements with correlated noise and calibration errors.

The signed measurement and upper limit are separate values. If the variance
is missing or the matching uncertainty is unusable, the measurement can
still carry a finite flux and the limit is absent.

A project-wide rule for when to report limits and which multiplier to use
is still open. Track-following measurements require validated track positions.
