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

`MotionEstimate.motion_regime` takes a caller-supplied stellar rate
ceiling. The lower speed bound is the fitted speed minus three times
the largest principal-axis rate uncertainty by default. If that bound
reaches the ceiling or falls below it, the result is
`possible_proper_motion`. Otherwise it is `above_stellar_ceiling`.
This bound is conservative and is not an object identification.

The default Task 21 association floor is 0.5 arcsec/hour. A ceiling of
10 arcsec/year is about 0.00114 arcsec/hour. The slow-motion fixture
uses a lower association floor explicitly and high-precision synthetic
positions to exercise this path. Stationary rejection still applies.
The fixture does not establish sensitivity to stellar proper motion in
real SPHEREx short arcs.
