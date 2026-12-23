# 2026-12-23: Two outside comparisons on the site (#895)

- **Objective.** Show JALEN's forecasts next to closing lines, and JALEN's ratings on Hoop Impact Bench (HIB), without mixing the two.
- **Done.** `bil.evaluation.track_market` writes market totals only. `bil.site.impact_bench` fetches HIB's files and scores JALEN with its rules. The nightly site build runs both first, and keeps the old file if one fails. New page `/research/ratings`, new section on the Track Record. Decision: ADR-0114.
- **Check of the HIB rules.** The code reproduces HIB's published reference row on both boards within rounding, and refuses JALEN's row otherwise.

| Test (2026-27 so far) | JALEN | Others |
| --- | --- | --- |
| Margin RMSE, 433 games to Dec 21 | 13.95 | closing line 13.77 (gap +0.18, 95% range −0.01 to +0.36), Simple Elo 14.52 |
| Log loss | 0.614 | closing line 0.604, Simple Elo 0.660 |
| Winners | 67.7% | closing line 66.3%, Simple Elo 63.3% |
| HIB daily board, net error, 338 games | 3.00 (90% range 2.48 to 3.48), about level with DARKO | EPM 2.31, xPM 2.42, xRAPM 2.64, Pulse 2.71, OpenRAPM 2.94, LOKI 3.04 |
| HIB preseason board, net error, 437 games | 4.06, ninth of 11 | xPM 2.85, EPM 3.55, LEBRON 3.94, xRAPM 4.17 |

- **Limits.** JALEN was chosen partly on this season's games and its past ratings were computed later, so both scores can flatter it. JALEN's zero is not the league average: the average player, by minutes, is about +1.35. HIB's main test removes that shift.
- **Not done, on purpose.** No official HIB submission (deferred in the issue), and none of these results is used to change a model.
- **Next.** The installed nightly job shows this only after a reinstall at a newer revision.
