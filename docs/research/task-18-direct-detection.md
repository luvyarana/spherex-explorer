# Task 18 direct source detection

Direct mode takes the background-subtracted science image and per-pixel noise
from Task 10. A pixel enters a candidate when it is usable and its positive
science-to-sigma ratio meets the caller's threshold. Eight-connected pixels
form one candidate, and the caller can set a minimum group size. Peak
coordinates are zero-based pixel centers.

Each candidate reports its peak signal-to-noise ratio and the number of
selected pixels. An edge flag indicates that any selected pixel touches the
image boundary. A separate flag indicates that any selected pixel borders an
unusable pixel, including diagonally. Both flags preserve the candidate for
review. The unusable-pixel flag can reflect several quality conditions and
does not identify which condition triggered it.

FITS fixtures exercise detection on the science image without a reference
image. They cover diagonal connectivity, rejection of masked and negative
peaks, minimum group size, and edge and mask diagnostics.

Candidates also report adjacency to pixels marked OVERFLOW by the FITS
product. This is an overflow diagnostic based on the product flag. A one-pixel group with all eight surrounding pixels usable is flagged
as a possible spike. The flag is threshold-dependent and preserves the candidate
for inspection.
Dipole diagnostics and signed residual storage with artifact lineage belong
to the difference-image path. Real-frame completeness and false-positive
rates remain to be measured before choosing operating thresholds.


## DR1 diagnostic counts

Ran Task 10 preprocessing and direct detection on four full D2 DR1 exposures.
Each cell lists total candidates, possible spikes, and candidates touching an
overflow pixel, in that order.

| Exposure | SNR ≥ 5 | SNR ≥ 8 |
| --- | ---: | ---: |
| 2025W19_2B_0346_1D2 | 28,190 / 10,680 / 122 | 18,741 / 7,324 / 119 |
| 2025W20_2D_0065_1D2 | 28,259 / 10,314 / 158 | 19,475 / 7,576 / 156 |
| 2025W31_1A_0538_4D2 | 24,304 / 8,107 / 163 | 16,824 / 5,447 / 159 |
| 2025W31_2A_0552_1D2 | 26,077 / 9,804 / 145 | 18,067 / 6,718 / 141 |

About 32–39% of candidates received the possible-spike flag across these runs.
A compact astronomical source can produce the same pattern when its adjacent
pixels fall below threshold. Measuring artifact rates and completeness requires
labeled candidates or injected sources.

## Injected source recovery on DR1 backgrounds

Used the same four frames and selected 200 random 11 × 11 cutouts per frame
with NumPy seed 18. Every cutout pixel had to be usable and below SNR 5
before injection. Each cutout retained the full-frame sky subtraction and
its original variance. At each location, a pixel-centre-sampled Gaussian
with σ = 1.2 pixels was offset uniformly by up to half a pixel in each axis.
The injected amplitude was scaled so the central sample added 6, 10, or 20
times the local noise. Each configuration reused the same locations and
offsets. A recovery required a candidate peak within two pixels of the
injected centre. Where several peaks matched, the highest-SNR peak supplied
the spike flag.

| Detection threshold | Added central SNR | Recovered / 800 | Flagged among recovered |
| ---: | ---: | ---: | ---: |
| 5 | 6 | 764 (95.5%) | 96 (12.6%) |
| 5 | 10 | 800 (100%) | 0 |
| 5 | 20 | 800 (100%) | 0 |
| 8 | 6 | 78 (9.8%) | 64 (82.1%) |
| 8 | 10 | 788 (98.5%) | 77 (9.8%) |
| 8 | 20 | 800 (100%) | 0 |

The possible-spike diagnostic also flags recovered compact sources, especially
near the detection threshold. Keep it as a review flag. These recovery rates
apply to clean cutouts and this Gaussian profile. Masked or crowded locations,
different source profiles, and the false-positive rate across a full frame
remain unmeasured.

## Negative-image control

Negated the background-subtracted science plane in each full DR1 exposure,
retaining its original mask and variance. Ran the same detector with a
minimum group size of one. Each cell gives the total number of negative
groups followed by the number flagged as possible spikes.

| Exposure | SNR ≥ 5 | SNR ≥ 8 |
| --- | ---: | ---: |
| 2025W19_2B_0346_1D2 | 238 / 173 | 54 / 38 |
| 2025W20_2D_0065_1D2 | 210 / 166 | 58 / 49 |
| 2025W31_1A_0538_4D2 | 127 / 97 | 5 / 4 |
| 2025W31_2A_0552_1D2 | 125 / 96 | 5 / 5 |
| Total | 700 / 532 | 122 / 96 |

The negative counts are 0.66% and 0.17% of the positive candidate counts
at thresholds 5 and 8, respectively. The control measures the negative
tail after preprocessing. Positive-only artifacts and asymmetric
background errors can make contamination on the positive side differ
from these ratios, so a labeled or controlled sample is still needed
to estimate the positive false-discovery rate.

## Neighbor SNR diagnostic on injected sources

On four DR1 frames, injected 6-SNR Gaussian sources were recovered as
one-pixel candidates with a finite neighboring SNR in 111 cases. The
highest usable neighbor had median SNR 4.73, with a 10th–90th percentile
range of 4.19–4.96. This shows that the new field can preserve positive
sub-threshold evidence around some isolated candidates. Most injected
sources were grouped into multiple pixels at higher amplitudes, so the
field is intentionally unset for those groups. It is a review aid, not
a classifier: it does not by itself distinguish a cosmic ray from a
faint source.

## Residual mode

`residuals.py` groups the Task 17 masks of a difference image that passed
every gate. Each sign is grouped on its own with eight-connected pixels. A
residual keeps its peak pixel, signed peak Z, pixel count and flags. Nothing
is dropped: the flags mark an image edge, a masked neighbour (saturated
pixels are masked, so they are covered here), a single pixel, and a residual
of the opposite sign within two pixels (a dipole).

A small misalignment and a source that moved one or two pixels both leave a
dipole, so the flag asks for review and does not classify.
