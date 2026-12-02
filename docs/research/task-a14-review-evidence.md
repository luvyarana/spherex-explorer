# A14 findings: packaging candidate review evidence

**Acceptance criterion:** reviewers can trace positions to input planes and
inspect alternative links, masks and flags.

**Code:** `workers/reduction/spherex_reduction/review_evidence.py`.
**Tests:** `tests/test_review_evidence.py` (19 on constructed scenes, and one
on the real l2b-v20 FLAGS plane).

## What a reviewer gets

`build_review_packet(track, ...)` turns one Task 21 candidate track into a
`ReviewPacket` (JSON-ready with `to_dict()`, format version `1.0`). It never
changes the track: `track_keys` are its member keys, in time order.

| Part | Contents |
| --- | --- |
| Track | Rate (arcsec/h), position angle, χ², degrees of freedom, flags |
| Members | Archive ID, image plane, pixel centroid, RA/Dec with its covariance, flux, `match_score`; the position the fitted track predicts at that time, with its covariance, and the east/north residual in arcsec |
| Alternatives | For each epoch with competing detections in the gate: each one's pixel and sky position, and its χ² against the prediction (best first). Keys whose detections were not supplied are listed as unresolved, never dropped |
| Missing epochs | The predicted position and its uncertainty, and why nothing was found there (below) |
| Masks and flags | With the input planes: the FLAGS names set in a 3 × 3 box around each position, whether the task 9 policy rejects any, and the file URI and SHA-256 |

**Why a missing epoch is missing**, from its predicted pixel:

| Reason | Meaning |
| --- | --- |
| `off_image` | The prediction falls outside the image |
| `outside_gate` | A supplied detection from that epoch lies within χ² 100 of the prediction but outside the association gate. It is listed as `nearest` so the reviewer sees it (format 1.1) |
| `masked` | It falls on pixels the quality policy rejects |
| `not_detected` | Clean pixels, but nothing was found: the most informative case |
| none | No FLAGS plane, so masked and undetected cannot be told apart |

## Flags

A13's flags (`provisional`, `missing_epochs`, `competing_detections`, and
`poor_fit`, `member_outliers`, `outside_rate_window` only when the caller
supplies those limits) plus the four review
flags agreed in the PR #16 review:

| Flag | When |
| --- | --- |
| `blended_member` | A member's Task 19 fit group has more than one source: a neighbour can pull its centroid off the track |
| `masked_member` | The quality policy rejects a pixel near a member |
| `possible_proper_motion` | Task 22: even the slowest plausible speed is within a star's (11″/yr) |
| `rate_near_window_edge` | The rate is within 10% of either end of the rate window |

Every flag prompts a review; none rejects a track (agreed with Sainy).

## Results

- **Tracing:** every member's archive ID, plane, pixel, sky position and
  flux equal its A12 detection. On noise-free movers the prediction passes
  within 0.001″ of each member, including tracks across RA 0 and near the
  north pole, and the residual's χ² equals the member's `match_score`.
- **Alternatives:** a neighbour 1.2″ from the true position at one epoch is
  listed with a worse χ² than the chosen member and inside the gate.
- **Missing epochs:** the predicted position is within 0.01″ of the true
  one, with a smaller uncertainty than one detection's. The three reasons
  and the no-FLAGS case are each tested.
- **Real FLAGS plane:** `input_plane` reads the 2040 × 2040 l2b-v20 1D2
  FLAGS plane with its documented bit names, and a NONFUNC pixel is
  reported and rejected.

## Worked example: 171 Ophelia

`scripts/build_ophelia_packet.py` builds the packet from the five full DR1
D2 exposures (July 30 `0538_1`, `0538_2`, `0538_4`; August 3 `0552_1`,
`0552_3`). Each is fitted with its ePSF at a seed interpolated between the
two IRSA MOST predictions, so the example is prediction-seeded, not a
blind search. The output is `docs/research/data/task-a14-ophelia-packet.json`.

| Quantity | Value |
| --- | --- |
| ePSF fits | four clean (6.0–6.7 mJy); `0538_4` flag 1 (masked at Ophelia), left out |
| Track | all four clean detections, 23.283″/h at position angle 75.4° |
| Fit | χ² 4.3 for 4 dof, with spacecraft parallax (Task 21) |
| Distance from the parallax | 2.85 ± 0.68 AU |
| Review flags | none |
| Residuals | under 0.2″ per member |

The fluxes rely on the ePSF normalization fix (PR #25, merged 2 Dec); rerun
on `main` after the merge, the script reproduces the committed JSON exactly.
Before the parallax term and the 0.17″ astrometric floor, the
same detections split into separate two- and three-detection tracks.

## Limits
- Blend information must be passed in from Task 19's group sizes. It is not
  yet stored per detection in the database.
- The packet shows evidence; image cutouts for display are the API and
  frontend's job (task 11 previews).
