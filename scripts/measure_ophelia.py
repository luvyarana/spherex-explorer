"""Measure a background-subtracted aperture flux in one DR1 Ophelia exposure."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits

from spherex_reduction.wcs import celestial_wcs, sky_to_pixel

TARGET = SkyCoord(38.222978, 12.247950, unit="deg")
OBSERVATION = "2025W31_2A_0552_1"
APERTURE = 2.5
INNER_SKY = 5
OUTER_SKY = 9


def measure(path: Path) -> dict:
    """Return an aperture flux and the available uncertainty and provenance."""
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    with fits.open(path, memmap=False) as hdus:
        hdus.verify("exception")
        science, flags = hdus["IMAGE"], hdus["FLAGS"]
        header = science.header
        if header.get("OBSID") != OBSERVATION or header.get("DETECTOR") != 2:
            raise ValueError("Expected the August 3 Ophelia DR1 D2 observation.")
        image_unit = u.Unit(header["BUNIT"])
        if not image_unit.is_equivalent(u.MJy / u.sr):
            raise ValueError("Expected calibrated surface brightness.")
        if science.data.ndim != 2 or flags.data.shape != science.data.shape:
            raise ValueError("Expected a 2D IMAGE and matching FLAGS array.")

        wcs = celestial_wcs(header)
        x, y = (float(value) for value in sky_to_pixel(wcs, TARGET))
        i, j = round(x), round(y)
        ny, nx = science.data.shape
        if not (OUTER_SKY <= i < nx - OUTER_SKY and OUTER_SKY <= j < ny - OUTER_SKY):
            raise ValueError("Aperture and sky annulus must fit inside the image.")
        cut = np.s_[j - OUTER_SKY : j + OUTER_SKY + 1, i - OUTER_SKY : i + OUTER_SKY + 1]
        yy, xx = np.mgrid[j - OUTER_SKY : j + OUTER_SKY + 1, i - OUTER_SKY : i + OUTER_SKY + 1]
        radii = np.hypot(xx - x, yy - y)
        image = science.data[cut]
        good = np.isfinite(image) & np.isin(flags.data[cut], [0, 1 << 21])
        aperture = radii <= APERTURE
        sky = good & (radii >= INNER_SKY) & (radii <= OUTER_SKY)
        if not good[aperture].all() or not sky.any():
            raise ValueError("The aperture has unusable pixels or the sky annulus is empty.")

        # Estimate local pixel solid angle from the celestial WCS Jacobian.
        center = wcs.pixel_to_world(x, y)
        east, north = center.spherical_offsets_to(
            wcs.pixel_to_world([x + 0.5, x - 0.5, x, x], [y, y, y + 0.5, y - 0.5])
        )
        offsets = np.vstack([east.to_value(u.rad), north.to_value(u.rad)])
        area = (
            abs(
                np.linalg.det(
                    np.column_stack([offsets[:, 0] - offsets[:, 1], offsets[:, 2] - offsets[:, 3]])
                )
            )
            * u.sr
        )
        n_aperture, n_sky = int(aperture.sum()), int(sky.sum())
        background = float(np.mean(image[sky], dtype=np.float64))
        scale = (image_unit * area).to_value(u.Jy)
        flux = (np.sum(image[aperture], dtype=np.float64) - n_aperture * background) * scale

        noise = None
        if "VARIANCE" in hdus:
            variance = hdus["VARIANCE"]
            variance_unit = u.Unit(variance.header.get("BUNIT", ""), parse_strict="silent")
            if (
                variance.data is not None
                and variance.data.shape == science.data.shape
                and variance_unit.is_equivalent(image_unit**2)
            ):
                values = variance.data[cut] * variance_unit.to(image_unit**2)
                selected = values[aperture | sky]
                if np.isfinite(selected).all() and (selected > 0).all():
                    flux_variance = np.sum(values[aperture], dtype=np.float64)
                    flux_variance += (n_aperture / n_sky) ** 2 * np.sum(
                        values[sky], dtype=np.float64
                    )
                    noise = float(np.sqrt(flux_variance) * scale)

        return {
            "observation_id": OBSERVATION,
            "file": path.name,
            "sha256": digest,
            "midpoint": header["DATE-AVG"],
            "time_scale": header["TIMESYS"],
            "science_hdu": "IMAGE",
            "pixel_xy_zero_based": [x, y],
            "pixel_solid_angle_sr": area.value,
            "aperture_radius_pix": APERTURE,
            "sky_annulus_pix": [INNER_SKY, OUTER_SKY],
            "aperture_pixels": n_aperture,
            "sky_pixels": n_sky,
            "background": background,
            "background_unit": str(image_unit),
            "aperture_flux_jy": float(flux),
            "independent_pixel_uncertainty_jy": noise,
            "uncertainty_status": "independent_pixel_estimate"
            if noise is not None
            else "unavailable",
            "total_uncertainty_status": "unavailable",
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fits_file", type=Path)
    print(json.dumps(measure(parser.parse_args().fits_file), indent=2, allow_nan=False))
