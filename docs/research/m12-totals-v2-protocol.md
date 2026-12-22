# Protocol: totals with player scoring and learned minutes (#843)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Committed before any new version was scored. Already
seen: #791's results on every season, and that #835's minutes are more accurate but did not help margins.

## Versions

All forecast total points, overtime included, 30 minutes before tip. `full` is #791's head and the one to beat. Each version is one change on
top of the one it names.

| Version | Change |
| --- | --- |
| `minutes` | `full` with #835's `trees` minutes in every input that uses projected minutes |
| `scorers` | `minutes` plus expected points summed over both teams' players: DARKO+ v2 points per 36 × learned minutes, scaled by expected pace |
| `box` | `scorers` plus the same sums for threes, rebounds, assists, turnovers and fouls |
| `fresh` | `box`, with past games losing half their weight every 180 days instead of 365 |
| `trees` | `box` plus boosted trees fitted to what `box` got wrong, on the same inputs |

- The trees use #835's settings unchanged (200 rounds, averaged over seeds 0, 1 and 2). They are refitted at the start of each month on games finished before
  it, need 1,200 earlier `box` forecasts, and add nothing until then.
- Player rates and team states stop the day before the game. Weekly fits follow #791.

## Decision

- Choose on games from 2018-19 to 2022-23 that `full` forecasts. #791's filter rates were tuned on seasons up to 2020-21; every version shares
  them.
- A version qualifies if the 99% interval of its RMSE change against `full` is below zero and its MAE is not higher. Intervals resample
  weeks. The lowest RMSE among those that qualify wins; if none does, `full` stays.
- 2023-24 to 2025-26 is reported, not used to choose. CRPS is reported too.
- `full` must first match #791's saved forecasts.
- **No closing total is read**, for input or scoring.
- A winner becomes the offline totals head. Player lines, the simulator and anything live keep #791's until tested with it.
