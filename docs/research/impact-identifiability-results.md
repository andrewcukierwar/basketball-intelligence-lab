# Expected Impact centering and cold-start results

[Issue #218][issue] · [Frozen protocol](impact-identifiability-protocol.md) · [EXP-0030](../experiment-log.md#exp-0030--expected-impact-low-exposure-shrinkage-and-cold-start-replacement-proxy-202325)

## Summary and verdicts

**Verdict: Retain incumbent (`retain_incumbent`) for both arms.** All results below are **Experimental** retrospective development evidence on the exposed 2023–24 and 2024–25 seasons using the frozen `#36` raw Full SPM prior, `#135` as-of roster construction, `#129` daily cadence/minutes/pace, and `#39` frozen calibration.

1. **Low-exposure deviation shrinkage (`shrinkage`):** `retain_incumbent`. Multiplying 1–999 fit-window exposure deviations by 0.5 and recomputing the weighted residual intercept **worsened** pooled regular-season possession MSE by **+0.1219** (95% game CI `[+0.0154, +0.2278]`, week CI `[+0.0263, +0.2230]`), with both seasons worse (`+0.1286` in 2023–24, `+0.1151` in 2024–25). On the shrinkage-treated subset (192,554 possessions, 2,112 games), MSE worsened by `+0.2473`. Pregame regular-season margin RMSE worsened by `+0.0089` (week CI `[+0.0045, +0.0134]`) and win log loss by `+0.00046` (week CI `[+0.00024, +0.00071]`), below the material-harm thresholds (`+0.01` RMSE, `+0.0005` log loss) but consistently negative in direction.
2. **Cold replacement proxy (`cold`):** `retain_incumbent` due to insufficient per-season treated-game support under daily cadence (**73** treated regular-season games in 2023–24 and **75** in 2024–25, below the preregistered `>= 100` distinct treated games/season floor). On the 5,308 treated regular-season possessions (148 games), however, replacing the absent-player cold prior with the equal-player mean of 1–249 exposure box-history peers improved MSE by **−6.6709** (game CI `[−10.7863, −2.3479]`, week CI `[−9.7159, −1.3843]`), negative in both seasons (`−7.2733` in 2023–24, `−6.1451` in 2024–25). On all 418,479 regular-season possessions, MSE improved by `−0.0846` (game CI `[−0.1395, −0.0335]`, week CI `[−0.1806, −0.0059]`), and opening K0 total RMSE improved by `−0.0274` (player CI `[−0.0434, −0.0128]`). Under the `#129` daily minutes rule, projected cold minutes are `0.0%` in both seasons, confirming the daily team comparison as an exact negative control (`0.0` delta). Any future promotion of the cold proxy requires a separately preregistered evaluation with an independently eligible pregame minutes source (`#170`) that supports cold players.

## Parity, support, and negative controls

All 416 daily cutoffs (205 in 2023–24, 211 in 2024–25) were fit and frozen before their same-day outcomes entered history, then independently verified and scored from a clean checkout (`564865c`).

| Check | 2023–24 | 2024–25 | Threshold / expected |
| --- | --- | --- | --- |
| `#129` daily possession parity max abs gap | `0.000e+00` | `0.000e+00` | `<= 1e-6` |
| `#129` daily calibrated margin parity max abs gap | `2.000e-06` (pooled) | `2.000e-06` (pooled) | `<= 1e-4` |
| Cold negative control (untouched possessions) max abs gap | `0.0` | `0.0` | Exact `0.0` |
| Cold negative control (daily pregame games) max abs gap | `0.0` | `0.0` | Exact `0.0` |
| Daily pregame cold-minute share / empty rotations | `0.0%` / `0` | `0.0%` / `0` | Diagnostic negative control |
| Cold proxy `>= 20` peer cutoffs supported | `205 / 205` | `211 / 211` | `>= 20` per role |
| Eligible cold peers range (offense / defense) | `56–123` / `55–119` | `76–138` / `75–136` | `>= 20` |
| Cold prior shift vs incumbent (offense / defense) | `−0.9596` to `−0.3348` / `−0.3171` to `+0.0835` | `−1.0742` to `−0.5803` / `−0.2366` to `+0.0125` | Points per 100 |

## Realized-lineup possession results

Units are points per 100 possessions (MSE in `(pts/100)²`, MAE in `pts/100`). Paired 95% intervals use 2,000 bootstrap draws with seed `218`.

### Pooled and seasonal regular season + playoffs

| Scope | Possessions (Games) | Incumbent MSE | `shrinkage − incumbent` MSE (Game CI / Week CI) | `cold − incumbent` MSE (Game CI / Week CI) |
| --- | --- | --- | --- | --- |
| Regular pooled (all) | 418,479 (2,423) | 14,257.7633 | **+0.1219** (`[+0.0154, +0.2278]` / `[+0.0263, +0.2230]`) | **−0.0846** (`[−0.1395, −0.0335]` / `[−0.1806, −0.0059]`) |
| 2023–24 regular (all) | 210,324 (1,218) | 14,156.9304 | +0.1286 (`[+0.0024, +0.2557]` / `[+0.0177, +0.2334]`) | −0.0856 (`[−0.1647, −0.0093]` / `[−0.2135, +0.0047]`) |
| 2024–25 regular (all) | 208,155 (1,205) | 14,359.6468 | +0.1151 (`[−0.0523, +0.2734]` / `[−0.0376, +0.2809]`) | −0.0837 (`[−0.1631, −0.0097]` / `[−0.2451, +0.0242]`) |
| Playoffs pooled (all) | 26,725 (165) | 14,147.7009 | −0.1462 (`[−0.3148, +0.0286]` / `[−0.2986, +0.0385]`) | 0.0000 (`[0.0, 0.0]` / `[0.0, 0.0]`) |

### Treatment-positive regular-season slices

| Slice | Possessions (Games) | Incumbent MSE | Candidate − Incumbent MSE | 95% Game CI | 95% Week CI |
| --- | --- | --- | --- | --- | --- |
| `shrinkage_treated` pooled | 192,554 (2,112) | 14,206.4479 | **+0.2473** | `[+0.0251, +0.4793]` | `[+0.0312, +0.4623]` |
| `cold_treated` pooled (primary for `cold`) | 5,308 (148) | 13,785.4432 | **−6.6709** | `[−10.7863, −2.3479]` | `[−9.7159, −1.3843]` |
| `cold_treated` 2023–24 | 2,474 (73) | 13,623.4415 | −7.2733 | `[−13.7287, −0.9779]` | `[−12.0626, +0.9191]` |
| `cold_treated` 2024–25 | 2,834 (75) | 13,926.8660 | −6.1451 | `[−11.5702, −0.8022]` | `[−10.3316, +2.8711]` |

## Pregame team game outcomes (2023–25)

Evaluated on the pinned `#39` game cohort (2,455 regular-season games: 1,230 in 2023–24, 1,225 in 2024–25; 166 playoff games) with frozen `#39` calibration.

| Scope / Arm | Games | Margin RMSE | Margin MAE | Win Log Loss | Accuracy |
| --- | --- | --- | --- | --- | --- |
| Regular pooled — `incumbent` | 2,455 | 14.0908 | 11.0182 | 0.60822 | 66.97% |
| Regular pooled — `shrinkage` | 2,455 | 14.0997 | 11.0248 | 0.60868 | 66.92% |
| Regular pooled — `cold` (negative control) | 2,455 | 14.0908 | 11.0182 | 0.60822 | 66.97% |
| Regular pooled — `team_daily` | 2,455 | 14.0913 | 11.0173 | 0.60970 | 65.46% |
| Playoffs pooled — `incumbent` / `cold` | 166 | 16.2621 | 12.3537 | 0.63281 | 62.05% |
| Playoffs pooled — `shrinkage` | 166 | 16.2633 | 12.3546 | 0.63289 | 62.65% |
| Playoffs pooled — `team_daily` | 166 | 16.1354 | 12.4009 | 0.64426 | 61.45% |

Paired regular-season deltas:
- `shrinkage − incumbent`: Margin RMSE `+0.0089` (game CI `[+0.0043, +0.0132]`, week CI `[+0.0045, +0.0134]`); Log Loss `+0.000462` (game CI `[+0.000223, +0.000695]`, week CI `[+0.000239, +0.000712]`).
- `cold − incumbent`: Exact `0.0` on margin RMSE and log loss (`0.0%` cold minutes).
- `incumbent − team_daily`: Margin RMSE `−0.0005` (week CI `[−0.1195, +0.1187]`); Log Loss `−0.00148` (week CI `[−0.00717, +0.00437]`), confirming `#129` daily parity.

## Season-opening K0 player diagnostic

October 1 opening snapshots scored against each target season's `#28` zero-prior K0 target (regular + playoffs, `home_score_time` + `season_type`, penalties `2000/4000`, target-season role-exposure centering) for players with `>= 250` target possessions on both sides (**930** player-seasons: 454 in 2023–24, 476 in 2024–25; **555** unique players). K0 is a noisy surrogate and does not gate advancement.

| Arm / Contrast | Offense Raw RMSE (Centered) | Defense Raw RMSE (Centered) | Total Raw RMSE (Centered) | Total Bias |
| --- | --- | --- | --- | --- |
| `incumbent` | 1.6607 (1.6129) | 1.1765 (1.1764) | 2.1482 (2.1139) | +0.3824 |
| `shrinkage` | 1.6613 (1.6123) | 1.1728 (1.1727) | 2.1482 (2.1123) | +0.3912 |
| `cold` | 1.6370 (1.6074) | 1.1749 (1.1747) | 2.1209 (2.1009) | +0.2902 |
| `shrinkage − incumbent` (95% player CI) | +0.0005 `[−0.0025, +0.0035]` | −0.0037 `[−0.0064, −0.0015]` | −0.0000 `[−0.0039, +0.0040]` | — |
| `cold − incumbent` (95% player CI) | **−0.0238** `[−0.0382, −0.0098]` | −0.0015 `[−0.0041, +0.0009]` | **−0.0274** `[−0.0434, −0.0128]` | — |

On centered total RMSE, `cold − incumbent` was `−0.0130` (player CI `[−0.0278, +0.0008]`) and `shrinkage − incumbent` was `−0.0016` (player CI `[−0.0056, +0.0024]`).

## Decision gate audit

| Gate | `shrinkage` | `cold` |
| --- | --- | --- |
| Primary endpoint | All regular-season possession MSE | Treated regular-season possession MSE |
| Support floor (`>= 100` games/season) | Pass (`1,218`, `1,205`) | **Fail** (`73`, `75`) |
| Pooled primary delta `<= −0.25` | **Fail** (`+0.1219`) | Pass (`−6.6709`) |
| Both seasons negative | **Fail** (`+0.1286`, `+0.1151`) | Pass (`−7.2733`, `−6.1451`) |
| Both 95% CIs `< 0` | **Fail** | Pass (`[−10.79, −2.35]`, `[−9.72, −1.38]`) |
| Material harm guardrail | Pass (not flagged) | Pass (not flagged) |
| **Mechanical verdict** | **`retain_incumbent`** | **`retain_incumbent`** |

## Provenance and pinned private artifacts

- **Protocol:** `docs/research/impact-identifiability-protocol.md` (`fd03d9e69cbb63a794eed0e57972896cc508791f1cb32a784a835e8fcafae2af`)
- **Executable commit (fit & score):** `564865c54d8323f52e8b9a29d7a17e0fc5965102` (pre-run independent review on `688e76e`, 1 verification blocker fixed before execution)
- **Private forecast archive:** `data/processed/expected_impact/issue-218-v1/index.json` (`ef2a637505241ac5f7f29e5e6d2093390704df5a2357e8b31dd7311626020df2`, 356.5 s runtime)
- **Private score artifact:** `data/processed/expected_impact/issue-218-v1/scores.json` (`40d04357faeedf19bb8baa46223833b0dec4bd244360a1c7e61f1dbce0447497`, 3.4 s runtime)
- **Private K0 target artifacts:** `k0-target-2023.npz` (`6240239a79518222368ab6d75dbee1e79aa99c7b5d677778df22b3462349d1be`), `k0-target-2024.npz` (`455af87a3f8c73deaf0a3ba435817803f6a0bc4fc891b170e3e6eb0c53ddd666`)
- **Pinned inputs:** `#129` reference manifest `77cddbaf79b5871f5b52631ba8a506ac2ae0899d7ed9d921399f9a60f4b2916f`; `#215` registration `36cee3a185b5c581fe5ec7343928a035c25840b96012eca013ea7fef6063807f`; `#217` age manifest pinned; outcome digests `c08d168aeececf2e1d2e169f578a8f4bd591bd29d05ecc86b7d0b17f03af6c9f` (2023–24) and `0ab1787037010f4ffa49345fcf9506a60016811798d8fdb3fe96c5dae7d6b6a1` (2024–25).
- **Boundary:** Retrospective development evidence on exposed 2023–25 archives. The 2025–26 holdout remains unread. No external EPM ratings were read or used (ADR-0001).

[issue]: https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/218
