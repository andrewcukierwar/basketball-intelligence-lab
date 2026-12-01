# Next-game age and league-era Skills results

**Retain frozen Skills.** Era normalization improved regular-season negative log likelihood in both outer seasons. Its pooled gain was 0.00001196 nats per exposure unit, below the registered minimum of 0.001. Age, the additive model and the interaction also failed the gate. [Registered design](skill-age-era-protocol.md)

## Common population

The retrospective trial used 2021–22 and 2022–23 for fitting and 2023–24 and 2024–25 for evaluation. The outer forecasts were frozen before each day's box outcomes could enter later Skills history. The scorer validated both seasons' forecast hashes, exact keys and target dates before calculating any loss. The largest absolute baseline parity gap on the six audited dates was 2.67e-14.

| Cohort | Games | Appearance keys | Keys found in panel | Scored statistic-opportunities |
| --- | ---: | ---: | ---: | ---: |
| Regular 2023–24 | 1,230 | 26,401 | 26,300 | 319,195 |
| Regular 2024–25 | 1,230 | 26,306 | 26,199 | 318,641 |
| Regular pooled | 2,460 | 52,707 | 52,499 | 637,836 |
| Playoffs 2023–24 | 82 | 1,685 | 1,685 | 20,224 |
| Playoffs 2024–25 | 84 | 1,804 | 1,804 | 21,675 |
| Playoffs pooled | 166 | 3,489 | 3,489 | 41,899 |

Every supported statistic had an exposure ratio of 1.0 against the baseline. Losses use the same observed-positive-exposure keys for every arm. Absent panel keys keep the exact baseline. Missing age and era terms use the separate registered fallbacks.

## Regular-season comparisons

Entries are changes in negative log likelihood in millionths of a nat per exposure unit, averaged equally across the 13 statistics. Negative values favor the candidate. The practical gain threshold is −1,000 in these units. The intervals use 2,000 paired draws over whole games or Monday-start weeks.

| Comparison | 2023–24 | 2024–25 | Pooled | Game 95% CI | Week 95% CI |
| --- | ---: | ---: | ---: | --- | --- |
| Age vs baseline | -31.405 | +66.333 | +17.394 | [-35.280, +69.719] | [-43.428, +78.837] |
| Era vs baseline | -9.765 | -14.164 | -11.963 | [-14.542, -9.271] | [-14.891, -9.000] |
| Additive vs baseline | -37.982 | +53.030 | +7.456 | [-45.271, +58.873] | [-53.110, +69.153] |
| Interaction vs baseline | -37.939 | +53.032 | +7.479 | [-45.243, +58.862] | [-53.069, +69.147] |
| Interaction vs additive | +0.043 | +0.002 | +0.023 | [-0.041, +0.086] | [-0.044, +0.090] |

Era cleared the seasonal direction and paired interval checks. Age, Additive and Interaction had opposite seasonal signs and intervals that included zero. The direct Interaction-versus-Additive comparison likewise failed. Every arm cleared the registered feature-harm guardrail. Every arm failed the practical improvement threshold.

| Regular statistic | Scored opportunities | Era NLL change, millionths | Frozen Skills rate MSE | Era rate MSE |
| --- | ---: | ---: | ---: | ---: |
| `ast_per_36` | 52,494 | -64.260 | 6.3957232 | 6.3951273 |
| `blk_per_36` | 52,494 | -4.136 | 1.2939920 | 1.2939812 |
| `dreb_per_36` | 52,494 | +2.306 | 8.3306119 | 8.3307205 |
| `fg2_pct` | 45,886 | -0.359 | 0.0437752 | 0.0437750 |
| `fg3_pct` | 41,402 | -0.152 | 0.0511426 | 0.0511425 |
| `fg3_share` | 49,577 | -0.139 | 0.0240299 | 0.0240298 |
| `fga_per_36` | 52,494 | +0.928 | 18.1287371 | 18.1287754 |
| `ft_pct` | 28,525 | +0.000 | 0.0483183 | 0.0483183 |
| `fta_per_36` | 52,494 | -4.117 | 9.6306548 | 9.6306205 |
| `oreb_per_36` | 52,494 | -2.253 | 3.0970918 | 3.0970795 |
| `pf_per_36` | 52,494 | -10.521 | 4.4987705 | 4.4987093 |
| `stl_per_36` | 52,494 | -66.726 | 1.8928294 | 1.8926614 |
| `tov_per_36` | 52,494 | -6.094 | 3.1500241 | 3.1499953 |

Rate MSE uses each statistic's natural units and is weighted by its original exposure. The receipt retains each arm's per-feature scores, season splits and intervals.

## Descriptive slices

| Regular-season slice | Appearance keys | Age NLL change, millionths | Era NLL change, millionths |
| --- | ---: | ---: | ---: |
| `24_to_29` | 24,613 | +6.905 | -14.055 |
| `30_plus` | 11,320 | +115.377 | -9.434 |
| `first_observed_this_season` | 6,041 | +122.062 | -1.420 |
| `missing_age` | 359 | +0.000 | -11.758 |
| `under_20_prior` | 3,381 | +539.556 | -3.546 |
| `under_24` | 16,415 | -42.024 | -10.484 |
| `verified_age` | 52,348 | +17.422 | -11.963 |

Era worsened pooled playoff NLL by +43.678 millionths per exposure, with game interval [+34.248, +52.604] and week interval [+28.042, +56.611]. This playoff split is descriptive.

The age ledger is capture-bound retrospective evidence. The first-observed slice is a history-window proxy. The findings apply to the four tested corrections, periods and tuning rules. Use frozen Skills as the reference for related downstream work.

## Private receipts

| Phase | Exact reviewed execution commit | Receipt SHA-256 |
| --- | --- | --- |
| Inner coefficients | `0431c97961eeb537f5624e1a68ecb4328b96cf41` | `e038556c8dbc68bca7108cbb802d257b91bd589772a7e225aed37c9d09554cea` |
| Outer forecast index | `a0e9bfcbd501d4e774d2b9be1e4f8b0f5cd71a2c` | `1f763888e209575e55f60b0c4aa2705afeda7c8d4203ba5a8d3aeb9dfcb50b1f` |
| Outer scores and decision | `35cf5248742b9d8afbaa0f4e8454520a752006cb` | `5ed7f808627adfa58b42429ce0693d41e3ba57e1b00cd6a848c88f9881172da5` |
