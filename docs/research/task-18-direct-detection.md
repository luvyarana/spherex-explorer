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
