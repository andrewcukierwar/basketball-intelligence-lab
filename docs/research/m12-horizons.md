# Multi-year, rookie, missed-game and playoff forecasts (#793)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Original** design, **Experimental** results.
Protocol, written first: [m12-horizons-protocol.md](m12-horizons-protocol.md).

Development is 2021-22 and 2022-23 and made every choice. "Later" is 2023-24 to 2025-26. Nothing here is live.

## Summary

| Part | Chosen | Later seasons |
| --- | --- | --- |
| Impact, 1–5 years ahead | rating, age curve and exposure | better than carrying ratings forward at every horizon |
| Box-score skills, 1–5 years ahead | fitted slope and age curve | better at every horizon, more so further out |
| Rookies | draft, combine and college | a third less squared error than the average rookie |
| Missed games, before the report | rest, workload, age and history | log loss 0.322 against 0.329 |
| Games played in a season | last season, history, age and minutes | CRPS 12.3 against 12.9 games |
| Playoff minutes | squared regular-season minutes, blended with the series | average miss 4.6 minutes against 5.8 for last-five-game minutes |

## 1. Impact one to five seasons ahead

RMSE of game margins with the line-ups that really played, later seasons:

| Seasons ahead | 1 | 2 | 3 | 4 | 5 |
| --- | --- | --- | --- | --- | --- |
| Rating carried forward | 14.49 | 14.83 | 15.18 | 15.48 | 15.67 |
| Chosen | **14.34** | **14.69** | **14.99** | **15.19** | **15.28** |

- **Age:** for the 2025-26 forecasts, offence falls steadily from the early twenties: three seasons ahead, a 23-year-old
  gains about 1.0 per 100 and a 33-year-old loses 1.3, relative to age 27. Defence improves until about 25, then holds.
- **Regression:** three seasons ahead, about 0.7 of an offensive rating survives and 0.9 of a defensive one. Defensive ratings start out
  more shrunk.
- **Box rates added nothing** beyond the rating (later −/+: +0.77 in squared error, interval −0.52 to +2.05).
- **Uncertainty:** 80% ranges held 79–82% of estimated deviations at every horizon. By group it ranges from 68% (players with few
  possessions, offence, five years out) to 89%. True ratings are never observed, so this checks the model's own
  arithmetic, not the truth.
- An established player's typical deviation from forecast grows from 1.3 to 1.9 per 100 on offence between one and five
  years, and from 1.0 to 1.2 on defence.

## 2. Box-score skills

Average squared error relative to carrying the skill forward:

| Seasons ahead | 1 | 2 | 3 | 4 | 5 |
| --- | --- | --- | --- | --- | --- |
| Development | 0.977 | 0.976 | 0.954 | 0.947 | 0.942 |
| Later | 0.984 | 0.983 | 0.978 | 0.969 | 0.956 |

- Shot volume gains most. Offensive rebounds and steals got **worse** three or more years out (up to 11% higher RMSE for
  offensive rebounds), because league-wide change overtook what older seasons teach.
- **Coverage check: partly failed.** Most statistics fall within 75–85%. Blocks (88–90%), fouls and free-throw
  percentage are too wide. Two-point percentage and shot volume fell to 70–75% in development.
- This does not reopen the earlier next-game result that age adds nothing to Skills. These are season-level horizons.

## 3. Rookies

| Added inputs | Later change in squared error |
| --- | --- |
| Draft pick, age, height | −19% [−25, −13] |
| Combine | none |
| College rates | −15% [−19, −12] |
| G League rates before the debut | none |

- Percentages are of the average-rookie baseline. Best on shot mix, rebounds, blocks and assists; three-point percentage barely moves (3%).
- For impact on margins, draft and college inputs both helped in development. Later they pointed the same way, but neither interval
  excludes zero.
- G League lines cover 6 to 21 debutants a season, so "none" means unproven rather than useless.

## 4. Missed games

- Before any report, workload and player history give a small, reliable gain. For players who played the previous game, log
  loss falls from 0.280 to 0.273.
- **Too low on back-to-backs:** 8.8% forecast against 11.5% real. Absences have risen since 2013-14 and the fit weighs old
  seasons equally.
- **Listed rest is close to unpredictable** this early: the 217 later rest absences had an average forecast of 16%, against 15% overall.
- Adding the previous game's report status failed in development, while its first seasons were still being learned. It helped later
  (−0.0047 [−0.0057, −0.0037]). It was not selected and needs a fresh test.
- "Missed" includes coach's decisions, not only injury and rest.
- **Season games:** age and minutes help. A typical miss is still 18 games. The 80% ranges hold 89%; whole-game ranges should hold
  about 85%, so they are too wide and the check fails. The model has no separate chance of leaving the league.

## 5. Playoff rotations

**Rule:** square each player's regular-season minutes and scale the team back to 240, with nobody above 44. After the
first game, blend with the series average, which counts as one game against half a game for the rule.

- Players ranked ninth and below get 31 minutes together, against 60 if regular-season minutes were kept. The rule gives 30.
- The round of the playoffs adds nothing.
- Starters' averages barely change (31.3 minutes), because the group includes top players who miss the game. The minutes come
  from the bench's share and go to whoever is available.
- Only players from the team's last five games are forecast. Returning injured players are not.

## Reproduce

`python -m bil.evaluation.m12_horizon_inputs` with `--data --panel --output`, then `python -m bil.evaluation.m12_horizons` with
`--inputs --output`. About 20 and 60 seconds. Inputs are checked against pinned hashes; outputs are private.
