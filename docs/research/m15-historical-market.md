# APEX and historical market coverage · #1004 and #1008

Retrospective, exposed 2021–22 through 2025–26 seasons. These are archived T−30 forecasts from before the #1000 patch. Closing comparisons are cross-clock. The #671 evaluation-only line of record uses fixed precedence under ADR-0084. ESPN-derived prices fill gaps only. A game's opening and closing sources can differ. There is no same-book T−30 comparison.

## Regular season RMSE in points

| Season | Paired margins | Close | JALEN | H2 | 50/50 | Close total | APEX total |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2021–22 | 1,230 | 13.6371 | 13.4491 | 13.5327 | 13.4675 | 17.9383 | 18.1658 |
| 2022–23 | 1,230 | 12.4900 | 12.4722 | 12.4759 | 12.4504 | 18.2385 | 18.4034 |
| 2023–24 | 1,230 | 13.5720 | 13.5756 | 13.5165 | 13.5245 | 17.6936 | 17.9436 |
| 2024–25 | 1,225 | 13.5089 | 13.5221 | 13.3732 | 13.4193 | 17.6015 | 17.7767 |
| 2025–26 | 1,225 | 13.9218 | 13.8588 | 13.8992 | 13.8507 | 18.3380 | 18.5948 |
| Pooled | 6,140 | 13.4344 | 13.3834 | 13.3675 | 13.3503 | 17.9643 | 18.1793 |

Each totals season covers 1,230 games. Margins exclude ten games missing JALEN. Pooled blend minus close −0.0841 points (95% interval −0.1402 to −0.0284). Totals minus close +0.2150 (+0.1411 to +0.2912). Blend MAE 10.4478 vs 10.4555, home margin bias +0.296 vs +0.107, win log loss 0.5896 vs 0.5922 on 6,123 paired probabilities. Spread decisions by sign of edge produced 3,223 wins, 2,821 losses, 96 pushes and zero passes. No profitability inference. These intervals cover RMSE differences only. Resample Monday weeks together across arms, 2,000 draws, seed 1008. Multiple comparisons are exploratory.

Across 422 playoff games, H2 was 15.3095 vs 15.2457 closing margin. The paired interval for the gap was −0.243 to +0.363 across 75 series. Combined totals 17.4902 vs 17.4388. No playoff JALEN comparison.

## Quote timing

Require both opening and closing spreads and totals to compare phases. On 4,329 paired regular season margin games the blend was 13.4244 vs 13.7916 open and 13.5266 close. On 4,337 totals the model was 18.0665 vs 18.3319 open and 17.8598 close. The missing windows include the entire 2023–24 opening season. No historical open had a quote timestamp. Only 24 of 6,532 raw timed closing snapshots were at least 30 minutes before their source reference time. Do not relabel closing quotes as T−30. Source-specific results are descriptive.

## Reproduction

```sh
.venv/bin/python scripts/m15_market_audit.py \
  artifacts/apex-upstream/2026-12-27/refresh-20261227T160806Z-replay/apex_v3_forecasts_2027.parquet \
  data/processed/market-eval-671/v2-38e2fde
```

The query restricts rows to season ends 2022–26. JSON includes per-market exclusions, selected-source counts, quote clock labels, errors, pushes, passes, and paired intervals. No market data enters training.
