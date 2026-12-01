# A17 fixed-position aperture photometry

Measure signed flux on the original calibrated science plane. The aperture
uses the Task 9 science mask, and the local sky annulus uses the shared sky
mask. Report the native background level and flux density in µJy.

The optional ePSF correction uses the nearest full-detector zone evaluated
at the target's subpixel position. It models the signal retained by the
aperture after subtracting the median of the same usable annulus pixels.
The reported correction is relative to the finite embedded model. Its
uncertainty scales the independent-pixel estimate and excludes ePSF model
uncertainty and pixel covariance.

## DR1 reference check

The August 3 Ophelia D2 exposure at ICRS (38.222978°, 12.247950°) uses an
aperture radius of 2.5 pixels and an annulus from 5 to 9 pixels.

| Quantity | Value |
| --- | ---: |
| Aperture flux | 6,138.88 µJy |
| Modeled throughput, zone (11, 12) | 0.986247 |
| Corrected flux | 6,224.49 µJy |
| Corrected independent-pixel uncertainty | 129.58 µJy |
| Embedded wavelength and bandwidth | 1.28217 µm and 0.03078 µm |

The embedded `WCS-WAVE` values are useful for preview and inspection.
Quantitative spectral comparisons require the dedicated spectral WCS
calibration product and response provenance. The photometry result leaves
response provenance unset until a calibrated response is associated with
the measurement. See the [SPHEREx Archive User Guide](https://caltech-ipac.github.io/spherex-archive-documentation/spherex-data-products/).

The annulus median limits the effect of unflagged sources. The independent
Gaussian uncertainty approximation scales the sky term by π/2. The ePSF
correction applies the same median to the model annulus. Because the median
is nonlinear, the model throughput is an approximation on noisy backgrounds.
Pixel-center aperture membership also means the effective area varies with
subpixel position.
