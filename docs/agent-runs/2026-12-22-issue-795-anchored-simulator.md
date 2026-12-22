# Anchored game and player simulator (#795)

- **Issue:** #795; parent #790. **Branch:** `claude/issue-795-anchored-simulator`
- **Evidence:** `retrospective_exposed`, `prospective_claim: false`. Nothing is promoted, installed or enrolled.

## Outcome

One simulation now gives scores and eight player stats that balance in every draw and agree with #791 and #792. It runs
about 39,000 draws a second on one core, against about 570 before. Seven of eight preset checks pass on 2023-24 to
2025-26. The home and away correlation misses: 0.335 against a real 0.276, limit 0.05.
[Report](../research/m12-anchored-sim.md) · [protocol](../research/m12-anchored-sim-protocol.md)

## Decisions

- Whole-game counts by quarter instead of a possession loop. There is no lineup by minute, so #567's sampler is unused.
- The issue's covariance targets came from 40 games and were replaced with full-season values.
- The failed check was not tuned away. The real value moved after the development seasons.

## Independent review

Astra 6.3, medium effort, on the first run. Three blockers and three smaller points, all fixed and rerun; see the report.
The fixes had no second review.

## Next

- A rolling refit of the constants could follow the drop in home and away correlation.
- #796 can check the lead-reversion term against real quarter scores.
