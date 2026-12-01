import numpy as np
import pytest
from astropy.io import fits

from spherex_reduction.fits_reader import FitsReadError, FitsReadReason, read_observation


def test_reads_raw_arrays_and_headers(tmp_path):
    path = tmp_path / "sample.fits"
    science = np.arange(6, dtype=np.float32).reshape(2, 3)
    science[0, 0] = np.nan
    primary = fits.PrimaryHDU()
    primary.header["VERSION"] = "test"
    image = fits.ImageHDU(science, name="IMAGE")
    image.header["BUNIT"] = "MJy / sr"
    variance = fits.ImageHDU(np.ones((2, 3), dtype=np.float32), name="VARIANCE")
    variance.header["BUNIT"] = "MJy2 / sr2"
    flags = fits.ImageHDU(np.full((2, 3), 1 << 21, dtype=np.int32), name="FLAGS")
    flags.header["MSKN0021"] = "SOURCE"
    fits.HDUList([primary, image, variance, flags]).writeto(path)
    result = read_observation(path)
    np.testing.assert_array_equal(result.science, science)
    np.testing.assert_array_equal(result.variance, variance.data)
    np.testing.assert_array_equal(result.flags, flags.data)
    assert result.primary_header["VERSION"] == "test"
    assert result.science_header["BUNIT"] == "MJy / sr"
    assert result.variance_header["BUNIT"] == "MJy2 / sr2"
    assert result.flags_header["MSKN0021"] == "SOURCE"


def test_missing_optional_arrays_stay_missing(tmp_path):
    path = tmp_path / "sample.fits"
    fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(np.ones((2, 3)), name="IMAGE")]).writeto(path)
    result = read_observation(path)
    assert result.variance is None
    assert result.flags is None
    assert result.variance_header is None
    assert result.flags_header is None


@pytest.mark.parametrize(
    ("image_shape", "auxiliary", "reason"),
    [
        (None, None, FitsReadReason.MISSING_SCIENCE),
        ((2, 3, 4), None, FitsReadReason.UNSUPPORTED_AXES),
        ((2, 3), "VARIANCE", FitsReadReason.SHAPE_MISMATCH),
        ((2, 3), "FLAGS", FitsReadReason.SHAPE_MISMATCH),
    ],
)
def test_structural_errors_have_stable_reasons(tmp_path, image_shape, auxiliary, reason):
    path = tmp_path / "sample.fits"
    hdus = [fits.PrimaryHDU()]
    if image_shape:
        hdus.append(fits.ImageHDU(np.ones(image_shape), name="IMAGE"))
    if auxiliary:
        hdus.append(fits.ImageHDU(np.ones((3, 2)), name=auxiliary))
    fits.HDUList(hdus).writeto(path)
    with pytest.raises(FitsReadError) as caught:
        read_observation(path)
    assert caught.value.reason == reason


@pytest.mark.parametrize("truncated", [False, True])
def test_invalid_file_reports_malformed_fits(tmp_path, truncated):
    path = tmp_path / "broken.fits"
    if truncated:
        fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(np.ones((60, 60)), name="IMAGE")]).writeto(
            path
        )
        with path.open("r+b") as stream:
            stream.truncate(path.stat().st_size - 5760)
    else:
        path.write_bytes(b"not a FITS file")
    with pytest.raises(FitsReadError) as caught:
        read_observation(path)
    assert caught.value.reason == FitsReadReason.MALFORMED_FITS
