"""Tests for wavelength-aware spectra (task A19).

Assembly is tested on constructed samples with known bandpasses. Sampling is
tested on the two real l2b-v20 exposures when SPHEREX_SAMPLE_FITS and
SPHEREX_SAMPLE_FITS_2 point to them: the same star lands at different detector
positions, so at different wavelengths.
"""

import os

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.time import Time

from spherex_reduction.spectra import (
    SpectralSample,
    assemble_spectrum,
    spectral_sample,
    spectral_wcs,
    wavelength_at,
)
from spherex_reduction.wcs import celestial_wcs, pixel_to_sky, sky_to_pixel

T0 = Time("2025-08-03T00:00:00", scale="utc")


def sample(name, wavelength, bandwidth=0.04, status="measured", hours=0.0, flux=100.0):
    measured = status == "measured"
    return SpectralSample(
        archive_id=f"level2_a19_{name}",
        observation_time=T0 + hours * u.hour,
        x_pixel=10.0,
        y_pixel=10.0,
        wavelength_um=wavelength,
        bandwidth_um=bandwidth if wavelength is not None else None,
        flux_ujy=flux if measured else None,
        flux_uncertainty_ujy=5.0 if measured else None,
        status=status,
    )


def test_samples_are_ordered_by_wavelength_and_none_is_invented():
    samples = [sample("c", 1.50), sample("a", 1.10), sample("b", 1.30)]
    spectrum = assemble_spectrum(samples)
    assert [s.wavelength_um for s in spectrum.samples] == [1.10, 1.30, 1.50]
    assert len(spectrum.samples) == len(samples)  # nothing interpolated or added


def test_gaps_between_bandpasses_are_explicit():
    spectrum = assemble_spectrum([sample("a", 1.10), sample("b", 1.12), sample("c", 1.30)])
    assert np.allclose(spectrum.covered_um, [(1.08, 1.14), (1.28, 1.32)])  # first two touch
    assert np.allclose(spectrum.gaps_um, [(1.14, 1.28)])


def test_the_wanted_range_makes_uncovered_ends_gaps():
    spectrum = assemble_spectrum([sample("a", 1.30)], wanted_um=(1.10, 1.65))
    assert np.allclose(spectrum.gaps_um, [(1.10, 1.28), (1.32, 1.65)])
    empty = assemble_spectrum([sample("m", 1.30, status="masked")], wanted_um=(1.10, 1.65))
    assert empty.covered_um == () and empty.gaps_um == ((1.10, 1.65),)


def test_masked_and_uncovered_epochs_are_kept_without_flux():
    masked = sample("m", 1.20, status="masked", hours=1)
    missing = sample("n", None, status="no_coverage", hours=2)
    spectrum = assemble_spectrum([sample("a", 1.40), masked, missing])
    assert spectrum.unmeasured == (masked, missing)
    assert all(s.flux_ujy is None for s in spectrum.unmeasured)
    # a masked sample knows its wavelength but covers nothing
    assert np.allclose(spectrum.covered_um, [(1.38, 1.42)])


def test_repeated_wavelengths_stay_separate_samples():
    spectrum = assemble_spectrum([sample("a", 1.3, hours=0), sample("b", 1.3, hours=5)])
    assert len(spectrum.measured) == 2
    assert [s.archive_id for s in spectrum.measured] == ["level2_a19_a", "level2_a19_b"]


SAMPLE = os.environ.get("SPHEREX_SAMPLE_FITS")
SAMPLE_2 = os.environ.get("SPHEREX_SAMPLE_FITS_2")
both = pytest.mark.skipif(
    not (SAMPLE and SAMPLE_2), reason="set SPHEREX_SAMPLE_FITS and SPHEREX_SAMPLE_FITS_2"
)


def _bright_star(path):
    """Sky position of a bright, isolated, unflagged star in the shared area."""
    from astropy.stats import sigma_clipped_stats
    from photutils import use_future_column_names
    from photutils.detection import DAOStarFinder

    with fits.open(path) as hdus:
        science = hdus["IMAGE"].data.astype(float)
        header = hdus["IMAGE"].header
    cut = science[900:1100, 900:1100]
    _, median, noise = sigma_clipped_stats(cut[np.isfinite(cut)], sigma=3.0)
    with use_future_column_names():
        found = DAOStarFinder(threshold=30 * noise, fwhm=2.0)(np.nan_to_num(cut - median))
    assert found is not None and len(found) > 0, "no bright star in the central cut-out"
    best = found[np.argmax(found["peak"])]
    return pixel_to_sky(celestial_wcs(header), 900 + best["x_centroid"], 900 + best["y_centroid"])


@both
def test_wavelength_comes_from_the_measured_pixel():
    star = _bright_star(SAMPLE)
    samples = [spectral_sample(p, star, radius=2.5, annulus=(5, 9)) for p in (SAMPLE, SAMPLE_2)]
    stored = spectral_sample(SAMPLE, star, radius=2.5, annulus=(5, 9), archive_id="level2_stored")
    assert stored.archive_id == "level2_stored" and stored.flux_ujy == samples[0].flux_ujy
    for path, s in zip((SAMPLE, SAMPLE_2), samples, strict=True):
        assert s.status == "measured" and s.flux_ujy > 0
        assert s.archive_id == os.path.basename(path).removesuffix(".fits")
        with fits.open(path) as hdus:
            header = hdus["IMAGE"].header
            x, y = (float(v) for v in sky_to_pixel(celestial_wcs(header), star))
            assert (s.x_pixel, s.y_pixel) == pytest.approx((x, y))
            wave = spectral_wcs(hdus, header)
            assert (s.wavelength_um, s.bandwidth_um) == pytest.approx(wavelength_at(wave, x, y))
            centre = wavelength_at(wave, 1019.5, 1019.5)
        assert s.wavelength_um != pytest.approx(centre[0], abs=1e-4)  # not the image centre
    # the same star at two detector positions: two different wavelengths
    assert abs(samples[0].wavelength_um - samples[1].wavelength_um) > 0.005
    spectrum = assemble_spectrum(samples)
    assert len(spectrum.measured) == 2


@both
def test_off_image_and_masked_positions_become_explicit_samples():
    far = SkyCoord(10.0, -60.0, unit="deg")
    off = spectral_sample(SAMPLE, far, radius=2.5, annulus=(5, 9))
    assert off.status == "no_coverage" and off.flux_ujy is None and off.wavelength_um is None
    with fits.open(SAMPLE) as hdus:
        header = hdus["IMAGE"].header
        flags = hdus["FLAGS"].data
        nonfunc = 1 << 0  # bit 0 in l2b-v20 is a rejected (non-functional) pixel class
        y, x = np.argwhere((flags & nonfunc) != 0)[len(np.argwhere((flags & nonfunc) != 0)) // 2]
    bad = pixel_to_sky(celestial_wcs(header), float(x), float(y))
    masked = spectral_sample(SAMPLE, bad, radius=2.5, annulus=(5, 9))
    assert masked.status == "masked"
    assert masked.flux_ujy is None and masked.wavelength_um is not None  # on the image
