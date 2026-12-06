# LEBRON ridge penalty and possession level (#381)

#381 questions two choices in the #317 RAPM:

1. **The penalty.** α = λ·n/2 with n the window's (weighted) possessions, as in S8. In a growing as-of window, the penalty grows with the data. Early-season fits then barely shrink toward the box prior, and late-season fits shrink harder than the selection supports.
2. **The level.** The possession level is the fit window's mean, so `lebron-2026` uses a 10-year decayed mean that lags rising scoring.

This note tests a sample-size-independent α, the Bayesian (MAP) form where α is the prior precision relative to the noise, and a level from recent scoring. The code is `bil.models.lebron.penalty`, plus `rapm.fit_window(..., penalty="fixed")`. Results are in [lebron-penalty-v1.json](lebron-penalty-v1.json).

**Evidence class.** **Experimental** throughout. Only development rows (before 2023-07-01) are used. Values are chosen on earlier development seasons and compared on later ones. Nothing here changes the #317 reference or the #318 results (project plan rule 3).

**Code retired in #392.** LEBRON v2 consolidated this study's solver, folds and levels into `bil.models.lebron.rapm`, and removed the study module. The commands below run at commit `c4cdc94`, where the code and pinned builds match these results.

## Design

| Item | Value |
| --- | --- |
| Arms | Variant A ratings (offense from the shooter fit, defense from the team fit), centered on window exposure, with pre-game as-of box priors: #318's primary arms, varying only α and the level. The "box prior only" arm uses the prior uncentered, as #317's `select_half_life` does; #318's box-only arm centers it, so that row differs from #318's by a constant shift |
| Penalty families | `scaled`: α = λ·Σw/2 over #317's λ grid (0.001–0.5). `fixed`: α ∈ {30, 100, …, 100,000}. The frozen #317 λ (classic 0.1, 2026 0.025) is the reference. |
| Levels | `window` (#318's: the window's weighted mean, with a decayed 365-day fallback when empty); `recent:h`, a decayed mean of all earlier rows with half-life h ∈ {30, 90, 365} days across seasons |
| Cutoffs | Days 0, 1, 3, 7 and 14 after each season's first game, then every 14 days. Each cutoff scores the regular-season possessions up to the next one, so every development possession is scored once, including the first two weeks. #317's monthly cutoffs skipped those weeks. |
| Metric | Possession MSE against unadjusted points (×100), with a game-clustered 95% bootstrap interval of the paired difference. "Better" means the interval lies entirely below 0. |
| Selection seasons | `classic`: 2005–06 to 2019–20 (12 seasons, 2.36 M possessions; 2011–12, 2013–14 and 2017–18 have no luck-build rows, as in #317). `2026`: 2014–15 to 2019–20 (5 seasons, 0.99 M), with half-life 365. |
| Test seasons | 2020–21 to 2022–23 (605 k possessions, 55 k of them in the first two weeks). #317 also used these seasons, among others, to select its λ, so the frozen arm is favored there if anything. |

The fits are exact ridge solves: one Cholesky factorization per α of the window's intercept-centered normal equations. The test suite checks them against `rapm.fit_window` to 1e-6.

## Results

**Selection seasons** (possession MSE, `window` level):

| α | `classic` | `2026` |
| --- | --- | --- |
| fixed 300 | 12,818.2 | 13,380.8 |
| fixed 1,000 | 12,802.8 | 13,374.6 |
| **fixed 3,000** | **12,799.4** | **13,373.3** |
| fixed 10,000 | 12,800.9 | 13,375.4 |
| scaled, best λ | 12,801.8 (λ 0.25) | 13,373.3 (λ 0.025) |
| scaled, frozen λ | 12,802.6 (λ 0.1) | 13,373.3 (λ 0.025) |
| box prior only | 12,806.1 | 13,382.9 |

Within the fixed family, both configurations choose α = 3,000, an interior value. For `2026` the frozen scaled λ is level with it on the selection seasons (13,373.287 against 13,373.310). In the first two weeks of the selection seasons, `classic` with the frozen λ scores 12,702.9 against 12,674.9 for the fixed α.

**Test seasons** (paired differences, game-clustered 95% intervals):

| Contrast | `classic` | `2026` |
| --- | --- | --- |
| Fixed α 3,000 − frozen λ | **−2.97 [−4.10, −1.86] better** | **−0.14 [−0.29, −0.002] better** |
| Fixed α − re-selected scaled λ | **−2.27 [−3.19, −1.37] better** | same as the row above (the re-selected λ is the frozen one) |
| Re-selected scaled λ − frozen λ | −0.70 [−1.44, −0.01] better | 0 |
| First two weeks: fixed − frozen | **−21.6 [−31.9, −11.1] better** | +0.02 [−0.28, +0.32] inconclusive |
| Recent level − window level (fixed α) | **−2.71 [−3.34, −2.05] better** (`recent:30`) | **−1.96 [−2.51, −1.39] better** (`recent:90`) |
| Frozen λ − box prior only | −1.84 [−3.44, −0.18] better | −9.64 [−11.14, −8.06] better |

**Movement from the box prior, `classic`, test seasons.** This is the largest and the RMS change in a player's total rating relative to his centered prior, among players with possessions in the window:

| Day of season | Frozen λ: α | max / RMS | Fixed α = 3,000: max / RMS |
| --- | --- | --- | --- |
| 1 | 18 | 17.2–26.6 / 7.1–9.3 | 0.46–0.60 / 0.18–0.25 |
| 3 | 127–144 | 8.4–12.0 / 2.9–3.1 | 0.72–1.00 / 0.23–0.26 |
| 7 | 393–443 | 5.1–6.7 / 1.7–1.9 | 1.10–1.23 / 0.34–0.36 |
| 14 | 864–883 | 3.7–4.4 / 1.2–1.3 | 1.59–1.90 / 0.44–0.48 |
| 60 | 3,699–3,781 | 2.4–2.5 / 0.58–0.65 | 2.79–2.95 / 0.69–0.77 |
| 150 | 8,832–9,307 | 1.5–1.9 / 0.43–0.47 | 3.35–4.18 / 0.91–1.02 |

The frozen penalty lets one day of games move players by up to 27 points per 100 possessions. #381's Day-4 example (2023–24) is outside development data; the day-3 rows reproduce that blow-up on 2020–23. With a fixed α, movement grows steadily with the evidence, and by the end of the season players move further from the prior than under the frozen penalty.

**Half-life (`2026`, selection seasons, fixed α = 3,000).** Best MSE per level:

| Half-life | `window` | `recent:30` | `recent:90` | frozen λ, `window` |
| --- | --- | --- | --- | --- |
| 180 | 13,373.9 | 13,373.7 | 13,373.6 | 13,375.0 |
| 365 | 13,373.3 | 13,372.4 | 13,372.3 | 13,373.3 |
| 730 | 13,373.4 | 13,372.2 | **13,372.1** | 13,373.9 |
| 1,460 | 13,374.2 | 13,372.9 | 13,372.9 | 13,375.2 |

The half-life curve stays flat: every cell is within 3.1 MSE points. Decoupling the level lowers every half-life by 0.4–1.3 points, but does not change the choice materially (365 and 730 are within 0.2). #381's estimate that intercept lag costs long half-lives 3–9 points is not supported here. The largest window-minus-recent gap is 1.3 points (at 730 days); relative to 180 days, lag costs the 1,460-day window about 0.85 points. These grid differences have no intervals.

## Conclusions

- **The penalty.** A sample-size-independent α forecasts development possessions better than α = λ·n/2:
  - **`classic`:** clearly better (−3.0 overall and −21.6 in the first two weeks, both intervals below 0). It also removes the opening-week swings of ±10–27 points.
  - **`2026`:** practically equivalent. The test interval (−0.14 [−0.29, −0.002]) only just excludes 0, there are about 11 contrasts with no multiplicity adjustment, and the frozen λ was level on the selection seasons. In a 10-year decay window, Σw hardly changes during a season, so the two forms nearly coincide.
- **The level.** A recent scoring level, rather than the window mean, improves both configurations by about 2–3 MSE points.
- **The half-life.** Selection is insensitive to these changes, and 365 days stays within 0.2 points of the best (no interval).
- **Status.** These are development results for an Experimental arm. The #317 reference and the #318 results are unchanged. Adopting fixed α (as-of fits only, with S8's α = λ·n/2 kept for descriptive parity) and a recent level would change the reference method. That needs a maintainer decision, a new freeze, and a new validation run; it is proposed as a follow-up.
