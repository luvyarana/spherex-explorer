import os

import numpy as np
import pytest
from astropy.io import fits

from spherex_reduction.epsf import local_epsf


def test_ophelia_epsf_selects_local_zone_and_preserves_subpixel_phase():
    path = os.environ.get("SPHEREX_OPHELIA_DR1_FITS")
    if not path:
        pytest.skip("set SPHEREX_OPHELIA_DR1_FITS to the August 3 D2 image")

    with fits.open(path) as hdus:
        assert hdus["IMAGE"].header["OBSID"] == "2025W31_2A_0552_1"
        extension = hdus["EPSF"]
        row = extension.data[220]
        x, y = float(row["XCENTER"]), float(row["YCENTER"])
        centered = local_epsf(extension, x, y)
        shifted = local_epsf(extension, x + 0.4, y - 0.3)

    assert (centered.bin_x, centered.bin_y) == (row["BINX"], row["BINY"])
    yy, xx = np.mgrid[round(y) - 4 : round(y) + 5, round(x) - 4 : round(x) + 5]
    native = centered.model(xx, yy)
    assert np.isfinite(native).all()
    assert native.sum() > 0
    assert not np.allclose(native, shifted.model(xx, yy))
