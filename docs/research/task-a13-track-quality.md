# A13 track review diagnostics

`assess_track` summarizes a Task 21 candidate for review. It preserves
the selected members and records competing detection keys by epoch.

- A two-epoch fit is provisional because it has no residual degrees of freedom.
- Missing epochs and competing detections are reported with their identifiers.
- Optional rate and reduced chi-square limits flag tracks outside the supplied
  policy. An optional member chi-square limit identifies the observations and
  detections that warrant inspection.
- Task 21 already applies its association rate window. For its candidates,
  `outside_rate_window` can fire when the reviewer supplies a narrower window.
- Fit and member residual thresholds apply only when the fit has residual
  degrees of freedom. Member scores use residuals from the fitted track and
  are review diagnostics rather than independent outlier probabilities.

## A14 handoff

A14 can show these diagnostics alongside the original association candidate
and the Task 22 motion estimate. Blended members, stellar-compatible motion,
and rates near either edge of the association window are follow-up review
flags for A14. Every flag prompts review and leaves the track available.

## Before using thresholds to reject tracks

Calibrate positional uncertainties so the position pulls have width near one
at the reference signal-to-noise ratio. Set whole-track chi-square limits by
degrees of freedom. In an ideal calibrated fit, the mean contribution across
members is `(2n - 4) / n`. Because each member contributes to the fit, assess
member thresholds using fitted-track simulations.

Use a few hundred injections in real backgrounds across signal-to-noise and
rate ranges to check whether the proposed limits reject at most about 1% of
true tracks. Use no-mover fields to measure how often chance alignments pass.
Record validated limits in the database assumptions before enabling rejection.
