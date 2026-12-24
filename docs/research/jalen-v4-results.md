# JALEN v4: first pass through the ten ideas (#916, #909, #915)

**Date** 2026-12-24 · **Evidence class** Experimental, `retrospective_exposed` · seasons through 2024-25 only

Game R² is out-of-season R² for luck-adjusted points per 100, one row per team and game, with pregame floor shares. v2's ratings score 0.1756. A gain of 0.0010 is worth roughly 0.006 RMSE. Terms were chosen and judged on the same seasons, so gains are optimistic.

| # | Idea | Result |
| ---: | --- | --- |
| 1 | Four pieces that add up | 0.1702 with fitted weights, 0.1696 as a plain sum, untuned. **Not a better forecast** (T−30 RMSE +0.050), but the pieces match v2 at 0.98 on offense and 0.96 on defense |
| 2 | One projection per stat | Next-game error 9–13% lower for shot volume and 6% for assists against a one-year average. Alone 0.1472 against 0.1572 for the old prior. Added to v2: 0.1763 |
| 3 | Usage adds to 100% | 0.1760; no term above 1.7 standard errors |
| 4 | Fit the game head on luck-adjusted margins | No gain: +0.001 to +0.012 RMSE after rescaling |
| 5 | Style against style | 0.1753, worse |
| 6 | Own drift speed by age and role | 0.1741 and 0.1751, worse |
| 7 | Who guarded whom | 0.1762 from assignment difficulty alone (+0.10 ± 0.03 in the pooled fit). No live feed yet |
| 8 | Coach effects | 0.1757; the defensive effect is three standard errors, but adds little |
| 9 | Tired legs | 0.1773, nearly all back-to-backs, which the game head already has |
| 10 | Play the game many times | No gain: simulated spread does not predict the size of misses, log loss 0.6036 either way |

Ideas 2, 7 and 9 with v2 reach 0.1788. About 0.0014 of that is new to the game head, or roughly 0.01 RMSE.

Channel data are missing for 2011-12, 2013-14 and 2017-18 because those seasons have no canonical possession rows. They cannot be rebuilt, so the pieces stay filled from total points there.

## Where accuracy could still come from

All figures are for 2018-19 to 2024-25. "At most" uses information nobody has before the game.

| Source | RMSE it could add, at most |
| --- | --- |
| Ratings that know every later game | about 0.06 (game R² 0.1756 to 0.1855), mostly in the first 60 days |
| Knowing exactly who sits | about 0.002 |
| Knowing how long everyone plays | about 0.005 |
| Extra terms in the game head | about 0.00 |

v2 scores 13.215 at T-30 and the closing line 13.202. No rebuilt rating beat v2: skill-based priors raised the possession likelihood of v2's three targets by 92 to 135, yet games got worse by 0.015 [+0.005, +0.026].

## Yardstick check on EPM, 2026-27 (diagnosis only)

- The displayed forecasts have not changed since they were archived: 171 of 171 match. Every capture came after the games it covers.
- They do not use minutes actually played. Beyond the closing line, their weight on the minutes surprise is -0.002 ± 0.059 (240 games).
- On those 240 games EPM beats the line by 0.186 [-0.407, +0.035]. The lead is probably real, but its size is uncertain.

None of this feeds a design choice.

## First ledger, replaced the same day

The first split used turnovers, rebounds, "shot quality" and "shot making". The last two labels were wrong. The expected points behind them use the shooter's own past percentages and no shot locations, and a make above expectation counted as one point instead of two or three.
The split was replaced by the four factors below before it was scored on 2025-26 or 2026-27.

## The four factors add up exactly

Each possession's points are split with a shot worth 1.1 points. A free throw stands for 0.44 shots.

| Factor | Points of one possession |
| --- | --- |
| Turnovers | -1.1 if it had no shot and no free throw |
| Rebounding | 1.1 for each chance beyond the first |
| Free throws | points made, less 1.1 for each shot they stand for |
| Shooting | the rest: points from the field, less 1.1 per shot, plus 1.1 on every possession (a constant that no rating sees) |

"Turnovers" also holds the few possessions that ended with the clock. Shooting uses the average of actual, luck-adjusted and located points, as JALEN does.

1. Each factor is rated on its own with the existing box prior and daily filter.
2. Each is sized, and what the four leave of the player's rating is shared out. Sizes and shares come from 2016-17 to 2024-25.

| Offense / defense | Shooting | Turnovers | Rebounding | Free throws |
| --- | ---: | ---: | ---: | ---: |
| Size | 1.05 / 0.84 | 1.01 / 0.96 | 1.11 / 0.92 | 0.97 / 0.86 |
| Share of what is left | 0.64 / 0.44 | 0.30 / 0.04 | 0.05 / 0.40 | 0.01 / 0.12 |
| Slope on its own outcome, 2018-24, rules from earlier seasons | 1.06 / 0.86 | 0.97 / 1.02 | 1.09 / 0.81 | 1.04 / 0.84 |

- Before sharing, the four match v2's rating at 0.972 on offense and 0.943 on defense. On December 23, 2026, they match the live JALEN v1 rating at 0.971 and 0.963 over all 655 players.
- Sharing costs nothing: the likelihood gain on the factors' own outcomes is 4649 against 4635 before it.
- Priors from per-stat skills raise that gain to 4697, 1% more. They need much more code, so they are left out.
- The settings were chosen on these seasons, so the numbers are optimistic. The four factors describe a rating; they do not make a forecast better.

## A readable forecast

Rating gap, home court, back-to-backs and a no-fans term score 13.228 on 2018-24, against 13.215 for the full head: +0.013 [-0.016, +0.045].
