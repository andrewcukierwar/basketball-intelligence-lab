# M12 v3 Iteration 7 (`#752`, `v3-xRAPM-v8`) — Sealed Evaluation Results

- **Issue:** `#752` (under parent `#723`)
- **Protocol:** `docs/research/v3-xrapm-v8-protocol.md`
- **Scored clean commit:** `2bfdd2fcdbdc63db80bbb628643b5dadee6ba930` (`2bfdd2f`)
- **Pre-score review:** Independent Claude Opus 5.5 review issued **CLEAR TO SCORE** on `2bfdd2f` (first-try, zero blockers).
- **Lineage & Tier:** `retrospective_exposed` (`prospective_claim: false`; Gold `2023–25` and Silver `2025–26` remain exposed stress sets; closing-line comparison is diagnostic only).
- **Selected candidate:** **`v8_hier_po`** (Joint Hierarchical Current-Season Team+Player Possession RAPM with `team_lam = 10,000.0`, prior-season playoff possessions at `w_po = 1.0`, actual-target `v3_xspm_actual` prior, early-season `nd * exp(-(gn - 1) / 8.0)` and `dens34_diff` Stage-1 physics, and hardened multi-factor `HetPlatt3(z_inj, z_late, z_pace)`).
- **Stress decision:** **`offline_advance`** (`base_two_control_decision: offline_advance`, all 36/36 three-control gates passed on Gold and Silver; **third consecutive `offline_advance`** in the `#723` series).

## Executive Summary

- **New `#723` combined & Silver records:** `v8_hier_po` achieved **`13.7250`** combined RMSE (`3,680` games; `−0.0062` vs `#750`'s `13.7312`, `−0.0089` vs `#748`'s `13.7339`, `−0.0320` vs `#744`'s `13.7570` with `p = 0.0294`, `−0.1378` vs Rotation `#729` with `p = 0.0000`) and **`13.9549`** Silver (`2025–26`) RMSE (`−0.0181` vs `#750`'s `13.9730`, `−0.0337` vs `#748`'s `13.9886`, `−0.0693` vs `#744`'s `14.0242` with `p = 0.0038`).
- **Probabilistic & MAE records on Combined and Silver:** Combined MAE dropped to **`10.7231`** (`−0.0057` vs `#750`, beating `#748`'s `10.7258`), combined win log loss dropped to **`0.58162`** (`−0.00033` vs `#750`), and combined win Brier dropped below `0.1990` for the first time at **`0.19897`** (`−0.00020` vs `#750`). On Silver, MAE fell `−0.0160` (`10.9247`), win log loss fell `−0.00111` (`0.57401`), and win Brier fell `−0.00049` (`0.19578`).
- **Closing-line gap narrowed by 71.0% vs `#729`:** Against the post-seal `#671` consensus closing spread (`13.6686` combined, `13.9218` Silver), the combined gap narrowed from `+0.1942` (Rotation `#729`) to **`+0.0564`** (`95% CI [−0.0225, +0.1378]`, `p = 0.1714` — not statistically distinguishable at 5%). On Silver (`2025–26`), the gap is **`+0.0331`** (`95% CI [−0.1037, +0.1700]`, `p = 0.6512`).
- **Exact control reproduction:** Every inherited control (`v7_750`, `v6_748`, `v4_744`, `v3_742`, `v3_740`, `rotation`) matched `v3-xrapm-v7-dev.json` to **`0.000e+00`** across all metrics and DEV scopes, and every stress control (`v7_750` through `ten`) matched `v3-xrapm-v7-stress.json` to **`0.000e+00`**.
- **Important caveats and honest limitations:**
  - **Gold (`2023–25`) is flat vs `#750`:** Gold RMSE is `13.6089` vs `#750`'s `13.6090` (`−0.0001`, `p = 0.9588`; `2023–24` improved `−0.0008`, while `2024–25` was `+0.0005` worse) and `+0.0038` worse than `#748`'s `13.6051` (`2024–25` `+0.0144` worse than `#748`, `p = 0.4148`). Almost all of the combined gain over `#750` came from Silver (`2025–26`, `−0.0181`).
  - **Incremental stress contrasts vs `#750` and `#748` are not individually statistically significant:** Weekly-clustered 95% CIs against `#750` and `#748` cross zero in every stress scope (Combined vs `#750`: `−0.0062` `[−0.0183, +0.0054]`, `p = 0.2954`; Combined vs `#748`: `−0.0089` `[−0.0309, +0.0129]`, `p = 0.4334`). On pooled DEV, `v8_hier_po` vs `#750` was significant (`−0.0149` `[−0.0313, −0.0004]`, `p = 0.0414`).
  - **Small secondary-metric tradeoffs on Gold / `2023–24`:** Compared with `#750`, `2023–24` MAE (`10.6580` vs `10.6543`), win log loss (`0.58686` vs `0.58659`), and Brier (`0.20109` vs `0.20106`) were marginally higher; Gold win log loss was `+0.00005` higher (`0.58541` vs `0.58536`); and Gold/Combined `margin_bias` (`+0.1143` vs `+0.1008`; `+0.1615` vs `+0.1521`) and `win_bias` (`+0.00496` vs `+0.00430`; `+0.00073` vs `+0.00021`) moved slightly further from zero (all well within gate limits, and improved vs `#748`).
  - **Component attribution — Inferred (untested by stress ablation):** The five bundled changes (joint hierarchical team+player RAPM, prior-season playoff possessions, actual-target xSPM, early-season/3-in-4 Stage-1 physics, and multi-factor `HetPlatt3`) were scored together on stress; individual per-component stress contributions were not ablated.

## Sealed Artifacts & Integrity Chain

| Artifact | Committed Path | SHA-256 |
|---|---|---|
| Development lock | `docs/research/v3-xrapm-v8-dev.json` | `7fa4232649593a3aa3a53017018bae094ecf08882ad954d22382605fe0120c66` |
| Stress decision | `docs/research/v3-xrapm-v8-stress.json` | `46d44989f89ed41c780afee33b608654c5cf61652a8e1d4e1ea9827626d4e40b` |
| Private predictions | Stored privately in local build staging directory | `8ec671ae47724774ae2fd84e74993d479882d54f9f10e022a47eae23e8a2ec3d` |
| Closing-line diagnostic | `docs/research/v3-xrapm-v8-close.json` | `7505cafdbaab2d0346d088c126104b7d460d04c1c4c1ac2bbebb1a13405c160e` |
| `#671` closing lines | Pinned external eval-only parquet | `322bfd8c37090024a49de1aaf0093e94724795f133e14a33ad5e7d0bfb4467e7` |

- `dev.json` and `stress.json` both record `manifest.commit = 2bfdd2fcdbdc63db80bbb628643b5dadee6ba930` on a clean worktree with 28 pinned source modules (`manifest.sources`) and identical non-commit manifests.
- `stress.development_sha256` equals `dev.json`'s SHA-256; `close.decision_sha256` equals `stress.json`'s SHA-256; `stress.predictions_sha256` equals the private `predictions.json`'s SHA-256.
- Independent rescore of all `3,680` private prediction rows across all 22 arms and 5 scopes matched `stress.json` with `max_err = 3.553e-15`.

## Development Selection (`2021–22` and `2022–23`, `N = 2,460`)

Both prespecified candidates (`v8_hier_nop` and `v8_hier_po`) passed all **13/13** development gates and broke `13.00` pooled DEV RMSE. `v8_hier_po` was selected by lower pooled RMSE (`12.9859` vs `12.9864`).

| Model | `2021–22` RMSE | `2022–23` RMSE | Pooled RMSE | Pooled MAE | Margin Bias | Win Log Loss | Win Brier | Win Bias |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `rotation` (`#729`) | 13.7732 | 12.5592 | 13.1802 | 10.3836 | +0.2225 | 0.61976 | 0.21490 | +0.00169 |
| `v3_740` (`#740`) | 13.6660 | 12.4768 | 13.0849 | 10.3018 | +0.2523 | 0.61523 | 0.21315 | +0.00028 |
| `v3_742` (`#742`) | 13.6360 | 12.4687 | 13.0654 | 10.2880 | +0.2644 | 0.61391 | 0.21262 | +0.00073 |
| `v4_744` (`#744`) | 13.5491 | 12.4927 | 13.0316 | 10.2547 | +0.2453 | 0.61180 | 0.21162 | −0.00010 |
| `v6_748` (`#748`) | 13.5131 | 12.4851 | 13.0093 | 10.2337 | +0.2156 | 0.61093 | 0.21129 | −0.00084 |
| `v7_750` (`#750`) | 13.4921 | 12.4902 | 13.0008 | 10.2299 | +0.1619 | 0.60996 | 0.21101 | −0.00639 |
| `v8_hier_nop` | 13.4874 | **12.4653** | 12.9864 | **10.2223** | +0.1519 | **0.60969** | **0.21092** | −0.00591 |
| **`v8_hier_po` (selected)** | **13.4854** | 12.4665 | **12.9859** | 10.2230 | **+0.1513** | 0.60972 | 0.21095 | −0.00599 |

### Selected DEV Contrasts (`v8_hier_po`, weekly-clustered, 10,000 draws, seed 535)

| Contrast | `2021–22` Δ [95% CI] (`p`) | `2022–23` Δ [95% CI] (`p`) | Pooled Δ [95% CI] (`p`) |
|---|---|---|---|
| vs `rotation` | −0.2878 [−0.4379, −0.1454] (0.0000) | −0.0927 [−0.2085, +0.0190] (0.1064) | −0.1942 [−0.2927, −0.0979] (0.0000) |
| vs `v3_740` | −0.1806 [−0.2768, −0.0939] (0.0000) | −0.0103 [−0.0692, +0.0474] (0.7150) | −0.0990 [−0.1600, −0.0413] (0.0004) |
| vs `v3_742` | −0.1506 [−0.2356, −0.0736] (0.0000) | −0.0023 [−0.0577, +0.0526] (0.9304) | −0.0795 [−0.1350, −0.0278] (0.0016) |
| vs `v4_744` | −0.0637 [−0.1224, −0.0092] (0.0202) | −0.0262 [−0.0643, +0.0099] (0.1676) | −0.0457 [−0.0812, −0.0125] (0.0050) |
| vs `v6_748` | −0.0277 [−0.0635, +0.0041] (0.0940) | −0.0187 [−0.0527, +0.0180] (0.3166) | −0.0234 [−0.0480, +0.0010] (0.0618) |
| vs `v7_750` | −0.0067 [−0.0214, +0.0073] (0.3680) | −0.0238 [−0.0531, +0.0016] (0.0644) | −0.0149 [−0.0313, −0.0004] (0.0414) |

## Stress Evaluation (`Gold 2023–25` + `Silver 2025–26`, `N = 3,680`)

### Margin RMSE, Support, Target CIs & MSE − 169

| Scope | Games (`n`) | Support | `candidate` (`v8_hier_po`) | `v7_750` | `v6_748` | `v4_744` | `v3_742` | `v3_740` | `rotation` | `ten_return` | `matched` | `ten` | Target Weekly 95% CI | `MSE − 169` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|
| `2023–24` | 1,230 | 1,198/1,230 (97.40%) | **13.6370** | 13.6378 | 13.6439 | 13.6578 | 13.6640 | 13.6906 | 13.8091 | 13.8124 | 13.8094 | 14.0051 | [13.0740, 14.2226] | +16.9691 |
| `2024–25` | 1,225 | 1,211/1,225 (98.86%) | 13.5805 | 13.5800 | **13.5661** | 13.5854 | 13.5911 | 13.6028 | 13.6139 | 13.6960 | 13.7061 | 13.8632 | [12.7915, 14.3398] | +15.4302 |
| **Gold (`2023–25`)** | 2,455 | 2,409/2,455 (98.13%) | 13.6089 | 13.6090 | **13.6051** | 13.6217 | 13.6276 | 13.6469 | 13.7121 | 13.7544 | 13.7579 | 13.9345 | [13.1221, 14.0931] | +16.2012 |
| **Silver (`2025–26`)** | 1,225 | 1,212/1,225 (98.94%) | **13.9549** | 13.9730 | 13.9886 | 14.0242 | 14.0578 | 14.0919 | 14.1600 | 14.1665 | 14.1663 | 14.4140 | [13.4119, 14.4812] | +25.7390 |
| **Combined (`all`)** | 3,680 | 3,621/3,680 (98.40%) | **13.7250** | 13.7312 | 13.7339 | 13.7570 | 13.7723 | 13.7966 | 13.8628 | 13.8930 | 13.8952 | 14.0959 | [13.3712, 14.1075] | +19.3762 |

### Stress Weekly-Clustered Paired Bootstrap Contrasts (`candidate − control`, 10,000 draws, seed 535)

| Control | `2023–24` | `2024–25` | Gold (`2023–25`) | Silver (`2025–26`) | Combined (`all`) |
|---|---|---|---|---|---|
| `ten` | −0.3680 [−0.5642, −0.1580] (`0.0006`) | −0.2826 [−0.4627, −0.1133] (`0.0004`) | −0.3256 [−0.4579, −0.1904] (`0.0000`) | −0.4591 [−0.6447, −0.2898] (`0.0000`) | −0.3709 [−0.4839, −0.2643] (`0.0000`) |
| `matched` | −0.1723 [−0.2691, −0.0676] (`0.0022`) | −0.1256 [−0.2527, +0.0040] (`0.0578`) | −0.1491 [−0.2299, −0.0661] (`0.0000`) | −0.2114 [−0.3543, −0.0724] (`0.0014`) | −0.1702 [−0.2428, −0.0971] (`0.0000`) |
| `ten_return` | −0.1753 [−0.2719, −0.0695] (`0.0016`) | −0.1155 [−0.2411, +0.0109] (`0.0754`) | −0.1456 [−0.2264, −0.0631] (`0.0000`) | −0.2116 [−0.3544, −0.0726] (`0.0014`) | −0.1679 [−0.2399, −0.0951] (`0.0000`) |
| `rotation` | −0.1721 [−0.2837, −0.0561] (`0.0038`) | −0.0334 [−0.1730, +0.0995] (`0.6426`) | −0.1032 [−0.1919, −0.0173] (`0.0188`) | −0.2052 [−0.3418, −0.0719] (`0.0028`) | −0.1378 [−0.2143, −0.0636] (`0.0000`) |
| `v3_740` | −0.0536 [−0.1029, +0.0009] (`0.0540`) | −0.0222 [−0.1091, +0.0654] (`0.6244`) | −0.0380 [−0.0880, +0.0131] (`0.1432`) | −0.1370 [−0.2268, −0.0536] (`0.0008`) | −0.0716 [−0.1177, −0.0258] (`0.0012`) |
| `v3_742` | −0.0269 [−0.0722, +0.0189] (`0.2532`) | −0.0106 [−0.0907, +0.0709] (`0.8012`) | −0.0188 [−0.0650, +0.0275] (`0.4254`) | −0.1029 [−0.1954, −0.0239] (`0.0072`) | −0.0473 [−0.0917, −0.0053] (`0.0258`) |
| `v4_744` | −0.0207 [−0.0682, +0.0328] (`0.4380`) | −0.0049 [−0.0454, +0.0392] (`0.8210`) | −0.0128 [−0.0444, +0.0208] (`0.4346`) | −0.0693 [−0.1178, −0.0216] (`0.0038`) | −0.0320 [−0.0591, −0.0037] (`0.0294`) |
| `v6_748` | −0.0068 [−0.0429, +0.0335] (`0.7266`) | +0.0144 [−0.0173, +0.0499] (`0.4148`) | +0.0038 [−0.0210, +0.0297] (`0.7944`) | −0.0337 [−0.0787, +0.0027] (`0.0712`) | −0.0089 [−0.0309, +0.0129] (`0.4334`) |
| `v7_750` | −0.0008 [−0.0160, +0.0151] (`0.9304`) | +0.0005 [−0.0158, +0.0191] (`0.9894`) | −0.0001 [−0.0113, +0.0120] (`0.9588`) | −0.0181 [−0.0458, +0.0067] (`0.1580`) | −0.0062 [−0.0183, +0.0054] (`0.2954`) |

### Secondary Metrics (`candidate` vs `#750`, `#748`, `#744`, and `rotation`)

| Scope | Model | MAE | Margin Bias | Win Log Loss | Win Brier | Win Bias |
|---|---|---:|---:|---:|---:|---:|
| `2023–24` | `candidate` (`v8_hier_po`) | 10.6580 | **−0.0848** | 0.58686 | 0.20109 | +0.00817 |
| `2023–24` | `v7_750` | **10.6543** | −0.0983 | **0.58659** | **0.20106** | **+0.00751** |
| `2023–24` | `v6_748` | 10.6638 | −0.0908 | 0.58765 | 0.20143 | +0.00933 |
| `2024–25` | `candidate` (`v8_hier_po`) | 10.5868 | +0.3142 | 0.58395 | **0.20004** | +0.00174 |
| `2024–25` | `v7_750` | 10.5918 | **+0.3007** | 0.58413 | 0.20018 | **+0.00109** |
| `2024–25` | `v6_748` | **10.5825** | +0.3753 | **0.58359** | 0.20007 | +0.00513 |
| Gold | `candidate` (`v8_hier_po`) | **10.6225** | +0.1143 | 0.58541 | **0.20056** | +0.00496 |
| Gold | `v7_750` | 10.6231 | **+0.1008** | **0.58536** | 0.20062 | **+0.00430** |
| Gold | `v6_748` | 10.6232 | +0.1418 | 0.58562 | 0.20075 | +0.00724 |
| Gold | `v4_744` | 10.6490 | +0.1674 | 0.58652 | 0.20116 | +0.00753 |
| Gold | `rotation` | 10.7183 | +0.2011 | 0.58998 | 0.20283 | +0.01079 |
| Silver | `candidate` (`v8_hier_po`) | **10.9247** | +0.2560 | **0.57401** | **0.19578** | −0.00775 |
| Silver | `v7_750` | 10.9407 | **+0.2550** | 0.57512 | 0.19627 | −0.00800 |
| Silver | `v6_748` | 10.9314 | +0.3425 | 0.57555 | 0.19638 | −0.00437 |
| Silver | `v4_744` | 10.9564 | +0.3430 | 0.57773 | 0.19721 | −0.00504 |
| Silver | `rotation` | 11.0182 | +0.4511 | 0.58134 | 0.19829 | **+0.00006** |
| Combined | `candidate` (`v8_hier_po`) | **10.7231** | +0.1615 | **0.58162** | **0.19897** | +0.00073 |
| Combined | `v7_750` | 10.7288 | **+0.1521** | 0.58195 | 0.19917 | **+0.00021** |
| Combined | `v6_748` | 10.7258 | +0.2086 | 0.58227 | 0.19930 | +0.00337 |
| Combined | `v4_744` | 10.7513 | +0.2258 | 0.58360 | 0.19985 | +0.00334 |
| Combined | `rotation` | 10.8181 | +0.2843 | 0.58711 | 0.20132 | +0.00722 |

### Three-Control Stress Decision Gates (`offline_advance` — 36/36 Passed)

| Scope | Control | `delta_rmse` | `min_gain` | `ci_high` | `support_ok` | `point_ok` | `ci_ok` | `log_loss_ok` | `margin_bias_ok` | `win_bias_ok` | Passed |
|---|---|---:|---:|---:|---|---|---|---|---|---|---|
| Gold | `ten` | −0.3256 | 0.1393 | −0.1904 | true | true | true | true | true | true | **true** |
| Gold | `ten_return` | −0.1456 | 0.1375 | −0.0631 | true | true | true | true | true | true | **true** |
| Gold | `matched` | −0.1491 | 0.1376 | −0.0661 | true | true | true | true | true | true | **true** |
| Silver | `ten` | −0.4591 | 0.1441 | −0.2898 | true | true | true | true | true | true | **true** |
| Silver | `ten_return` | −0.2116 | 0.1417 | −0.0726 | true | true | true | true | true | true | **true** |
| Silver | `matched` | −0.2114 | 0.1417 | −0.0724 | true | true | true | true | true | true | **true** |

## Post-Seal Closing-Line Diagnostic (`#671`, `diagnostic_only: true`, 0 Missing Games)

| Scope | `n` | `candidate` (`v8_hier_po`) | `#671` Close | `candidate − close` [95% CI] | `p` (two-sided) |
|---|---:|---:|---:|---|---:|
| `2023–24` | 1,230 | 13.6370 | 13.5720 | +0.0651 [−0.0919, +0.2305] | 0.4190 |
| `2024–25` | 1,225 | 13.5805 | 13.5089 | +0.0716 [−0.0536, +0.1892] | 0.2546 |
| Gold (`2023–25`) | 2,455 | 13.6089 | 13.5405 | +0.0684 [−0.0312, +0.1685] | 0.1772 |
| Silver (`2025–26`) | 1,225 | 13.9549 | 13.9218 | +0.0331 [−0.1037, +0.1700] | 0.6512 |
| **Combined (`all`)** | 3,680 | **13.7250** | **13.6686** | **+0.0564 [−0.0225, +0.1378]** | **0.1714** |

### `#723` Closing-Line Gap Progression (Combined `3,680` Games)

| Milestone | Combined RMSE | Gap vs Close (`13.6686`) | Gap Narrowed vs `#729` |
|---|---:|---:|---:|
| `#729` Rotation + Return | 13.8628 | +0.1942 | 0.0% |
| `#740` (`v3-consensus`) | 13.7966 | +0.1280 | 34.1% |
| `#742` (`v3-xRAPM`) | 13.7723 | +0.1037 | 46.6% |
| `#744` (`v3-xRAPM-v4`) | 13.7570 | +0.0884 | 54.5% |
| `#748` (`v3-xRAPM-v6`) | 13.7339 | +0.0653 | 66.4% |
| `#750` (`v3-xRAPM-v7`) | 13.7312 | +0.0626 | 67.8% |
| **`#752` (`v3-xRAPM-v8`)** | **13.7250** | **+0.0564** | **71.0%** |

## Audit Summary (`v8_audit`)

- **DEV (`2014–2022`):** 1,325 players, 30 teams, 227,768 player-log xSPM events across 9 seasons (8 audited `player_game` seasons, `2017–18` absent as expected), 8 prior playoff seasons loaded, 172 weeks solved, `playoff_weights = [0.0, 1.0]`, `team_lam = 10,000.0`, `early_tau = 8.0`, `early_penalty = 200.0`, `dens34_penalty = 150.0`.
- **Stress (`2014–2025`):** 1,633 players, 30 teams, 307,119 player-log xSPM events across 12 seasons (11 audited `player_game` seasons), 11 prior playoff seasons loaded, 247 weeks solved, `playoff_weights = [1.0]`, peak RSS 4.38 GB (4,700,733,440 bytes) in 6m52s, zero swaps.
- **Note on `Return-EB-v5` minutes:** Unchanged from `#750` (`5.2831` MAE / `7.1284` RMSE combined across 7,360 team-games, matching `#750` to `0.000e+00`).
