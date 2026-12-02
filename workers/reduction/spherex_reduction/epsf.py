"""Sample an embedded detector ePSF on native pixel centers."""

from dataclasses import dataclass

import numpy as np
from astropy.io import fits
from photutils.psf import ImagePSF


@dataclass(frozen=True)
class SampledEPSF:
    model: ImagePSF
    bin_x: int
    bin_y: int


def local_epsf(extension: fits.BinTableHDU, x: float, y: float) -> SampledEPSF:
    """Select the nearest detector zone and center its ePSF at (x, y).

    Coordinates are zero-based pixels in the full detector image.
    """
    rows = extension.data
    distances = np.hypot(rows["XCENTER"] - x, rows["YCENTER"] - y)
    if not np.isfinite(distances).any():
        raise ValueError("No finite ePSF zone center is available.")
    row = rows[np.argmin(np.where(np.isfinite(distances), distances, np.inf))]
    oversampling = (extension.header["OVSMPY"], extension.header["OVSMPX"])
    # DR1 tables sum to 1 on the oversampled grid; ImagePSF expects the sum to
    # equal the oversampling product, so that flux=1 sums to 1 on native pixels.
    data = np.asarray(row["EPSF"], dtype=float) * np.prod(oversampling)
    model = ImagePSF(data, oversampling=oversampling, x_0=x, y_0=y)
    return SampledEPSF(model, int(row["BINX"]), int(row["BINY"]))
