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

Association links epoch detections and estimates short-arc apparent motion.
The [A15 validation](task-a15-motion-sensitivity.md) measures recovery and
rate errors across synthetic conditions and includes a prediction-seeded DR1
example. Two detections constrain a rate but give no fit degrees of freedom.
Such tracks are provisional. Stationary fluctuations, blends, competing
detections and missing epochs can weaken the evidence for a track. Reviewers
can inspect that evidence in the [A14 review packet](task-a14-review-evidence.md).
Apparent motion alone does not identify a solar-system object.

## Difference imaging

Subtraction requires compatible inputs, successful alignment, and suitable
PSF and background matching. Significance also depends on calibrated
residual uncertainty. The [Task 16 findings](task-16-difference-noise.md)
record the blank-sky checks and where they fail. The gates determine whether
the corresponding products can be used.

## Reproducing the evidence

Use the repository's pinned Python version and install the locked
dependencies with `uv sync --locked`. Follow the commands in the linked
findings to regenerate the studies. The Task 20 runner verifies the four
input checksums before injecting sources. A15 records its random seeds and
trial denominators, and A22 records rejection counts with binomial standard
errors and Wilson confidence intervals.

Before release, rerun the designated scientific checks on the release
revision and record the exact input IDs, hashes, configuration, and outputs.
The current evidence leaves blind real-field track purity, stable-star
variability calibration, and the conditions under which real difference
significance passes its gates open.
