# Task 22 short-arc motion

Task 22 refits Task 21 association members in a tangent plane about the
earliest detection. The result reports signed east and north rates in
arcseconds per hour, their 2 × 2 covariance, per-member residuals in
arcseconds, chi-square and degrees of freedom.

Callers pass the maximum time span they have validated. Longer arcs are
rejected. A two-epoch result is provisional because there are no residual
degrees of freedom to test the model. Apparent motion alone does not
identify a solar-system object or distinguish it from stellar proper motion.

The fixture checks a known 7 arcsec/hour trajectory crossing RA zero over
two epochs and over three unequally spaced epochs. It checks the analytic
rate covariance for independent, equal position errors and rejects a span
outside the supplied validation limit. A real-data operating range remains
to be established.

## Rate compatibility

`MotionEstimate.motion_regime` defaults to a provisional stellar rate
ceiling of 11 arcsec per Julian year. Callers can override it. The lower speed bound is the fitted speed minus three times
the largest principal-axis rate uncertainty by default. If that bound
reaches the ceiling or falls below it, the result is
`possible_proper_motion`. Otherwise it is `above_stellar_ceiling`.
This bound is conservative and is not an object identification.

The default Task 21 association floor is 0.5 arcsec/hour. A ceiling of
11 arcsec/year is about 0.00125 arcsec/hour. The slow-motion fixture
uses a lower association floor explicitly and high-precision synthetic
positions to exercise this path. Stationary rejection still applies.
The fixture does not establish sensitivity to stellar proper motion in
real SPHEREx short arcs.

## Ophelia full-frame diagnostic

Run `scripts/check_ophelia_motion.py` with the two full DR1 D2 files listed
in the Task 6 report. It seeds Task 19 centroids from the tabulated MOST
positions, then requires clean fits with usable uncertainties before
association and motion estimation. It uses FITS exposure midpoints.

The July 30 fit returned Photutils flag 1 and the August 3 fit returned
flag 8 with a convergence warning. The diagnostic rejected both fits and
did not report a rate. This is a prediction-seeded feasibility check.
It leaves blind association and the real-data operating range open.

**Update (2 Dec, Luvya).** Flag 8 came from the ePSF normalization bug
(fluxes 25× too high, fixed in PR #25); with the fix the August 3 fit is
clean. With that fix, the 0.17″ astrometric floor (A12) and the spacecraft
parallax term (Task 21), four of the five Ophelia D2 exposures now form one
track: 23.28″/h, χ² 4.3 for 4 dof, distance 2.85 ± 0.68 AU. July 30 `0538_4`
still fails (flag 1, masked at Ophelia). See the A14 worked example and
`scripts/build_ophelia_packet.py`, which supersede this two-epoch check.
