# Calibrated player stat lines (#792)

- **Issue:** #792; parent #790. **Branch:** `claude/issue-792-player-lines`
- **Evidence:** `retrospective_exposed`, `prospective_claim: false`. Nothing is promoted, installed or enrolled.

## Outcome

Eight stats have expected counts, percentiles and over chances. On later seasons RMSE is 2.3–3.5% below the last-10-game
baseline on the same minutes, mostly from the DARKO+ v2 skill rates. Usage from teammates listed out at T−30 helps
points, assists, turnovers and fouls a little. It passed on development for rebounds but is not confirmed on later
seasons. [Report](../research/m12-player-lines-v2.md) · [protocol](../research/m12-player-lines-v2-protocol.md)

## Independent review

Astra 6.3, medium effort, read-only, on the first run. All six findings were fixed and everything was rerun; they are
listed in the report. The turnovers mean changed from `kalman` to `redistribution`; no other choice moved. The fixes had
no second review.

## Not done

- Joint or combined stats (such as points plus rebounds): #795.
- Any comparison with market lines.

## Next

#795 can read `lines.csv` for player means and percentiles, and #791's `forecasts.csv` for team totals and pace. For
scoring on development, use `weekly_choice.csv` in place of `forecasts.csv`. Player arms in `lines.csv` were chosen on
all of development, so #795 should judge itself on the later seasons or make that choice weekly too.
