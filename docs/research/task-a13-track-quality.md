# A13 track review diagnostics

`assess_track` summarizes a Task 21 candidate for review. It preserves
the selected members and records competing detection keys by epoch.

- A two-epoch fit is provisional because it has no residual degrees of freedom.
- Missing epochs and competing detections are reported with their identifiers.
- Optional rate and reduced chi-square limits flag tracks outside the supplied
  policy. An optional member chi-square limit identifies the observations and
  detections that warrant inspection.
- Fit and member residual thresholds apply only when the fit has residual
  degrees of freedom. Member scores use residuals from the fitted track and
  are review diagnostics rather than independent outlier probabilities.

A14 can consume these diagnostics alongside the original candidate. The
scientific thresholds are caller-supplied. Calibrate them on injected movers,
stationary controls, and ambiguous associations before using them as rejection
criteria. The fixture tests check flag behavior and retention of the evidence.
