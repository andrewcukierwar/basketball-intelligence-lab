# PULSE validation on the M11 harness (#361)

**Evidence class: Experimental.** This scores BIL's replication of PULSE, not published PULSE values. The spec is [pulse-methodology.md](pulse-methodology.md) §7, as amended at #475 and by ADR-0066 and ADR-0067. The frozen record is [pulse-freeze-v1.json](pulse-freeze-v1.json) and the machine-readable results are in [pulse-validation-v1.json](pulse-validation-v1.json).

**Gold 2023–25 decides**: 418,479 possessions in 2,423 games, and 2,455 games in the game views. It was previously inspected. **Silver 2025–26 is development-exposed** and reported alongside: 210,318 possessions in 1,221 games, and 1,225 games in the game views.

Every decision interval is a game-clustered 95% bootstrap of the paired MSE difference (2,000 resamples, seed 2023), as §7 specifies. That applies to possession MSE in the native view and projected-minutes margin MSE in the shared view. An arm counts as **better** only if the whole interval is below 0. A mechanism counts as a gain only if its ablation is **worse** in Gold, meaning the whole interval is above 0.

The game-view MSE pairs are computed from the M11 shared scorer's own per-game predictions. They are captured by wrapping `m11_run.game_scores` and checked against its margin RMSE to 1e-9. M11's own margin-RMSE and log-loss pairs use `team_outcomes.paired` (seed 39). Those are reported as secondary.

## Headline

- **The Kalman filter is a large, reproducible gain.** Removing it (`kalman-off`) costs +11.3 possession MSE and +14.7 projected margin MSE (+0.52 margin RMSE) in Gold, and is worse in Silver too.
- **The Season PULSE prior is a gain over a zero prior.** `prior-zero` is worse in both views and both cohorts.
- **The four-model stack is not a demonstrated gain for either estimand.** The ridge-only and ridge+LightGBM ablations are not worse. In Gold, ridge+LightGBM is actually *better* than the stack for Current PULSE. Only the LightGBM-only ablation is worse.
- **C1's DARKO claim does not reproduce.** On projected-minutes margin MSE, `current_pulse` minus `darko_dpm` is −0.15 [−1.31, +0.97] in Gold: inconclusive. This is a statement about BIL's replication, not about PULSE itself.
- `current_pulse` beats `hca` and `season_pulse_ahead` everywhere. It is not better than `team_daily` in either cohort (inconclusive), and it is worse than `xpm` on Silver games.
- **Season PULSE in season-ahead use is worse than `bpm_bpm2` and `pipm_classic` on Gold games.** On possessions the difference is inconclusive.
- **The runtime guard did not fire.** Every Kalman arm uses the exact block filter, with a measured cohort maximum of 696.

## Decision summary (Gold decides; Silver alongside)

Ablations are decided on native-view possession MSE (arm minus primary). The game column is secondary for ablations: projected-minutes margin MSE, arm minus primary.

| Mechanism (ablation vs primary) | Gold possession Δ [95% CI] | Gold verdict | Gold game ΔMSE [95% CI] | Silver possession verdict | Reading |
|---|---|---|---|---|---|
| `kalman-off` vs `current_pulse` | +11.33 [+8.87, +13.86] | worse | +14.75 [+11.61, +17.94] worse | worse | Filter is a gain |
| `kalman-diag` vs `current_pulse` | −0.14 [−0.69, +0.38] | inconclusive | −0.52 [−1.30, +0.24] | inconclusive | Full block covariance is not a demonstrated gain |
| `drift-season` vs `current_pulse` | −0.03 [−0.09, +0.03] | inconclusive | −0.00 [−0.06, +0.06] | worse (+0.10) | Within-season drift is not a demonstrated gain in Gold |
| `current-ridge` vs `current_pulse` | −0.22 [−0.64, +0.17] | inconclusive | −0.36 [−0.83, +0.15] | inconclusive | Stack is not a demonstrated gain |
| `current-lgbm` vs `current_pulse` | +0.53 [+0.17, +0.91] | worse | +0.55 [+0.05, +1.03] worse | inconclusive | Stack beats LightGBM alone |
| `current-ridge-lgbm` vs `current_pulse` | −0.21 [−0.39, −0.04] | **better** | −0.29 [−0.50, −0.07] better | inconclusive | The leaner stack beats the four-model stack |
| `prior-zero` vs `season_pulse_ahead` | +6.56 [+5.42, +7.63] | worse | +5.31 [+3.70, +6.93] worse | worse | Prior is a gain |
| `prior-ridge` vs `season_pulse_ahead` | −0.26 [−0.67, +0.13] | inconclusive | −0.19 [−0.88, +0.47] | inconclusive | Stack is not a demonstrated gain |
| `prior-lgbm` vs `season_pulse_ahead` | +0.68 [+0.34, +1.02] | worse | +0.80 [+0.26, +1.33] worse | inconclusive | Stack beats LightGBM alone |
| `prior-ridge-lgbm` vs `season_pulse_ahead` | −0.14 [−0.31, +0.04] | inconclusive | −0.14 [−0.44, +0.14] | inconclusive | Stack is not a demonstrated gain |
| `prior-nocf` vs `season_pulse_ahead` | −0.33 [−0.57, −0.09] | **better** | +0.23 [−0.18, +0.63] | inconclusive | Cross-fitting is not a gain on possessions |

Structural head-to-heads are decided on both views (PULSE minus comparator). The game column is projected-minutes margin MSE.

| Pair | Gold possession Δ | Gold game ΔMSE [95% CI] | Gold game verdict | Silver game ΔMSE, verdict |
|---|---|---|---|---|
| `current_pulse` vs `darko_dpm` (external claim) | +32.6, no verdict (context head) | −0.15 [−1.31, +0.97] | inconclusive | −0.90, inconclusive |
| `current_pulse` vs `ei_daily` | +31.1, no verdict (context head) | −0.86 [−2.32, +0.57] | inconclusive | −1.61, inconclusive |
| `current_pulse` vs `lebron` | −3.98 [−6.57, −1.29] better | +0.01 [−3.41, +3.50] | inconclusive | +0.71, inconclusive |
| `current_pulse` vs `xpm` | +0.86 [−0.86, +2.55] inconclusive | +1.85 [−0.81, +4.60] | inconclusive | +5.47 [+1.31, +9.53], **worse** |
| `current_pulse` vs `season_pulse_ahead` | −10.56 [−12.87, −8.22] better | −14.66 [−17.97, −11.37] | better | −21.37, better |
| `current_pulse` vs `hca` | −32.80 [−36.71, −28.89] better | −50.02 [−57.28, −43.22] | better | −53.91, better |
| `current_pulse` vs `team_daily` | (no possession view) | −1.00 [−3.94, +2.01] | inconclusive | +4.51 [−0.12, +9.24], inconclusive |
| `season_pulse_ahead` vs `bpm_bpm2` | +2.77 [−1.13, +6.73] inconclusive | +16.78 [+12.04, +21.31] | **worse** | +27.18, worse |
| `season_pulse_ahead` vs `pipm_classic` | +0.51 [−3.97, +4.98] inconclusive | +6.02 [+1.29, +10.74] | **worse** | +12.70, worse |

The DARKO and EI native possession heads include a fitted context term, while the PULSE predictor has none. Their native-view gaps (about +31 to +33) therefore measure context, not ratings, and get no verdict. This follows the #355 precedent. The external claim is decided on the shared game view, as §7 specifies.

### Falsification statements (§7, as preregistered)

- **Four-model stack.** In Gold, `prior-ridge` and `prior-ridge-lgbm` are not worse than `season_pulse_ahead`, and `current-ridge` and `current-ridge-lgbm` are not worse than `current_pulse`. **The four-model stack is not a demonstrated gain for either estimand.** For Current PULSE the leaner ridge+LightGBM stack is better in Gold on both views. That repeats the #359 pre-freeze finding, where the leaner stack had the lower prior RMSE. No arm is reselected here; any change needs a new issue and a new freeze.
- **Stint-level Kalman.** `kalman-off` is worse than `current_pulse` in Gold, so the filter adds to the rolling prior.
- **C1's DARKO claim.** `current_pulse` does not beat `darko_dpm` on projected-minutes margin MSE in Gold, so **BIL's replication does not reproduce C1's claim.** This is not evidence about PULSE itself (§5 lists the unknowns).
- **Baselines.** `current_pulse` beats `hca` on possession MSE and on projected-minutes margin. It does **not** beat `team_daily` on projected-minutes margin MSE in Gold or Silver; both are inconclusive.
- **Runtime guard.** It did not fire. All Kalman results come from the exact block filter.

**Seed-39 RMSE verdicts (secondary).** M11's margin-RMSE intervals (`team_outcomes.paired`, seed 39) give the same verdict as the decision metric on every registered pair in Gold. In Silver they differ on one pair: `current_pulse` vs `team_daily` is +0.154 RMSE [+0.010, +0.313], which is "worse", while the decision metric is inconclusive. The first version of this report decided game pairs on those RMSE intervals. Independent review flagged that this contradicts §7, and the freeze record's second amendment states the correction.

## Native possession view

The predictor is level + Σ offense o − Σ defense d per 100. The level is the M11 cache's LEBRON `recent:30` head, reused as in #332, #338 and #355. There is no context term, and unrated players get 0.

| Model | Gold MSE | Silver MSE |
|---|---|---|
| `darko_dpm` (context head) | 14256.19 | 14283.76 |
| `ei_daily` (context head) | 14257.77 | 14285.90 |
| `xpm` | 14287.96 | 14319.85 |
| `current_pulse_current_ridge` | 14288.60 | 14318.63 |
| `current_pulse_current_ridge_lgbm` | 14288.61 | 14318.50 |
| `current_pulse_kalman_diag` | 14288.68 | 14318.51 |
| `current_pulse_drift_season` | 14288.79 | 14318.68 |
| **`current_pulse`** | 14288.82 | 14318.58 |
| `current_pulse_current_lgbm` | 14289.36 | 14319.00 |
| `openrapm` | 14291.99 | 14318.92 |
| `lebron` | 14292.81 | 14320.34 |
| `bpm_bpm2` | 14296.62 | 14328.77 |
| `pipm_classic` | 14298.88 | 14329.08 |
| `season_pulse_ahead_prior_nocf` | 14299.06 | 14331.39 |
| `season_pulse_ahead_prior_ridge` | 14299.13 | 14331.83 |
| `season_pulse_ahead_prior_ridge_lgbm` | 14299.25 | 14331.54 |
| **`season_pulse_ahead`** | 14299.39 | 14331.46 |
| `season_pulse_ahead_prior_lgbm` | 14300.07 | 14331.52 |
| `current_pulse_kalman_off` | 14300.15 | 14332.57 |
| `season_pulse_ahead_prior_zero` | 14305.95 | 14336.13 |
| `hca` (level only) | 14321.62 | 14352.46 |

`openrapm` is shown for reference; §7 registers no pair for it.

### By season and slice (Gold, native view)

| Block | Possessions | `kalman-off` | `prior-zero` | `current-ridge-lgbm` | `prior-nocf` | `drift-season` | vs `lebron` | vs `xpm` |
|---|---|---|---|---|---|---|---|---|
| 2023-24 | 210,324 | +9.85 worse | +6.12 worse | −0.13 inc. | −0.40 better | +0.02 inc. | −4.15 better | +0.87 inc. |
| 2024-25 | 208,155 | +12.83 worse | +7.01 worse | −0.29 better | −0.25 inc. | −0.08 better | −3.81 better | +0.85 inc. |
| rookie | 234,037 | +15.46 worse | +5.65 worse | −0.23 inc. | −0.07 inc. | −0.02 inc. | −3.83 better | +0.02 inc. |
| established | 184,442 | +6.09 worse | +7.72 worse | −0.19 inc. | −0.65 better | −0.05 inc. | −4.18 inc. | +1.93 inc. |
| low-minute | 256,961 | +11.60 worse | +6.36 worse | −0.23 better | −0.37 better | −0.02 inc. | −1.63 inc. | +0.89 inc. |
| traded | 130,703 | +12.72 worse | +5.38 worse | −0.03 inc. | −0.13 inc. | −0.03 inc. | −1.53 inc. | +1.93 inc. |

Slices overlap: a possession is in a slice if any player on the floor is. The filter's gain is largest for rookies (+15.5), which is consistent with the filter learning players the rolling prior knows least.

## Shared M11 game views (projected minutes)

| Model | Gold margin MSE | RMSE | Log loss | Brier | Calib. slope | Silver margin MSE | RMSE | Log loss | Brier |
|---|---|---|---|---|---|---|---|---|---|
| `bpm_bpm2` | 195.45 | 13.980 | 0.6045 | 0.2087 | 1.19 | 210.23 | 14.499 | 0.5936 | 0.2034 |
| `xpm` | 195.72 | 13.990 | 0.6036 | 0.2085 | 1.17 | 210.56 | 14.511 | 0.5981 | 0.2055 |
| `openrapm` | 196.27 | 14.010 | 0.6065 | 0.2096 | 1.15 | 208.32 | 14.433 | 0.5870 | 0.2010 |
| `current_pulse_kalman_diag` | 197.04 | 14.037 | 0.6063 | 0.2095 | 1.28 | 214.74 | 14.654 | 0.6045 | 0.2082 |
| `current_pulse_current_ridge` | 197.20 | 14.043 | 0.6055 | 0.2093 | 1.27 | 217.00 | 14.731 | 0.6072 | 0.2094 |
| `current_pulse_current_ridge_lgbm` | 197.27 | 14.045 | 0.6061 | 0.2095 | 1.29 | 216.37 | 14.709 | 0.6064 | 0.2091 |
| `lebron` | 197.55 | 14.055 | 0.6086 | 0.2106 | 1.13 | 215.32 | 14.674 | 0.6032 | 0.2076 |
| `current_pulse_drift_season` | 197.56 | 14.056 | 0.6068 | 0.2098 | 1.29 | 215.98 | 14.696 | 0.6057 | 0.2088 |
| **`current_pulse`** | 197.56 | 14.056 | 0.6067 | 0.2097 | 1.29 | 216.03 | 14.698 | 0.6059 | 0.2088 |
| `darko_dpm` | 197.71 | 14.061 | 0.6075 | 0.2102 | 1.28 | 216.93 | 14.729 | 0.6073 | 0.2095 |
| `current_pulse_current_lgbm` | 198.11 | 14.075 | 0.6085 | 0.2104 | 1.32 | 215.83 | 14.691 | 0.6060 | 0.2089 |
| `ei_daily` | 198.42 | 14.086 | 0.6078 | 0.2104 | 1.23 | 217.65 | 14.753 | 0.6111 | 0.2111 |
| `team_daily` | 198.57 | 14.091 | 0.6097 | 0.2113 | 1.16 | 211.53 | 14.544 | 0.5948 | 0.2036 |
| `pipm_classic` | 206.20 | 14.360 | 0.6244 | 0.2170 | 1.38 | 224.71 | 14.990 | 0.6160 | 0.2130 |
| `season_pulse_ahead_prior_ridge` | 212.04 | 14.561 | 0.6287 | 0.2194 | 1.37 | 238.71 | 15.450 | 0.6431 | 0.2258 |
| `season_pulse_ahead_prior_ridge_lgbm` | 212.08 | 14.563 | 0.6284 | 0.2193 | 1.36 | 237.68 | 15.417 | 0.6412 | 0.2249 |
| **`season_pulse_ahead`** | 212.22 | 14.568 | 0.6285 | 0.2193 | 1.37 | 237.41 | 15.408 | 0.6407 | 0.2246 |
| `current_pulse_kalman_off` | 212.31 | 14.571 | 0.6321 | 0.2209 | 1.32 | 229.85 | 15.161 | 0.6255 | 0.2176 |
| `season_pulse_ahead_prior_nocf` | 212.45 | 14.576 | 0.6292 | 0.2196 | 1.38 | 237.99 | 15.427 | 0.6415 | 0.2250 |
| `season_pulse_ahead_prior_lgbm` | 213.02 | 14.595 | 0.6293 | 0.2197 | 1.35 | 236.78 | 15.388 | 0.6392 | 0.2239 |
| `season_pulse_ahead_prior_zero` | 217.53 | 14.749 | 0.6368 | 0.2232 | 1.36 | 244.96 | 15.651 | 0.6531 | 0.2306 |
| `hca` | 247.58 | 15.735 | 0.6897 | 0.2483 | 0.04 | 269.95 | 16.430 | 0.6873 | 0.2471 |

The calibration slope is the logistic slope of outcome on the predicted logit; 1 is perfect. Ten-bin calibration tables are in the JSON (`shared.*.games`).

Week-clustered MSE intervals agree with the game-clustered verdicts on every registered pair in Gold, except `season_pulse_ahead` vs `pipm_classic`, which is inconclusive by week. In Silver, the week verdicts differ on `current_pulse` vs `team_daily` (worse by week) and `prior-nocf` (inconclusive by week).

Values for unrated players:
- PULSE arms get 0 (spec §3.8).
- `xpm` keeps its −2 wrapper value (#355).
- `bpm_bpm2` and `pipm_classic` take the −1.7/−0.3 split from M11 v1 (#348), which gives a game value of −2. Their own validations' shared game views used 0.

**Secondary game views.** In the actual-minutes view, `current_pulse` minus `darko_dpm` is +0.059 [+0.006, +0.113] in Gold (DARKO better) and +0.009 [−0.058, +0.075] in Silver. In the playoff view (held at the regular-season checkpoint; 166 Gold games and 85 Silver games), `current_pulse` minus `darko_dpm` is −0.19 [−0.32, −0.06] in Gold and −0.22 [−0.37, −0.05] in Silver. Neither view decides anything.

## Other shared views (secondary)

**Context-matched and context-free possession views.** In these views, every model gets the same frozen M11 context head (or none). This removes the context advantage of DARKO's and EI's native heads.

| Gold possession MSE | `current_pulse` | `kalman-off` | `season_pulse_ahead` | `darko_dpm` | `ei_daily` | `lebron` | `xpm` | `team_daily` | `hca` |
|---|---|---|---|---|---|---|---|---|---|
| context-matched | 14257.85 | 14268.69 | 14267.26 | 14267.50 | 14259.29 | 14263.13 | 14255.78 | 14277.64 | 14293.65 |
| context-free | 14295.92 | 14302.74 | 14302.17 | 14309.92 | 14296.38 | 14303.28 | 14292.07 | 14309.74 | 14322.41 |

In the context-matched view, `current_pulse` minus `darko_dpm` is −9.65 [−11.59, −7.75] in Gold and −8.66 [−11.58, −5.87] in Silver. This pair is unregistered and decides nothing. On equal context, it suggests PULSE's ratings predict possessions better than DARKO's. In the native view, DARKO's advantage was its context term. Other Gold context-matched pairs:
- `current_pulse` minus `xpm`: +2.07 [+0.24, +3.86].
- `current_pulse` minus `lebron`: −5.28 [−8.08, −2.48].
- `kalman-off` minus `current_pulse`: +10.85 [+8.10, +13.57].

**Role and home/away slices.** All are context-matched, `current_pulse` minus `darko_dpm`, Gold:

| Slice | Δ [95% CI] |
|---|---|
| offense-only | −16.19 [−18.21, −14.27] |
| defense-only | −5.14 [−6.16, −4.13] |
| offense at home | −10.08 [−12.68, −7.56] |
| offense away | −9.22 [−11.80, −6.44] |

The actual-minutes established-only game view gives margin RMSE of 14.005 for `current_pulse`, 14.022 for `darko_dpm`, 13.940 for `xpm` and 14.091 for `team_daily` in Gold. Every view, slice and registered pair is in `shared` in the JSON. None of these views decides anything.

## Year-to-year stability and next-season RAPM (secondary)

Pearson r of total impact. Stability compares the last regular-season snapshot with the previous season's. Next-season RAPM uses independent #28 labels (≥ 250 possessions per role; 351 players for 2023 and 345 for 2024).

| Model | Stability 2024 (players) | Stability 2025 (players) | Next RAPM 2023 | Next RAPM 2024 |
|---|---|---|---|---|
| `current_pulse` | 0.925 (664) | 0.932 (695) | 0.404 | 0.444 |
| `current_pulse_kalman_off` | 0.913 | 0.910 | 0.294 | 0.390 |
| `current_pulse_current_ridge` | 0.924 | 0.928 | 0.415 | 0.450 |
| `season_pulse_ahead` | 0.657 (450) | 0.677 (447) | 0.288 | 0.391 |
| `season_pulse_ahead_prior_zero` | 0.320 | 0.389 | 0.241 | 0.307 |
| `darko_dpm` | 0.927 (1071) | 0.911 (1174) | 0.404 | 0.431 |
| `lebron` | 0.889 (2051) | 0.881 (2154) | 0.367 | 0.459 |
| `xpm` | 0.845 (926) | 0.857 (971) | 0.417 | 0.476 |
| `pipm_classic` | 0.835 (583) | 0.816 (577) | 0.425 | 0.472 |
| `bpm_bpm2` | 0.820 (583) | 0.811 (577) | 0.360 | 0.374 |

Player counts differ by model, so stability is not like-for-like. The full table, including O/D splits and cross-model agreement, is in the JSON.

## Current PULSE posterior uncertainty (secondary diagnostic)

`uncertainty_std` is sqrt(var_o + var_d) from the marginal posterior variances. It omits each player's 2 Cov(o, d), which the block filter carries but does not export (ADR-0066). Unseen players get sqrt(s0_O + s0_D) = 1.63.

- **Movement.** Spearman correlation between `uncertainty_std` and |change in total impact over the next 30 days| is **−0.47** in Gold (203,565 player-dates) and −0.42 in Silver. By decile, mean movement falls from 0.28 at u ≈ 1.58 to 0.04 at u ≈ 2.24. High uncertainty marks players who are *not playing*. Drift inflates their variance, but without observations their rating cannot move. Uncertainty therefore does not measure expected rating movement. **Inferred:** it measures what we don't know about a player, not how volatile the player is.
- **Possession residuals.** By quintile of the mean on-court `uncertainty_std` (1.61 to 1.74), possession squared error ranges from 14,235 to 14,334 in Gold with no monotone trend. Possession outcome noise (MSE about 14,300, per-100 scale) swamps any rating-uncertainty signal.
- A run-to-run difference of up to 6×10⁻⁹ in these Spearman values comes from tie ordering in an unordered SQL join, together with ordinal (not average) tie ranks (see Errata). No other result differs between scoring runs.

## Gaps report (deviations from C1 and C2)

Every deviation in [pulse-methodology.md §5](pulse-methodology.md) applies. In brief:

| # | Gap | Label |
|---|---|---|
| 1 | Feature list: §3.3 list; fouls drawn unavailable; lineup-regression inputs omitted | Original |
| 2 | Four-model hyperparameters and training weights | Original |
| 3 | Long-run target: each player-season mapped to one long-run R⁽ᵗ⁾ | Inferred |
| 4 | Cross-fit grouping: sha256(player id) mod 5 | Original |
| 5 | REML window: three earlier seasons with μ and h fixed effects | Original |
| 6 | Kalman state: deviation from moving prior, per-stint observation, no mean reversion, regular season only | Inferred/Original |
| 7 | Active-cohort block covariance | Original |
| 8 | Rolling prior: 365-day half-life, single-season models applied to weighted multi-season inputs (train/apply mismatch) | Original |
| 9 | Cold start in 2004-05; no draft model | Original |
| 10 | C1's "interim" filter settings: which is live is unknown; BIL uses its own MLE θ | Unknown |
| 11 | Historical restatement unknown | Unknown |
| 12 | Prior/δ double counting not corrected | Original |
| 13 | Uncapped drift and re-entry variance | Original |
| 14 | Shot-zone source mismatch (Season pools playoffs; rolling prior does not) | Original |
| 15 | Recency budget and E_i ≥ 1,000 | Original |

**Validation-specific choices** (recorded in the freeze):
- The native possession predictor uses the LEBRON level and no context term.
- `hca`'s possession predictor is the level alone.
- DARKO and EI native pairs get no verdict.
- Game verdicts come from margin MSE computed on M11's captured per-game predictions.
- Comparators keep their own frozen unrated values.

**Estimation choices fixed before this freeze:**
- **Synthetic gate (ADR-0067).** Criterion 3 was judged on preregistered seeds 2025–27 after seed 2023 failed.
- **Current PULSE θ.** `q_D`, `Q_off,O` sit at their lower bounds (ADR-0066).

**Not run:**
- C1's Season PULSE split-half and absence checks (M11 has no split-half view).
- 2026-27 (no cohort pin).
- The optional agreement diagnostic against published PULSE (§6).

## Errata and freeze amendments

1. **Comparator config hash.** The first shared run failed before producing any result. `comparator_paths` passed each canonical comparator's freeze digest as its `config_hash`. For `bpm_bpm2` and `pipm_classic` the parquets' `config_hash` equals their freeze digest; for `xpm` it does not (`a0b5c239…` vs `74b44dbe…`), so M11's loader rejected it. The fix (9761203) passes the parquet's own config hash. It changes no arm, comparator, rule, metric or cohort. The freeze was re-recorded with an `amendments` entry (637df8b), and the native scoring was rerun with identical results and exports.
2. **Game decision metric (after the shared results, on independent review of PR #504).** The first report decided game pairs on M11's margin-RMSE intervals, which use `team_outcomes.paired`'s seed 39. §7 specifies margin MSE with seed 2023. The fix captures M11's unchanged per-game predictions and computes the §7 metric. The committed JSON also gains the secondary shared views, restricted to the registered pairs. The freeze's second `amendments` entry records this. An intermediate record (ae8ec1c) carried the metric change before the amendment text and report filter were added (98cf4dc, a29d7fb). Runs under it (`native-r3`, `shared-r2`) are kept for audit. Score and shared were rerun under the final record, with identical possession results, exports and M11 cohort outputs. The only verdict that changes is Silver `current_pulse` vs `team_daily`, from worse to inconclusive. No Gold verdict changes.
3. **Mechanical rebind on merging main.** Main's #491 added 1996–2000 pins and a `has_pbpstats` gate to `bil/data/pilot_sources.py`, a hashed module. This matches the EPM rebind (ADR-0070). The re-recorded freeze differs only in that hash and a third `amendments` entry (2d0e04f, sha256 9498f663…). Score and shared were rerun under it (`native-rebind`, `shared-rebind`), with identical results, exports, M11 cohorts and game MSE.
4. **Uncertainty diagnostic.** The movement SQL has no ORDER BY and `spearman` uses ordinal ranks, so tied values make ρ nondeterministic at about 1e-8. This is left for a later freeze.

## Reproduction

```sh
D=/path/to/data C=$D/processed/m11/issue-347-four-model-v1/rating-cache
python -m bil.models.pulse.validation freeze $D $C           # writes docs/research/pulse-freeze-v1.json; commit it
python -m bil.models.pulse.validation score  $D $C $D/processed/pulse-validation-v1/native-rebind
python -m bil.models.pulse.validation shared $D $C $D/processed/openrapm/v3-run/baseline.npz \
    $D/processed/pulse-validation-v1/shared-rebind --exports $D/processed/pulse-validation-v1/native-rebind
python -m bil.models.pulse.validation report $D/processed/pulse-validation-v1/native-rebind/native.json \
    $D/processed/pulse-validation-v1/shared-rebind/benchmark.json docs/research/pulse-validation-v1.json
```

Native scoring took 32 s (peak 2.1 GB) and the shared run about 245 s (manifest `runtime_seconds`), on the 16-GB host. Inputs: `pulse-season-v4` (be8280d) and `pulse-current-v1` (bae3663, block filter), with θ from `pulse-current-v1-fit`.
