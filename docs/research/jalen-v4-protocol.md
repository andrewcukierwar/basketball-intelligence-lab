# JALEN v4 protocol: the ledger (#916)

**Date** 2026-12-24 · **Evidence class** Original design, Experimental · written before any 2025-26 or 2026-27 score of v4

## What is fixed

- **Rating:** JALEN v2's rating, unchanged.
- **Pieces:** turnovers, rebounds, shot quality and shot making, on offense and defense, filtered with noise 1450, 1600, 4900 and 2450 and 0.3 times v2's process variances. Priors use the player signals, the shot-value prior and the per-stat skills with penalty 3e5. A possession is worth 1.1 points in the turnover and rebound pieces.
- **Adding up:** finished piece = size × piece + share × (rating - sum of sized pieces). Sizes and shares are fitted on 2016-17 to 2024-25 and rounded to the values in [the results](jalen-v4-results.md#the-ledger-four-pieces-that-add-up-exactly). Each side's shares are then rescaled to add to 1, so the pieces add up exactly.
- **Readable forecast:** a linear fit without intercept on home court (0 at neutral sites), projected rating gap with team term, home back-to-back, away back-to-back and a no-fans term for the seasons it applies to. It is refitted weekly on all earlier games since 2018-19, with equal weights.

## Scoring

- Report 2026-27 RMSE at T-30 for v1, v2 and the readable forecast on the same games, with week-bootstrap intervals.
- v4 is an explanation of v2, not a claim of better accuracy. It is acceptable as the published forecast only if it is no more than 0.03 worse than v2 on games recorded before tip.
- Nothing above changes in response to 2025-26 or 2026-27 results. A change makes a new candidate.
- Outside ratings and closing lines are yardsticks only.
