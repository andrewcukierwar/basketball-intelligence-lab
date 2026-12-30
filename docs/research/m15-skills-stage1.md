# M15 · Stage 1 of the skills challenger: estimated skills (#1031, delivery 2 of #1038)

**27 of 28 skills pass the registered gate on 2018–21, and 25 of 28 repeat it on 2021–24.** The gains are steady but mostly small. Whether they reach game margins is not tested here; that is the thin slice, next. Evidence class: **Experimental**, retrospective. The settings were [registered](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1031#issuecomment-8198337540) before any score. No EPM output or market data was read, and 2024–25 onward stays closed.

## What was built

`src/bil/models/skills_1031.py` forecasts each of the 28 stats of [the player-game table](m15-player-games.md) for a player's next game. It learns per stat how fast old games fade, by days and by possessions at once, how strongly a player is pulled to the mean of players like him, and how the stat moves with age. Counts are compared with the league as a ratio, shares as a difference. All 28 stats for three seasons take one minute.

## Result

Each number is the extra gain over the best control, as a share of what that control gains on the plain league rate. The controls are season to date, the design of `m12_skills_v2`, and APEX's box rates where it has them. Intervals come from draws of whole weeks.

| Skill | 2018–21, gate | | 2021–24, check |
|---|---|---|---|
| Twos attempted | +3.6% [+3.1, +4.1] | Pass | +3.8% [+3.4, +4.2] |
| Threes attempted | +4.7% [+3.1, +6.8] | Pass | +5.2% [+3.6, +7.3] |
| Free throws attempted | +1.5% [+1.0, +1.9] | Pass | +2.0% [+1.5, +2.5] |
| Two-point % | +4.7% [+3.1, +6.4] | Pass | +4.8% [+3.2, +6.3] |
| Three-point % | +12.9% [+0.4, +25.7] | Pass | +11.7% [-1.4, +24.1] |
| Free-throw % | +2.5% [+1.4, +3.7] | Pass | +1.7% [+0.5, +2.7] |
| Assists | +2.4% [+2.0, +2.8] | Pass | +2.8% [+2.4, +3.1] |
| Turnovers | +3.0% [+2.3, +3.7] | Pass | +2.6% [+1.8, +3.4] |
| Touches | +5.7% [+4.6, +7.1] | Pass | +6.2% [+5.8, +6.6] |
| Passes | +6.3% [+5.2, +7.9] | Pass | +6.3% [+5.8, +6.8] |
| Secondary assists | +5.9% [+4.1, +7.6] | Pass | +5.0% [+3.5, +6.6] |
| Screen assists | +2.8% [+2.5, +3.2] | Pass | +2.3% [+2.0, +2.6] |
| Offensive rebound chances | +3.1% [+2.5, +3.7] | Pass | +2.4% [+2.1, +2.8] |
| Defensive rebound chances | +2.7% [+2.1, +3.3] | Pass | +2.1% [+1.8, +2.5] |
| Offensive rebounds per chance | +26.3% [+15.8, +37.4] | Pass | +6.7% [+2.2, +11.6] |
| Defensive rebounds per chance | +15.5% [+10.7, +20.1] | Pass | +14.6% [+11.8, +17.5] |
| Steals | +1.6% [+0.3, +2.9] | Pass | +1.0% [-0.0, +2.0] |
| Fouls | +6.2% [+4.9, +7.7] | Pass | +5.6% [+4.2, +7.0] |
| Blocks | +1.0% [+0.5, +1.6] | Pass | +1.2% [+0.7, +1.7] |
| Rim shots defended | +2.5% [+2.0, +3.0] | Pass | +2.2% [+1.8, +2.7] |
| Rim % allowed | +9.1% [+6.8, +11.5] | Pass | +10.0% [+7.5, +12.6] |
| Contested shots | +3.2% [+2.5, +3.8] | Pass | +3.1% [+2.7, +3.6] |
| Deflections | +4.0% [+2.7, +5.4] | Pass | +2.2% [+1.3, +3.1] |
| Box-outs | +6.0% [+4.8, +7.2] | Pass | +3.5% [+2.9, +4.2] |
| Two-point % of players guarded | +25.2% [+12.6, +36.9] | Pass | +18.6% [+6.5, +31.1] |
| Three-point % of players guarded | no gain | **Fail** | no gain |
| Turnovers of players guarded | +7.5% [+4.6, +10.4] | Pass | +2.3% [+0.6, +4.0] |
| Usage of players guarded | +10.0% [+6.5, +13.9] | Pass | +5.7% [+2.5, +9.0] |

- **Three-point % allowed fails.** Even the best control hardly beats the league rate, so it is close to pure luck. As registered, the skill falls back to its control.
- **Three-point % and steals** pass, but in the check seasons their intervals just include zero, with the same sign.
- **Our earlier engine is the strongest control** for most stats. Per-stat clocks and a better starting point add 2–6% to it for volume stats, and more where history is short or noisy.

## Where the gain comes from

| Slice | Stats that improve, 2018–21 | 2021–24 |
|---|---|---|
| First 60 days | 27 of 28 | 26 |
| First-year players | 24 | 26 |
| Fifth of rows with least history | 26 | 27 |
| First 20 games after changing teams | 27; clear for 23 | 28; clear for 18 |

Offensive rebounds per chance is worse for first-year players and thin histories in 2018–21.

Knowing tonight's opponent improves 26 of 28 stats further in both periods, and does not help three-point % or free-throw %. This was reported only and chose nothing. It supports opponent interactions in Stage 3.

## What the fits say

- Shot volume and passes fade fast: half the weight is gone after about 100 days for twos, 50 for touches, with possessions fading them further.
- Percentages fade slowly and are pulled hard: three-point % by 120 to 165 attempts, rim % allowed by about 130.
- The clocks move between summers while the loss hardly does, as in [our 2022–23 study](skill-decay-2022-23.md). Single half-lives should not be read as facts about players.
- Touches and passes sit near the shortest possession half-life allowed (1,000). The bound was kept as registered; a faster clock might do slightly better.

## Checks

| Check | Result |
|---|---|
| Made-up players with known skills, drift and aging | Recovered (12 tests) |
| A halving of the whole league's rate in one summer | Players keep their order and level |
| Real games from February 1, 2021 altered, four stats | Earlier forecasts move by at most 4·10⁻¹³, which is rounding; later ones by 18% to 73% |
| Designs tried | One per stat. No setting was changed after a score |

The tests found one leak before any real run: the opponent term was scaled with the size of all games, including later ones. It now uses earlier days only.

## Limits

- Height, weight and position are today's values, not those of the time.
- Birth dates are missing for up to 40% of minutes before 2001–02. Age is then guessed from the first season.
- APEX's tracking rates are inputs to a regression, not forecasts, and were not compared.
- A better next-game skill is not yet a better rating. In [JALEN v4](jalen-v4-results.md) better skills did not improve games.

```sh
python scripts/m15_skills_stage1.py fit TABLE OUT --seasons 2019 2020 2021
python scripts/m15_skills_stage1.py score OUT --seasons 2019 2020 2021
```
