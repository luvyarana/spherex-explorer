# Task 20 initial direct-detection metrics

## Method

Ran the Task 18 direct detector after Task 10 preprocessing on four DR1 D2
frames. Used NumPy seed 2020 and selected 200 unique 11 × 11 cutouts per
frame, for 800 trials per setting. Every cutout was fully usable and its
unmodified peak SNR was below 5. Injected pixel-centre-sampled Gaussian
sources with σ = 1.2 pixels and a random subpixel offset in each axis.
The listed signal is the added central pixel SNR. A trial counted as
recovered when a candidate peak was within 2 pixels of the injected center.
At each location, the crowding stress case added a second 10-SNR Gaussian
four pixels east of the target. It is a deliberately close companion, not
a model of the distribution of real blends.

## Recovery

| Threshold | Added central SNR | Isolated recovered / 800 | Close-companion recovered / 800 |
| ---: | ---: | ---: | ---: |
| 5 | 6 | 756 (94.5%) | 530 (66.3%) |
| 5 | 10 | 800 (100%) | 479 (59.9%) |
| 5 | 20 | 800 (100%) | 800 (100%) |
| 8 | 6 | 75 (9.4%) | 85 (10.6%) |
| 8 | 10 | 789 (98.6%) | 784 (98.0%) |
| 8 | 20 | 800 (100%) | 800 (100%) |

For each row, the denominator is 800 attempts, including trials with no
matching detection. The SNR-6 recovery is close to the earlier seeded run
(95.5% at threshold 5). The threshold-8 result shows the expected sharp loss
near the cutoff. Close companions reduce recovery at threshold 5 for the
6- and 10-SNR targets, while the 20-SNR targets remain detectable.

## Reference configuration

The regression fixture remains deterministic and continues to assert
connectivity, masked-pixel exclusion, peak location, group size, and edge,
unusable-neighbor, overflow, isolated-pixel, and neighboring-SNR diagnostics.
No threshold was selected from these exploratory results. Direct detection
remains a candidate generator. The results do not measure completeness on
crowded real fields or the positive false-discovery rate.
