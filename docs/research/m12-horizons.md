# Multi-year, rookie, missed-game and playoff forecasts (#793)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Original** design, **Experimental** results.
Protocol, written first: [m12-horizons-protocol.md](m12-horizons-protocol.md).

Development is 2021-22 and 2022-23 and made every choice. "Later" is 2023-24 to 2025-26. Nothing here is live.

## Summary

| Part | Chosen | Later seasons |
| --- | --- | --- |
| Impact, 1–5 years ahead | rating, age curve and exposure | better than carrying ratings forward at every horizon |
| Box-score skills, 1–5 years ahead | fitted slope and age curve | better at every horizon, more so further out |
| Rookies | draft, combine and college | 19% lower error than the average rookie |
| Missed games, before the report | rest, workload, age, history and the last game's report | log loss 0.322 against 0.330 |
| Games played in a season | last season, history, age and minutes | CRPS 12.3 against 12.9 games |
| Playoff minutes | regular-season minutes to a power near 2, blended with the series | average miss 4.6 minutes against 5.8 for last-five-game minutes |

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
- **Box skills added nothing measurable.** The arm used part 2's decayed per-36 skills relative to the league. The later change
  in squared error was +0.77, interval −0.52 to +2.05.
- **Uncertainty:** 80% ranges held 79–82% of estimated deviations at every horizon. By group it ranges from 68% (players with few
  possessions, offence, five years out) to 89%. True ratings are never observed, so this checks the model's own
  arithmetic, not the truth.
- An established player's typical deviation from forecast grows from 1.3 to 1.9 per 100 on offence between one and five
  years, and from 1.0 to 1.2 on defence.

## 2. Box-score skills

Mean RMSE relative to carrying the skill forward, all 13 statistics weighted equally:

| Seasons ahead | 1 | 2 | 3 | 4 | 5 |
| --- | --- | --- | --- | --- | --- |
| Development | 0.988 | 0.988 | 0.976 | 0.973 | 0.969 |
| Later | 0.992 | 0.991 | 0.988 | 0.984 | 0.976 |

- Shot volume gains most. Offensive rebounds and steals got **worse** three or more years out (up to 11% higher RMSE for
  offensive rebounds), because league-wide change overtook what older seasons teach.
- **Coverage check: partly failed.** Most statistics fall within 75–85%. Blocks (87–90%), fouls and free-throw
  percentage are too wide. Two-point percentage and shot volume fell to 71–74% at the longest horizons in development.
- Ranges use only what is known at the origin. They describe a season of at least 333 minutes or 100 attempts.
- This does not reopen the earlier next-game result that age adds nothing to Skills. These are season-level horizons.

## 3. Rookies

| Added inputs | Later change in error (RMSE) | Chosen in development? |
| --- | --- | --- |
| Draft pick, age, height | −10.3% [−12.2, −8.1] | yes |
| Combine | −0.8% [−1.9, +0.2] | yes, small |
| College rates | −8.1% [−10.1, −6.3] | yes |
| G League rates before the debut | +0.2% [−0.4, +0.7] | no |

- Percentages are of the average-rookie baseline. Best on shot mix, rebounds, blocks and assists; three-point percentage barely
  moves (2%).
- **For impact on margins, only draft information was chosen.** Its later gain points the same way but its interval includes zero
  (−0.56 [−1.18, +0.06]). Combine data made development worse, and college data added nothing measurable.
- G League lines cover 6 to 21 debutants a season, so "none" means unproven rather than useless.

## 4. Missed games

- Before the day's report, workload, player history and the status on the previous game's report each give a small gain, and each
  held later. For players who played the previous game, log loss falls from 0.281 to 0.273.
- **Still low on back-to-backs:** 10.1% forecast against 11.5% real for those players. Absences have risen since 2013-14 and the fit
  weighs old seasons equally. The highest tenth of forecasts is too high (72% against 66%).
- **Listed rest is not singled out:** the 217 later rest absences had an average forecast of 14%, against 15% missed overall. No
  separate rest model was built.
- Judged: anyone listed at the team's previous game with at least five appearances in the last ten, averaging
  15 minutes. So a player traded that day counts as missing.
- "Missed" includes coach's decisions, not only injury and rest.
- **Season games:** age and minutes help. A typical miss is still 18 games. The 80% ranges hold 89%; whole-game ranges should hold
  about 85%, so they are too wide and the check fails. The model has no separate chance of leaving the league. Traded players can pass 82 games; they count as 82.

## 5. Playoff rotations

**Rule:** raise each player's regular-season minutes to a power and scale the team back to 240, with nobody above 44. The power is
refit before each postseason and came out at 1.9 or 2.0, so squaring is a fair shorthand. After the first game, blend with the
series average: each game played counts as one, the rule as half a game.

- Players ranked ninth and below get 31 minutes together, against 60 if regular-season minutes were kept. The rule gives 30.
- Letting the power change by round adds nothing. The chosen `series` arm still carries round powers, which are nearly equal.
- Starters' averages barely change (31.3 minutes), because the group includes top players who miss the game. The minutes come
  from the bench's share and go to whoever is available.
- Only players from the team's last five games are forecast. Returning injured players are not.

## Reproduce

`python -m bil.evaluation.m12_horizon_inputs` with `--data --panel --output`, then `python -m bil.evaluation.m12_horizons` with
`--inputs --output`. About 20 and 60 seconds. Processed inputs are checked against pinned hashes; combine
files are hashed into the output but not pinned. Outputs are private.
