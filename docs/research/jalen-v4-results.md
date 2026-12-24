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

## The ledger: four pieces that add up exactly

1. Each piece (turnovers, rebounds, shot quality, shot making) gets a prior from its own box prior, the player signals, the per-stat skills and the shot-value prior, learned walk-forward on that piece's outcomes. This cut the plain sum's gap to v2 from +0.050 to +0.030 at T-30, and from +0.049 to +0.013 on actual minutes.
2. Each piece is sized, and v2's leftover is shared out, with weights from earlier seasons.

| | Turnovers | Rebounds | Shot quality | Shot making |
| --- | ---: | ---: | ---: | ---: |
| Size, offense / defense | 0.93 / 0.88 | 0.97 / 0.88 | 1.06 / 0.92 | 0.98 / 0.87 |
| Share of leftover, offense / defense | 0.05 / 0.06 | 0.27 / 0.11 | 0.47 / 0.50 | 0.22 / 0.33 |
| Gain on its own outcome, raw to finished | 1628 to 1643 | 1218 to 1225 | 1527 to 1518 | 660 to 670 |

Before sharing, the pieces match v2 at 0.986 on both ends, and the leftover's standard deviation is 0.49 on offense and 0.26 on defense. The finished rating **is** v2's rating, so it is exactly as accurate as v2.

The game formula can be readable too. Rating gap, home court, back-to-backs and a no-fans term score 13.228, against 13.215 for the full head. The difference is +0.013 [-0.016, +0.045]. Without back-to-backs or the no-fans term it is 13.274.

The terms and settings were chosen on these same seasons, so these numbers are optimistic.
