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
product. This is an overflow diagnostic based on the product flag. Spike
diagnostics still need dedicated criteria and fixtures.
Dipole diagnostics and signed residual storage with artifact lineage belong
to the difference-image path. Real-frame completeness and false-positive
rates remain to be measured before choosing operating thresholds.
