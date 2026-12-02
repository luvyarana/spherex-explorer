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

## Spacecraft parallax (2 Dec)

SPHEREx is in a low Earth orbit and moves about 1,900 km in 4 minutes. Seen
from 3 AU, that shifts an asteroid by up to about 1″, so exposures taken
minutes apart in one orbit do not lie on a straight line. On Ophelia the two
August 3 exposures (4.3 minutes apart) sat 0.55″ off the line each, and one
real detection was left out of the track.

Each detection can now carry the spacecraft position at mid-exposure
(`observer_km`, from the IMAGE header's `X_SC`, `Y_SC`, `Z_SC`, geocentric).
When every member has it, the track model is

p(t) = p0 + v t + w · π(observer),

where π is the apparent shift per 1/AU seen from the spacecraft instead of
the Earth's centre, and w is the inverse distance in 1/AU. w has a Gaussian
prior centred on 0 with σ = 1 AU⁻¹ (`INVERSE_DISTANCE_PRIOR_SIGMA`,
provisional): a two-member seed then widens its prediction by the plausible
parallax, and three or more members fix w from the data. The prior stands in
for the extra parameter, so dof stays 2n − 4. The same fit is used by
association, Task 22 motion and the A14 packet.

| Case | Result |
| --- | --- |
| Simulated mover at 2.5 AU, two pairs of exposures 4 min apart, 48 h apart, 0.05″ errors | One 4-member track, χ²/dof < 3, distance within 10%; without observer positions the line misfits (χ²/point > 20) |
| Distant mover (10⁹ AU) | w consistent with 0 |
| Ophelia, 4 DR1 D2 exposures (with the ePSF fix of PR #25) | One track with all 4, χ² 4.3 for 4 dof, 23.28″/h, distance 2.85 ± 0.68 AU, no review flags |

## Confidence tier for seeds (2 Dec)

Agreed with Sainy on PR #23, from her A15 stationary controls. A track is
**high-confidence** when some pair of its members has a rate whose speed,
minus 4 times its largest rate uncertainty, still reaches the rate floor
(`clears_rate_floor`, `SEED_SIGNIFICANCE_SIGMA = 4`). Otherwise
`high_confidence` is false and A13 adds the review flag
`low_seed_significance` (shown in the A14 packet). **No track is dropped**:
the 4σ cut costs about 20% of real movers near the 0.5″/h floor, so those
stay visible as review-only.

Why 4σ and not 3σ: a stationary pair only fails the stationary test past
√11.8 ≈ 3.4σ, so a 3σ bound passes almost every such pair. 4σ is clear of it.

| Check | Result |
| --- | --- |
| 4 stationary sources, 3 epochs over 2 h, 1,000 fields, SNR 6 / 10 / 20 | 24 fields with a false track; **0** of them high-confidence |
| 1.6″/h mover over 2 h, 0.5″ errors | kept, flagged `low_seed_significance` |
| 20″/h mover | high-confidence, no flag |

## Limits

- Motion is a straight line in the tangent plane plus spacecraft parallax:
  fine over hours to a few days. Curved (orbital) motion over long arcs is
  task 22.
- The inverse-distance prior suits the main belt and beyond; near-Earth
  objects (w ≫ 1) need a wider prior.
- The A14 packet predicts a missing epoch with the spacecraft position from
  that epoch's input plane; without a plane the parallax term is left out
  (up to ~1″ for the main belt).
- Every pair of epochs is tried as a seed: fine for the tens of detections
  per field in fixtures; real fields will need a spatial index on the seeds.
