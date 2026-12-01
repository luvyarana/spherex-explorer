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
