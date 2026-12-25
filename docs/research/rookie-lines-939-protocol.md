# Do more college and EuroLeague lines help forecast rookies? Protocol (#939)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Written before scoring.

**Target.** Game Score per 36 minutes in a player's first NBA regular season, for players with at least 250 minutes. Debuts 2010-11 to 2025-26. 2026-27 is not read.

**Forecast.** Ridge regression on the logarithm of the draft pick (61 if undrafted) and the player's last season before his debut: points, assists, rebounds, steals, blocks and
turnovers per 40 minutes and true shooting. Each rate is standardized within its source on the training players, multiplied by minutes / (minutes + 300), and zero without a line. Each source has
its own intercept. The slopes are shared. The penalty is 10, on standardized inputs, and is not tuned. Rows are weighted by minutes, at most 1,500. Each debut season from 2016-17 to 2025-26 is forecast from
the debut seasons before it.

| Arm | Lines |
| --- | --- |
| `pick` | None |
| `old` | College lines of #674 |
| `college` | #674's and the new college lines |
| `euroleague` | All college lines and EuroLeague lines. A player with both uses the later |

**Rule.** Weighted RMSE, resampling players 10,000 times, seed 535. `college` is compared with `old`, and `euroleague` with `college`. A source helps if its 95% interval is below zero.
The EuroLeague players are also shown alone. No model changes on the strength of this test.
