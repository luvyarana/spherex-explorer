# SPHEREx Explorer Classical V1

SPHEREx Explorer helps reviewers inspect calibrated Level 2 observations,
compare compatible measurements, and follow candidate motion across epochs.
This report describes the implemented science methods and the evidence that
supports their use. The cited studies define the validated conditions.

## Observations and measurements

Archive identity, release, checksum and observation midpoint identify the
input product. The FITS reader extracts the science, variance and flag
planes. Preprocessing uses the documented quality bits, keeps information
about masked pixels and estimates the background from usable sky pixels.
The [quality mask](task-09-flags-variance.md) and
[preprocessing findings](task-10-preprocessing.md) describe those choices.

Aperture photometry uses the local sky background and pixel solid angle to
report signed flux in µJy. Where the local pixel response is available,
each epoch also carries its wavelength and bandwidth. Light curves compare
epochs within compatible passbands using the shared
[A20 rules](task-a20-spectral-comparison.md). Gaps and upper limits remain
visible. The [A22 constant-flux test](task-a22-variability.md) uses independent
measurement errors. Real stable-star calibration remains open.

## Candidate detection and motion

Direct detection groups adjacent pixels above a signal-to-noise threshold
and reports one peak per connected group. The
[Task 20 injection study](task-20-initial-detection.md) uses four pinned DR1
frames with 800 trials per setting. At threshold 5 and injected central
SNR 6, recovery was 760/800 for isolated sources and 510/800 with a close
companion. A merged group can report the companion's peak, or report the
target without resolving both sources.

[Task 21 association](task-21-association.md) links epoch detections and
fits apparent motion in a tangent plane. Where spacecraft positions are
available, the model includes observer parallax. Each detection's position
uncertainty includes a 0.17″ astrometric floor in quadrature, measured
from repeated star positions on all six detectors
([A12 findings](task-a12-epoch-detections.md)). The current association
code flags a track as high confidence when a member pair clears the rate
floor after subtracting four times its largest principal-axis rate
uncertainty. Weaker tracks remain available for review.
The [A15 validation](task-a15-motion-sensitivity.md) documents the benchmark
configuration used for its published counts. It measures recovery and
rate errors across synthetic conditions and includes a prediction-seeded DR1
example. Two detections constrain a rate but give no fit degrees of freedom.
Such tracks are provisional. Stationary fluctuations, blends, competing
detections and missing epochs can weaken the evidence for a track. Reviewers
can inspect that evidence in the [A14 review packet](task-a14-review-evidence.md).
Apparent motion alone does not identify a solar-system object.

## Difference imaging

Subtraction requires compatible inputs, successful alignment, and suitable
PSF and background matching. SPHEREx stars are about one pixel wide, so two
exposures sample each star at a different sub-pixel position, and no
matching kernel can remove that difference after resampling. The
[Task 14 findings](task-14-psf-matching.md) therefore fit a pixel kernel with
every star weighted equally and add two model-error terms to the variance: a
position jitter σ_m (at most 0.40 px) and a profile error f at star peaks
(at most 0.25 of the peak). Held-out stars must then agree, in every image
quadrant and at their peaks. The [Task 16 findings](task-16-difference-noise.md)
carry these terms into the difference variance and require at least 1,000
blank pixels, an absolute median standardized residual of at most 0.10, and
robust scatter from 0.8 to 1.25. [Task 17](task-17-thresholding.md) checks
the blank-sky tails at 3σ and 4σ before releasing a significance mask at the
versioned 5σ threshold `t17-v1`. All of these limits are provisional.

The December M101 revisit pair 8 h apart passes every gate at 300, 400 and
600 px boxes (σ_m 0.19–0.21 px, f 0.13–0.18), and its 5σ masks hold 0, 1
and 2 pixels, none on stars. The pair 94 h apart is refused at 400 px: its
held-out star peaks scatter beyond the limit. On a star's peak a real change
must be about 0.75 × that peak to reach 5σ; away from stars sensitivity is
unchanged. The report also records aperture noise correlations introduced
by matching, which matter when combining neighbouring pixels.

## Reproducing the evidence

Use the repository's pinned Python version and install the locked
dependencies with `uv sync --locked`. Follow the commands in the linked
findings to regenerate the studies. The Task 20 runner verifies the four
input checksums before injecting sources. A15 records its random seeds and
trial denominators, and A22 records rejection counts with binomial standard
errors and Wilson confidence intervals.

Before release, rerun the designated scientific checks on the release
revision and record the exact input IDs, hashes, configuration, and outputs.
The current evidence leaves blind real-field track purity and stable-star
variability calibration open. Real difference significance is validated on
one pair, with reduced sensitivity on stars.

## Release validation checklist

For each release check, capture the commit SHA, input archive IDs and
SHA-256 values, command, configuration, output location, and outcome.
Record any skipped case with its reason.

| Check | Evidence to retain | Decision |
| --- | --- | --- |
| FITS input and masks | The extension shapes, flags and usable-pixel counts for the pinned inputs | Investigate reader or masking changes before using that product. |
| Direct detection | Task 20's recovery counts and trial denominators by SNR, threshold and companion condition | Review any change from the pinned reference configuration. |
| Short-arc motion | A15's recovery and rate error by SNR, span and displacement, with stationary controls | Keep two-epoch fits provisional and review weaker candidates. |
| Difference significance | Pair suitability, alignment and PSF matching outcomes (σ_m, f, held-out χ² and peak scatter), blank-sky residual statistics, then the Task 17 tail counts | Keep significance disabled when a prerequisite, the Task 16 noise gate or the Task 17 tail check fails. |
| Light curves and variability | A20 compatibility reasons plus A22 rejection counts and sampling intervals | Compare within compatible passbands. Record stable-star calibration as pending until suitable observations are available. |

Task 36 records the release run and its results. The studies linked here
provide the methods and reference configurations for that run.
