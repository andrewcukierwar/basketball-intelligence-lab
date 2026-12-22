# Partial-game and live forecasts (#796)

- **Issue:** #796; parent #790. **Branch:** `claude/issue-796-partial-live`
- **Evidence:** `retrospective_exposed`, `prospective_claim: false`. Nothing is promoted, installed or enrolled.

## Outcome

- The live head uses the clock, score, pregame forecast, possession and bonus. On 2023-24 to 2025-26 its log loss is
  0.440, against 0.490 from clock and score alone.
- On-court ratings and separate clutch settings did not pass.
- Expected starters and coach scripts add nothing to first-quarter or first-half forecasts. Neither do the real starters.
- Leads shrink by 11–16% a quarter in real scores. #795's simulator assumed 21%.

[Report](../research/m12-live.md) · [protocol](../research/m12-live-protocol.md)

## Independent review

Astra 6.3, medium effort, on the first run. Six blockers and two smaller points, all fixed and rerun; the report lists
them. The fixes had no second review.

## Next

- #794 can use the state table and the live model for win probability added.
- A live product would need a tested real-time feed (#803).
