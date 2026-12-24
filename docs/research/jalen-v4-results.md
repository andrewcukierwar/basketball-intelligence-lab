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

Channel data are missing for 2011-12, 2013-14 and 2017-18, where the pieces were filled from total points. Fixing that comes before tuning idea 1.
