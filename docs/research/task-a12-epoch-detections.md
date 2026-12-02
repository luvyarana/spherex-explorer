# Task A12: epoch detection records

**Acceptance criterion:** RA-wrap and near-pole tests preserve epoch-source
identity and sky covariance. Residual evidence links through its artifact;
track membership uses epoch detections.

**Code:** `workers/reduction/spherex_reduction/epoch_detections.py`.
**Tests:** `tests/test_epoch_detections.py`, 25 tests.

## The record

`EpochDetection` is one source on one image (`archive_id`, plane) at one
time (the UTC exposure midpoint). It holds:
- the native centroid (x, y) and its pixel covariance;
- the sky position, and the sky covariance as the `detection` columns
  store it: `sigma_ra_arcsec` (east, including cos Dec),
  `sigma_dec_arcsec` (north) and `ra_dec_corr`;
- the flux and its uncertainty in µJy (decision 2).

`detection_row()` gives the values for those columns, with
`positional_uncertainty` = √(largest eigenvalue of the pixel covariance).

## Identity

`key` is a hash of `archive_id`, the plane and the centroid to 10⁻⁶ px. It
never uses RA or Dec. The same centroid on the same product has the same key
whether its sky position is written as RA 359.999° or 0.001°, or sits near a
pole. Any change in product, plane or centroid gives a different key.

## Sky covariance

Σ_sky = J Σ_pix Jᵀ, where J is the derivative of the sky position with
respect to pixel position. J is measured with ±0.5 px steps through the
image's full WCS (SIP included) and projected onto the local east and north
directions at the detection. These are built from 3-D unit vectors, so they
do not jump at RA 0. Exactly at a pole, east is taken as its limit along the
RA = 0 meridian.

| Test | Result |
| --- | --- |
| Round 0.2 px error, rotated image | σ_east = σ_north = 1.23″, correlation 0 (10⁻⁵) |
| Elongated error, rotations 0°, 30°, 90°, 137° | Eigenvalues = pixel ones × (6.15″)²; long axis along the image x direction, as astropy's position angle gives |
| Same geometry at RA 0 and at RA 180 | Identical σ_east, σ_north and correlation (10⁻⁹) |
| Dec 89°, 89.99°, 89.9999°, 90°, −90° | Finite; correct eigenvalues; correlation within [−1, 1] |
| Two detections 0.4 px apart across RA 0 | Separation 2.46″ (not 360°) |

## Astrometric floor and spacecraft position (2 Dec)

- Each sky covariance gets 0.17″ added in quadrature per axis
  (`ASTROMETRIC_FLOOR_ARCSEC`). It is measured from isolated bright stars
  fitted with the ePSF in two exposures of the same field (Ophelia,
  `0538_1` / `0538_2`, 2 minutes apart; detector 2 also with pairs 4
  minutes and 81 hours apart):

  | Detector | Stars | Floor per detection |
  | --- | ---: | ---: |
  | D1 | 115 | 0.114–0.116″ |
  | D2 | 90–97 | 0.142–0.167″ |
  | D3 | 26 | 0.148–0.169″ |
  | D4 | 137 | 0.116–0.117″ |
  | D5 | 70 | 0.118–0.124″ |
  | D6 | 18 | 0.097–0.140″ |

  One value, 0.17″, covers every detector: it is generous for D1, D4 and
  D5, and D3 and D6 rest on few stars.
- A detection can carry the spacecraft position at mid-exposure
  (`observer_km`) for the parallax term in Task 21. It is **not stored**:
  like sky position and time in the v1 schema, it comes from the
  observation's FITS header (`wcs.observer_position_km`), so a loaded
  detection gets it from its observation's file.

## Links

- **Residual evidence** (a peak in a difference image) must sit on a
  `difference_fits` or `significance_fits` artifact, and links only to
  detections of the same job. This is the rule PR #2 made the database
  enforce with composite keys; here it is checked before writing.
- **Track membership** accepts epoch detections only (a residual is
  refused), at least two, and at most one per observation (the v2.1 rule).
  Members are kept in time order.
