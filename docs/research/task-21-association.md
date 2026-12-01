# Task 21: cross-epoch association

**Acceptance criterion:** fixture links handle competing neighbours, missing
epochs and stationary controls; disallowed rates are excluded.

**Code:** `workers/reduction/spherex_reduction/association.py`.
**Tests:** `tests/test_association.py`, 11 tests.

## Method

Inputs are A12 epoch detections from several epochs. Positions are compared
in the gnomonic tangent plane around each seed, built from unit vectors, so
association works across RA 0/360 and over the poles.

| Step | Rule |
| --- | --- |
| Stationary pairs | Zero motion fits the pair: χ² of the offset under the combined covariances ≤ 11.8 (2-D, about 3σ). Recorded as controls |
| Fixed sources | Stationary partners in at least 2 other epochs, or in the only other epoch. Never seed or join a track. One coincidence, such as two movers crossing, is not enough |
| Seeds | Pairs of moving detections from two epochs, at a rate inside `RateWindow` (default 0.5–300″/h). Others are excluded and counted |
| Extension | Predict the seed's motion to each other epoch. The best detection with χ² ≤ 11.8 (detection covariance plus prediction uncertainty) joins; the rest inside the gate are kept as **alternatives**. An epoch with none is **missing**, recorded and not filled |
| Fit | Weighted least squares, constant velocity. Each member's `match_score` is its χ² (decision 7); the track reports total χ², degrees of freedom, rate and direction |
| Ranking | More members first, then χ²/dof. A two-detection track always fits perfectly (0 degrees of freedom), so it must not outrank a longer one |

## Results (fixtures with 0.5″ errors)

| Fixture | Result |
| --- | --- |
| Mover (20″/h) among 4 stars, 4 epochs | Found, rate and direction exact; the 4 stars are 24 stationary pairs, never in a track |
| Neighbour 1″ from the mover at one epoch | The true detection joins; the neighbour is kept as an alternative, so the track is flagged ambiguous |
| Mover absent at epoch 2 | Track of 3, epoch 2 listed as missing |
| 1000″/h, or 1″/h with a 2–300″/h window | No track; all pairs counted as rejected |
| Two movers meeting head-on | Two separate tracks; their crossing points are recorded as stationary pairs only |
| Across RA 0; over the north pole | Found, rate exact |
| Random 0.5″ position noise, 6 epochs | Found, χ² below the 99.97th percentile for 8 degrees of freedom |
| Input order reversed | Identical result |

## Bugs the fixtures found while building this

- Ranking by χ²/dof alone put every two-detection pair (a perfect fit)
  above the real four-detection track.
- Two different stars in two epochs can look like a plausible mover, so
  stars leaked into tracks until any detection repeating in other epochs
  was treated as fixed.
- Requiring only one stationary partner turned two crossing movers into
  "stars"; two partner epochs are now needed.

## Limits

- Motion is a straight line in the tangent plane: fine over hours to a few
  days. Curved (orbital) motion over long arcs is task 22.
- Every pair of epochs is tried as a seed: fine for the tens of detections
  per field in fixtures; real fields will need a spatial index on the seeds.
