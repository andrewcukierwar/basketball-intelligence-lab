# Last season’s secondary assists did not improve the passing model

**Stop · [#738](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/738) · December 19, 2026 · Historical development data**

Adding secondary assists to the pass-volume control changed margin RMSE by **+0.0010** (paired weekly 95% interval **−0.0053 to +0.0075**). The direction reversed between seasons. Relative to the original Rotation model, the full adjustment improved RMSE by 0.0098, short of the required 0.05. Last season's ordinary assists alone gave a slightly lower point estimate than either tracking variant. All six pooled intervals include zero.

Keep the incumbent. Only Secondary could qualify under the [prespecified rules](sub13-passing-protocol.md). The experiment did not test within-season changes, revisit the stress seasons or use closing prices. The [aggregate decision](sub13-passing-decision.json) preserves the input hashes, coverage, forecasts digest, all scores and all 12 checks.

## Fixed-minute comparison

Both seasons contain 1,230 regular games, including overtime, in 25 Monday weeks each. Every arm uses the same T−30 Return minutes and fallbacks. The original workload summaries and Rotation scores matched the amended development record exactly. Box adds prior ordinary assists per 36 minutes to Rotation. Volume adds prior passes per 36 tracked minutes. Secondary adds prior secondary assists per 100 passes. Each regression uses strictly matured Rotation errors, refits weekly and calibrates probabilities on earlier seasons only.

| Season | Model | RMSE | Margin bias | Win bias | Log loss | Brier | Slope | MSE − 169 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2021–22 | Rotation | 13.7732 | 0.6816 | 0.0223 | 0.60931 | 0.21002 | 1.025 | 20.700 |
| 2021–22 | Box | 13.7616 | 0.6866 | 0.0224 | 0.60865 | 0.20969 | 1.022 | 20.382 |
| 2021–22 | Volume | 13.7594 | 0.6873 | 0.0224 | 0.60875 | 0.20972 | 1.021 | 20.320 |
| 2021–22 | Secondary | 13.7581 | 0.6852 | 0.0225 | 0.60892 | 0.20982 | 1.027 | 20.285 |
| 2022–23 | Rotation | 12.5592 | −0.2365 | −0.0189 | 0.63021 | 0.21978 | 0.855 | −11.267 |
| 2022–23 | Box | 12.5485 | −0.2240 | −0.0185 | 0.62972 | 0.21952 | 0.851 | −11.536 |
| 2022–23 | Volume | 12.5516 | −0.2269 | −0.0184 | 0.62991 | 0.21960 | 0.856 | −11.458 |
| 2022–23 | Secondary | 12.5550 | −0.2268 | −0.0184 | 0.63005 | 0.21965 | 0.858 | −11.372 |
| Pooled | Rotation | 13.1802 | 0.2225 | 0.0017 | 0.61976 | 0.21490 | 0.940 | 4.716 |
| Pooled | Box | 13.1690 | 0.2313 | 0.0020 | 0.61919 | 0.21460 | 0.937 | 4.423 |
| Pooled | Volume | 13.1693 | 0.2302 | 0.0020 | 0.61933 | 0.21466 | 0.939 | 4.431 |
| Pooled | Secondary | 13.1703 | 0.2292 | 0.0021 | 0.61948 | 0.21473 | 0.944 | 4.457 |

Bias is forecast minus actual. Slope is a calibration diagnostic on the scored sample. Secondary met both pooled bias limits and the log-loss safeguards. Its first-season win bias exceeded 0.02 locally. The single season below 13 already passed that mark with Rotation.

## Paired differences

Values are first model minus second in RMSE points with 95% intervals. Each of 10,000 draws samples whole weeks with replacement, then recomputes RMSE over the selected games. The seed was 535.

| Comparison | 2021–22 | 2022–23 | Pooled |
| --- | ---: | ---: | ---: |
| Secondary − Rotation | −0.0151 (−0.0354, 0.0049) | −0.0042 (−0.0278, 0.0215) | −0.0098 (−0.0251, 0.0062) |
| Secondary − Box | −0.0035 (−0.0124, 0.0057) | 0.0065 (−0.0133, 0.0256) | 0.0013 (−0.0092, 0.0119) |
| Secondary − Volume | −0.0013 (−0.0099, 0.0077) | 0.0034 (−0.0063, 0.0128) | 0.0010 (−0.0053, 0.0075) |
| Volume − Box | −0.0022 (−0.0114, 0.0068) | 0.0031 (−0.0128, 0.0180) | 0.0003 (−0.0087, 0.0091) |
| Volume − Rotation | −0.0138 (−0.0339, 0.0060) | −0.0076 (−0.0283, 0.0143) | −0.0108 (−0.0253, 0.0038) |
| Box − Rotation | −0.0116 (−0.0271, 0.0031) | −0.0107 (−0.0291, 0.0090) | −0.0111 (−0.0233, 0.0009) |

Secondary improved on Rotation in both years. It missed the pooled point and uncertainty requirements against both Rotation and Volume, lost to Volume in 2022–23 and lost to Box pooled. No alternate model was selected.

## How much of the rotation had prior data?

The player ID must have positive minutes in the previous regular season. Tracking also requires at least 100 passes. Unknown contributions remain at the league mean after centering. No minutes or games are dropped. The minutes below sum across both teams' projections, 480 per game.

| Season | Box coverage | Tracking coverage | Eligible minutes | No prior box | Under 100 passes |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2021–22 | 88.25% | 86.84% | 512693.6 | 69375.6 | 8330.8 |
| 2022–23 | 89.62% | 88.20% | 520751.7 | 61294.6 | 8353.7 |
| Pooled | 88.93% | 87.52% | 1033445.3 | 130670.2 | 16684.6 |

Each year passed the 80% minimum. All 4,680 prior player-seasons across the nine files matched by NBA ID, with zero missing tracking rows among box players. The 2021 and 2022 files supplied 474 of 540 and 497 of 605 eligible players respectively.

**A matching ID does not guarantee matching exposure.** For 608 player-seasons, tracked minutes differed from box minutes by more than five. A separate count on the pinned sources found fewer tracked games and lower tracked minutes in all 608. Of these, 605 met the 100-pass requirement. For the two development inputs the counts over five minutes were 0 and 98 respectively. An aggregate cannot identify which games were missing. We retained each source's own denominator and every locked fallback. Neither the cause of missing exposure nor the effect of a complete per-game feed can be inferred here.

## Reproduce

Use the [locked setup](sub13-review.md#reproduce-725) and private development inputs, plus the #487 LeagueDash manifest and nine `player_tracking_passing_Y.parquet` files for years **ending** 2014 through 2022 under `data/raw/m12-sdv`. Each file is used only in the season **starting** in Y. The loader checks the source end year and the preceding season’s NBA game ID. The retrospective snapshots can contain later revisions. Keep all game and player rows private.

```sh
python -m bil.evaluation.sub13_passing_screen --data "$ROOT/data" \
  --ratings "$V2/684/final-r1/ratings.csv" --output "$OUT/passing"
```

The single run used clean commit `8293ae9530feff39211950b913bf9d985cccb5b1` and a new output directory. Decision SHA-256 `4d977178cea691f98d7c2c2bea15ddea8562d3d56aa4f5cbf4b9acc9c616b1de`. Separate arithmetic on the saved private predictions checked all 12 score blocks, including calibration fits, all 18 intervals grouped by ISO week, minute accounting and all 12 decision flags. This check did not refit the forecasts. To audit exposure, join regular-season tracking totals to the prior #686 player logs by player ID. Compare `gp` to the count of regular-season logs and tracked minutes to the sum of the logged milliseconds divided by 60,000.
