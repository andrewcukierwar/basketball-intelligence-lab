# M15 · What confirmed fives and inactive lists are worth to APEX (#1005, #932)

**Experimental. Nothing is adopted.** The [plan](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1005#issuecomment-8155878313) was posted before the run. It covers 3,690 regular-season and 253 playoff games of 2021–22 to 2023–24, seasons that earlier studies have already used.

The head is fitted once, on the archived T−30 minutes. Each arm only changes the minutes it scores. Starters and inactives come from records published after the games, so any live gain is **Inferred**. The ratings archive is older than the week-boundary fix of #1000.

## Results

Regular season. Lower is better. Minutes are half-L1 per team-game, with omitted players counted.

| Minutes used | Minutes error | Margin RMSE | Total RMSE | Log loss |
|---|---:|---:|---:|---:|
| T−30 | 30.53 | 13.184 | 18.326 | 0.6030 |
| Fives only | 30.94 | 13.173 | 18.332 | 0.6023 |
| Inactives only | 30.12 | 13.182 | 18.328 | 0.6028 |
| Fives and inactives (live rule) | 30.61 | 13.171 | 18.335 | 0.6022 |
| The same, odds learned without inactives | 29.92 | 13.173 | 18.329 | 0.6023 |
| Actual minutes | 0 | 13.179 | 18.277 | 0.5986 |

Differences with 95% intervals from whole-week draws:

| Comparison | Minutes | Margin RMSE | Log loss |
|---|---|---|---|
| Live rule − T−30 | +0.08 [−0.08, +0.24] | −0.013 [−0.031, +0.006] | −0.0008 [−0.0019, +0.0003] |
| Inactives only − T−30 | −0.41 [−0.46, −0.36] | −0.002 [−0.009, +0.004] | −0.0001 [−0.0005, +0.0002] |
| Live rule − fives only | −0.33 [−0.37, −0.29] | −0.002 [−0.006, +0.003] | −0.0002 [−0.0005, +0.0001] |
| New odds − live rule | −0.69 [−0.79, −0.61] | +0.002 [−0.005, +0.008] | +0.0002 [−0.0002, +0.0005] |

In the playoffs the live rule was worse than T−30: minutes +1.26 [+0.77, +1.75] and log loss +0.0022 [+0.0001, +0.0040]. Margin did not separate.

## What it says

- **The lists did not measurably improve APEX's game forecasts.** Margin and log loss lean the right way in the regular season, but every interval includes zero.
- **The live rule does not improve APEX's minutes.** The inactive list helps. The rule for benched regulars undoes that: it cuts their minutes to about 0.4 of the projection. In games with such a player, the live rule adds 0.47 [+0.23, +0.70] minutes of error. APEX's T−30 minutes already include the chance that he sits. The independent review of this study looked at the 4,031 benched regulars who were not inactive. 72% played, against learned odds of 0.33 to 0.42. They averaged 13.8 minutes, 0.79 of their T−30 projection, and the live rule gave them 7.3. So the cut is too deep. The rule was made for JALEN, which projects minutes in another way. For JALEN the fives were worth 0.019 points of RMSE ([M14](m14-tipoff.md)).
- **The new odds fail the plan's test.** They improve minutes in all three seasons, but margin in only two, and the margin interval includes zero. They are not proposed for adoption.
- **Actual minutes are not a true ceiling.** They came out no better on margin, though better than the live rule on log loss (−0.0036 [−0.0061, −0.0009]) and total (−0.058 [−0.103, −0.012]). The head was fitted on projected minutes, and actual minutes are partly a result of the score: starters sit in blowouts. A refit would be needed to say how much perfect minutes are worth.
- **APEX seldom gives 30 minutes to a player who turns out inactive.** It happened in four of 3,690 games, too few to judge.

The script makes 280 comparisons (ten groups of games, seven pairs, four measures) without a correction for their number. A single slice proves little. The size of the change is taken from the team that changed most.

## Next

One rule deserves its own registered test: for a regular who is off the five but not inactive, learn the ratio of actual to projected minutes instead of the share who play. Scenario draws and usage shifts remain open on #1005.

Reproduce in under a minute:

```sh
.venv/bin/python scripts/m15_late_lineups.py artifacts/apex-upstream/2026-12-27/refresh-20261227T160806Z OUT.json
```
