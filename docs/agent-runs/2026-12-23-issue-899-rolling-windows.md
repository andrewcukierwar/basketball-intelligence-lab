# Issue #899: rolling windows and HIB's margin error

- **Issue / branch:** #899, `claude/issue-899-windows`. Decision: ADR-0116.
- **Evidence class:** Documented (HIB's per-game forecasts), Original (JALEN's rows, windows, market totals).

## Done

- Track Record: a picker for the last 7 days, 30 days or the season changes the scores and the game list. JALEN, BIL-Joint, Simple Elo, Home edge and the closing line are scored on the same games, now with W–L.
- `/research/ratings`: margin RMSE from HIB's `daily_games.csv`, with the same picker, for JALEN, every HIB rating and the consensus. BILL's pregame forecast and the closing line are italic rows, under a note that the ratings use realized minutes and a scale fitted to the season.
- The site data has schema 1.10. Rebuild the site after an update of the web server.

## What the real data says (games to 2026-12-22)

| Margin RMSE | 7 days | 30 days | Season |
| --- | --- | --- | --- |
| Track Record games | 55 | 189 | 436 |
| JALEN | 12.46 | 13.18 | 13.92 |
| BIL-Joint | 12.46 | 13.17 | 13.91 |
| Simple Elo | 13.08 | 13.83 | 14.50 |
| Closing line | 12.47 | 13.23 | 13.74 |

On HIB's 337 matched games of the season: EPM 13.62, xPM 13.62, closing line 13.65, BILL pregame 13.75, JALEN 13.79, consensus 13.79, xRAPM 13.84, Pulse 13.90, DARKO 13.99, LOKI 14.01, ARC 14.03, OpenRAPM 14.22, BPM 14.24.

JALEN is level with the closing line over the last 7 and 30 days, and behind it over the season. The short windows are too small to call either a trend.

## Findings

- HIB's per-game columns are not raw rating sums: they lie on one line fitted to all games of the season. JALEN is fitted the same way, and only shown while the code reproduces HIB's column for last season's RAPM to within a hundredth of a point.
- One HIB game (0022600189) has no JALEN forecast, so it is left out for every row.
- Most forecasts here are replays, and JALEN was chosen partly on this season's games. Both can flatter it.

## Next

- Check the rights to the window totals of the closing line before a public site (#874).
