# M12 v3 Iteration 9 (`#756`, `v3-xRAPM-v10`) — Sealed Evaluation Results

- **Issue:** `#756` (parent `#723`; extends merged `#754` / PR `#755` `v3-xRAPM-v9`)
- **Scored commit:** `3236c12d321b57bd8302dc96af369b11879d1e85` (clean worktree, cleared `CLEAR TO SCORE` by independent Claude Opus 5.5 adversarial pre-score review)
- **Tier:** `retrospective_exposed` (`prospective_claim: false`; Gold `2023–25` and Silver `2025–26` remain exposed stress sets; `#671` closing-line comparison is isolated and `diagnostic_only: true`)
- **Final decision:** **`offline_advance`** — **fifth consecutive `offline_advance`** (`36/36` three-control Gold/Silver gate flags passed; `base_two_control_decision: offline_advance`; `screen_passed: true`)

## Executive Summary

- **Locked DEV selection (`2021–23`, `N = 2,460`):** Both prespecified candidates cleared `15/15` DEV checks and beat `#754` (`v9_754`, `12.9716`) at nominal `p < 0.05` (unadjusted for exploratory DEV search). The locked screen selected **`v10_3fam_warm_odp`** at **`12.9532`** pooled RMSE (**`−0.0184`** vs `#754`, `95% CI [−0.0361, −0.0005]`, **`p = 0.0404`**; win log loss **`0.60800`**, `−0.00075`; MAE **`10.1938`**, `−0.0151`), edging runner-up `v10_3fam_odp` (`12.9535`, `−0.0180`, `p = 0.0446`; win LL `0.60809`).
- **Combined Stress (`2023–26`, `N = 3,680`):** New `#723` lows across all four accuracy/calibration metrics among all 24 evaluated arms — RMSE **`13.7058`** (`−0.0128` vs `#754`, `−0.1569` vs `#729` Rotation `p = 0.0002`), MAE **`10.7055`** (`−0.0103`), win log loss **`0.58084`** (`−0.00051`), and win Brier **`0.19860`** (`−0.00022`).
- **First sub-`13.60` Gold RMSE (`2023–25`, `n = 2,455`):** **`13.5950`** (`−0.0145` vs `#754`, `−0.0101` vs `#748`'s prior Gold low `13.6051`), driven by a statistically significant `2023–24` gain (`13.6007`, `−0.0305` vs `#754`, `95% CI [−0.0595, −0.0031]`, **`p = 0.0258`**). Gold also sets new `#723` lows on MAE (`10.6104`), win LL (`0.58508`), and win Brier (`0.20044`).
- **Silver (`2025–26`, `n = 1,225`) within `+0.0035` of `#671` Closing Spreads:** **`13.9253`** (`−0.0094` vs `#754`, `−0.0632` vs `#748` `p = 0.0222`, `−0.2347` vs Rotation `p = 0.0008`), vs `#671` Close **`13.9218`** (`+0.0035`, `95% CI [−0.1242, +0.1290]`, **`p = 0.9718`**), alongside new Silver lows on MAE (`10.8960`), win LL (`0.57234`), and win Brier (`0.19489`).
- **Closing-Spread Gap Progression (Isolated `#671` Diagnostic, `N = 3,680`):** Combined gap to `#671` Close (`13.6686`) narrowed to **`+0.0372`** (`95% CI [−0.0398, +0.1162]`, `p = 0.3484`), closing **`80.8%`** of `#729` Rotation's `+0.1942` gap (up from `74.3%` in `#754`). None of the five scope gaps (`2023–24`, `2024–25`, Gold, Silver, Combined) is statistically distinguishable from the closing line at the 5% level.
- **Caveats & Attribution:**
  - On `2024–25` (`n = 1,225`), point RMSE (`13.5893` vs `#754`'s `13.5876`, `+0.0016`, `p = 0.9170`) and win LL (`0.58431` vs `0.58423`, `+0.00008`) are slightly worse than `#754`, while MAE (`10.5801` vs `10.5897`, `−0.0096`) and win Brier (`0.20013` vs `0.20017`, `−0.00004`) improved. Margin bias magnitudes vs `#754` are also slightly larger on Silver (`+0.2577` vs `+0.2474`) and Combined (`+0.1550` vs `+0.1513`).
  - **Inferred (untested by stress ablation):** The three additions (`sdv_current_impact` 3-family consensus + `>= 2016` warm/OD blend, asymmetric `15k/35k` unit-scaled `xSPM`, and `od_prod_diff`) were scored together on stress; per-component stress attribution is inferred from exploratory DEV ablations rather than separate stress runs.
  - Upstream `sportsdataverse/sportsdataverse-data` (`nba_current_impact`) fitted all 4 Kalman shock SDs strictly on `2007–2013` and trained walk-forward box priors strictly on `1997..s-1`, but upstream's go/no-go release gate inspected `2014–2026` aggregate metrics (consistent with our `retrospective_exposed` / `prospective_claim: false` tier).

## Sealed Artifacts & Hash Chain

| Artifact | Committed Path | SHA-256 | Notes |
| --- | --- | --- | --- |
| DEV Lock | `docs/research/v3-xrapm-v10-dev.json` | `08442c2f0c61b6e07efb43f69a802abd5c85971cf0e8cab5860ef4a783325147` | Byte-identical to private seal; commit `3236c12d…` |
| Stress Decision | `docs/research/v3-xrapm-v10-stress.json` | `39b24912bfc8ac45ea937f78c9f0b01644eb964e428bf0e2ea79843cdbf52014` | Byte-identical to private seal; `development_sha256` = `08442c2f…` |
| Private Predictions | *(private local build staging dir, `chmod 700`)* | `d11127f8265ccff52677cda74734213231325c039684c5fbf2c2dd37432627cb` | `3,680` regular-season rows × `24` arms; independent rescore max error `0.000e+00` |
| `#671` Close Diagnostic | `docs/research/v3-xrapm-v10-close.json` | `fe529dadfe0b1eb7a1f393ceabb93f45dce75f02b24e3c17ea18bf79267d0182` | `diagnostic_only: true`; `decision_sha256` = `39b24912…`; `lines_sha256` = `322bfd8c…` |

**Exact Control Reproduction & Parity:**
- All 8 DEV controls (`rotation`, `v3_740`, `v3_742`, `v4_744`, `v6_748`, `v7_750`, `v8_752`, `v9_754`) matched `docs/research/v3-xrapm-v9-dev.json` at **`0.000e+00`** across `2021`, `2022`, and `pooled`.
- All 23 non-candidate stress arms matched `docs/research/v3-xrapm-v9-stress.json` at **`0.000e+00`** across all 5 scopes.
- Fail-closed stress parity guards passed (`1e-9` DEV forecast parity across all 9 models; `1e-12` DEV minute parity on `return_eb_v4_748`, `return_eb_v5`, `return_eb_v6`; full non-commit manifest match).

## Development Screen (`2021–23`, `N = 2,460`)

| Model | 2021–22 RMSE | 2022–23 RMSE | Pooled RMSE | Pooled MAE | Win Log Loss | Win Brier | Margin Bias | Win Bias | Checks |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `rotation` (`#729`) | 13.7732 | 12.5592 | 13.1802 | 10.3836 | 0.61976 | 0.21490 | +0.2225 | +0.00169 | ctrl |
| `v3_740` | 13.6660 | 12.4768 | 13.0849 | 10.3018 | 0.61523 | 0.21315 | +0.2523 | +0.00028 | ctrl |
| `v3_742` | 13.6360 | 12.4687 | 13.0654 | 10.2880 | 0.61391 | 0.21262 | +0.2644 | +0.00073 | ctrl |
| `v4_744` | 13.5491 | 12.4927 | 13.0316 | 10.2547 | 0.61180 | 0.21162 | +0.2453 | −0.00010 | ctrl |
| `v6_748` | 13.5131 | 12.4851 | 13.0093 | 10.2337 | 0.61093 | 0.21129 | +0.2156 | −0.00084 | ctrl |
| `v7_750` | 13.4921 | 12.4902 | 13.0008 | 10.2299 | 0.60996 | 0.21101 | +0.1619 | −0.00639 | ctrl |
| `v8_752` | 13.4854 | 12.4665 | 12.9859 | 10.2230 | 0.60972 | 0.21095 | +0.1513 | −0.00599 | ctrl |
| `v9_754` | 13.4726 | 12.4504 | 12.9716 | 10.2089 | 0.60875 | 0.21055 | +0.1602 | −0.00550 | ctrl |
| `v10_3fam_odp` | 13.4580 | **12.4286** | 12.9535 | 10.1962 | 0.60809 | 0.21022 | +0.1562 | −0.00526 | 15/15 |
| **`v10_3fam_warm_odp` (selected)** | **13.4516** | 12.4349 | **12.9532** | **10.1938** | **0.60800** | **0.21018** | +0.1688 | −0.00536 | **15/15** |

### DEV Weekly-Clustered Contrasts (`N = 2,460`, `50` weeks, `10,000` draws, seed `535`)

| Contrast | Δ RMSE | 95% CI | Two-sided `p` |
| --- | ---: | --- | ---: |
| `v10_3fam_warm_odp − rotation` | −0.2269 | [−0.3252, −0.1293] | 0.0000 |
| `v10_3fam_warm_odp − v3_740` | −0.1317 | [−0.2002, −0.0666] | 0.0000 |
| `v10_3fam_warm_odp − v3_742` | −0.1122 | [−0.1755, −0.0517] | 0.0004 |
| `v10_3fam_warm_odp − v4_744` | −0.0784 | [−0.1226, −0.0357] | 0.0000 |
| `v10_3fam_warm_odp − v6_748` | −0.0561 | [−0.0909, −0.0223] | 0.0006 |
| `v10_3fam_warm_odp − v7_750` | −0.0476 | [−0.0779, −0.0193] | 0.0010 |
| `v10_3fam_warm_odp − v8_752` | −0.0327 | [−0.0559, −0.0098] | 0.0062 |
| `v10_3fam_warm_odp − v9_754` | −0.0184 | [−0.0361, −0.0005] | 0.0404 |
| `v10_3fam_odp − v9_754` | −0.0180 | [−0.0354, −0.0005] | 0.0446 |
| `v10_3fam_warm_odp − v10_3fam_odp` | −0.0003 | [−0.0086, +0.0078] | 0.9332 |

## Locked Gold / Silver Stress Results (`2023–26`, `N = 3,680`)

### Margin RMSE & Target Distance

| Scope | `n` | Support | `v10` (cand) | `v9_754` | `v8_752` | `v7_750` | `v6_748` | `v4_744` | `v3_742` | `v3_740` | Rotation | Ten+Ret | Matched | Ten | Cand 95% CI | MSE − 169 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| `2023–24` | 1,230 | 1,198 (97.40%) | **13.6007** | 13.6312 | 13.6370 | 13.6378 | 13.6439 | 13.6578 | 13.6640 | 13.6906 | 13.8091 | 13.8124 | 13.8094 | 14.0051 | [13.0371, 14.1952] | 15.980 |
| `2024–25` | 1,225 | 1,211 (98.86%) | 13.5893 | 13.5876 | 13.5805 | 13.5800 | **13.5661** | 13.5854 | 13.5911 | 13.6028 | 13.6139 | 13.6960 | 13.7061 | 13.8632 | [12.7875, 14.3576] | 15.668 |
| **Gold (`2023–25`)** | 2,455 | 2,409 (98.13%) | **13.5950** | 13.6095 | 13.6089 | 13.6090 | 13.6051 | 13.6217 | 13.6276 | 13.6469 | 13.7121 | 13.7544 | 13.7579 | 13.9345 | [13.1032, 14.0855] | 15.824 |
| **Silver (`2025–26`)** | 1,225 | 1,212 (98.94%) | **13.9253** | 13.9347 | 13.9549 | 13.9730 | 13.9886 | 14.0242 | 14.0578 | 14.0919 | 14.1600 | 14.1665 | 14.1663 | 14.4140 | [13.3712, 14.4528] | 24.915 |
| **Combined (`2023–26`)** | 3,680 | 3,621 (98.40%) | **13.7058** | 13.7186 | 13.7250 | 13.7312 | 13.7339 | 13.7570 | 13.7723 | 13.7966 | 13.8628 | 13.8930 | 13.8952 | 14.0959 | [13.3447, 14.0897] | 18.850 |

### Weekly-Clustered Stress Contrasts (`candidate − control`, `10,000` draws, seed `535`)

| Scope | vs `ten` | vs `matched` | vs `ten_return` | vs `rotation` | vs `v3_740` | vs `v3_742` | vs `v4_744` | vs `v6_748` | vs `v7_750` | vs `v8_752` | vs `v9_754` |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `2023–24` | −0.4044 `[−0.6084, −0.1835]` `p=0.0000` | −0.2087 `[−0.3242, −0.0853]` `p=0.0010` | −0.2116 `[−0.3267, −0.0883]` `p=0.0010` | −0.2084 `[−0.3238, −0.0896]` `p=0.0006` | −0.0899 `[−0.1569, −0.0201]` `p=0.0110` | −0.0632 `[−0.1273, +0.0001]` `p=0.0502` | −0.0571 `[−0.1230, +0.0106]` `p=0.1004` | −0.0431 `[−0.0911, +0.0086]` `p=0.1024` | −0.0371 `[−0.0747, +0.0003]` `p=0.0518` | −0.0363 `[−0.0691, −0.0047]` `p=0.0212` | **−0.0305** `[−0.0595, −0.0031]` `p=0.0258` |
| `2024–25` | −0.2739 `[−0.4534, −0.0999]` `p=0.0014` | −0.1168 `[−0.2600, +0.0271]` `p=0.1170` | −0.1068 `[−0.2493, +0.0356]` `p=0.1478` | −0.0246 `[−0.1743, +0.1211]` `p=0.7632` | −0.0135 `[−0.1213, +0.0971]` `p=0.8140` | −0.0018 `[−0.1027, +0.1030]` `p=0.9722` | +0.0039 `[−0.0609, +0.0719]` `p=0.9106` | +0.0232 `[−0.0332, +0.0836]` `p=0.4274` | +0.0093 `[−0.0363, +0.0575]` `p=0.7102` | +0.0088 `[−0.0346, +0.0558]` `p=0.7158` | +0.0016 `[−0.0280, +0.0321]` `p=0.9170` |
| **Gold** | −0.3394 `[−0.4760, −0.1997]` `p=0.0000` | −0.1629 `[−0.2567, −0.0681]` `p=0.0002` | −0.1594 `[−0.2535, −0.0653]` `p=0.0002` | −0.1170 `[−0.2125, −0.0230]` `p=0.0130` | −0.0518 `[−0.1152, +0.0139]` `p=0.1194` | −0.0326 `[−0.0916, +0.0289]` `p=0.2874` | −0.0267 `[−0.0736, +0.0216]` `p=0.2646` | −0.0101 `[−0.0480, +0.0300]` `p=0.6014` | −0.0140 `[−0.0445, +0.0171]` `p=0.3668` | −0.0139 `[−0.0412, +0.0149]` `p=0.3314` | −0.0145 `[−0.0351, +0.0063]` `p=0.1664` |
| **Silver** | −0.4887 `[−0.6792, −0.3141]` `p=0.0000` | −0.2410 `[−0.4045, −0.0877]` `p=0.0016` | −0.2412 `[−0.4047, −0.0886]` `p=0.0016` | −0.2347 `[−0.3660, −0.1066]` `p=0.0008` | −0.1666 `[−0.2739, −0.0656]` `p=0.0008` | −0.1324 `[−0.2462, −0.0358]` `p=0.0060` | −0.0988 `[−0.1685, −0.0350]` `p=0.0018` | −0.0632 `[−0.1328, −0.0066]` `p=0.0222` | −0.0477 `[−0.1028, +0.0005]` `p=0.0528` | −0.0296 `[−0.0754, +0.0150]` `p=0.1878` | −0.0094 `[−0.0401, +0.0215]` `p=0.5298` |
| **All** | −0.3901 `[−0.5071, −0.2796]` `p=0.0000` | −0.1894 `[−0.2706, −0.1056]` `p=0.0000` | −0.1871 `[−0.2685, −0.1038]` `p=0.0000` | −0.1569 `[−0.2357, −0.0784]` `p=0.0002` | −0.0907 `[−0.1475, −0.0333]` `p=0.0026` | −0.0665 `[−0.1221, −0.0130]` `p=0.0158` | −0.0511 `[−0.0909, −0.0114]` `p=0.0132` | −0.0281 `[−0.0625, +0.0053]` `p=0.0998` | −0.0254 `[−0.0531, +0.0013]` `p=0.0610` | −0.0192 `[−0.0437, +0.0054]` `p=0.1214` | −0.0128 `[−0.0299, +0.0048]` `p=0.1512` |

### Secondary Metrics (`candidate` vs `#754`, `#752`, Rotation, and `ten_return`)

| Scope | Model | MAE | Win Log Loss | Win Brier | Margin Bias | Win Bias |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `2023–24` | **`v10` (cand)** | **10.6405** | **0.58585** | **0.20076** | −0.0829 | +0.00849 |
| `2023–24` | `v9_754` | 10.6493 | 0.58685 | 0.20106 | −0.0841 | +0.00856 |
| `2023–24` | `v8_752` | 10.6580 | 0.58686 | 0.20109 | −0.0848 | +0.00817 |
| `2023–24` | `rotation` | 10.8020 | 0.59627 | 0.20552 | −0.1020 | +0.01107 |
| `2023–24` | `ten_return` | 10.7736 | 0.59871 | 0.20633 | −0.2070 | +0.00819 |
| `2024–25` | **`v10` (cand)** | **10.5801** | 0.58431 | **0.20013** | +0.2912 | +0.00187 |
| `2024–25` | `v9_754` | 10.5897 | 0.58423 | 0.20017 | +0.2916 | +0.00175 |
| `2024–25` | `v8_752` | 10.5868 | 0.58395 | 0.20004 | +0.3142 | +0.00174 |
| `2024–25` | `rotation` | 10.6343 | **0.58367** | 0.20013 | +0.5054 | +0.01051 |
| `2024–25` | `ten_return` | 10.6984 | 0.59086 | 0.20321 | +0.3054 | +0.00735 |
| **Gold** | **`v10` (cand)** | **10.6104** | **0.58508** | **0.20044** | +0.1037 | +0.00519 |
| **Gold** | `v9_754` | 10.6196 | 0.58555 | 0.20062 | +0.1034 | +0.00516 |
| **Gold** | `v8_752` | 10.6225 | 0.58541 | 0.20056 | +0.1143 | +0.00496 |
| **Gold** | `rotation` | 10.7183 | 0.58998 | 0.20283 | +0.2011 | +0.01079 |
| **Gold** | `ten_return` | 10.7361 | 0.59479 | 0.20477 | +0.0487 | +0.00777 |
| **Silver** | **`v10` (cand)** | **10.8960** | **0.57234** | **0.19489** | +0.2577 | −0.00750 |
| **Silver** | `v9_754` | 10.9086 | 0.57295 | 0.19522 | +0.2474 | −0.00755 |
| **Silver** | `v8_752` | 10.9247 | 0.57401 | 0.19578 | +0.2560 | −0.00775 |
| **Silver** | `rotation` | 11.0182 | 0.58134 | 0.19829 | +0.4511 | +0.00006 |
| **Silver** | `ten_return` | 11.1072 | 0.58466 | 0.19978 | +0.3679 | −0.00029 |
| **Combined** | **`v10` (cand)** | **10.7055** | **0.58084** | **0.19860** | +0.1550 | +0.00096 |
| **Combined** | `v9_754` | 10.7158 | 0.58135 | 0.19882 | +0.1513 | +0.00093 |
| **Combined** | `v8_752` | 10.7231 | 0.58162 | 0.19897 | +0.1615 | +0.00073 |
| **Combined** | `rotation` | 10.8181 | 0.58711 | 0.20132 | +0.2843 | +0.00722 |
| **Combined** | `ten_return` | 10.8596 | 0.59142 | 0.20311 | +0.1549 | +0.00509 |

### Three-Control Gate Breakdown (`36/36` Passed → `offline_advance`)

| Scope | Control | `Δ RMSE` | Min Gain | Weekly `ci_high` | `support_ok` | `point_ok` | `ci_ok` | `log_loss_ok` | `margin_bias_ok` | `win_bias_ok` | Passed |
| --- | --- | ---: | ---: | ---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Gold | `ten` | −0.3394 | 0.1393 | −0.1997 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Gold | `ten_return` | −0.1594 | 0.1375 | −0.0653 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Gold | `matched` | −0.1629 | 0.1376 | −0.0681 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Silver | `ten` | −0.4887 | 0.1441 | −0.3141 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Silver | `ten_return` | −0.2412 | 0.1417 | −0.0886 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Silver | `matched` | −0.2410 | 0.1417 | −0.0877 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |

## Isolated `#671` Closing-Spread Diagnostic (`diagnostic_only: true`, `0` Missing Games)

| Scope | `n` | `#671` Close | `v10` (cand) | `v9_754` | `v8_752` | `v6_748` | Rotation | `v10 − Close` | 95% CI | Two-sided `p` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| `2023–24` | 1,230 | 13.5720 | 13.6007 | 13.6312 | 13.6370 | 13.6439 | 13.8091 | +0.0288 | [−0.1200, +0.1852] | 0.7164 |
| `2024–25` | 1,225 | 13.5089 | 13.5893 | 13.5876 | 13.5805 | 13.5661 | 13.6139 | +0.0804 | [−0.0500, +0.2018] | 0.2160 |
| **Gold (`2023–25`)** | 2,455 | 13.5405 | 13.5950 | 13.6095 | 13.6089 | 13.6051 | 13.7121 | +0.0545 | [−0.0439, +0.1536] | 0.2760 |
| **Silver (`2025–26`)** | 1,225 | 13.9218 | 13.9253 | 13.9347 | 13.9549 | 13.9886 | 14.1600 | **+0.0035** | [−0.1242, +0.1290] | **0.9718** |
| **Combined (`2023–26`)** | 3,680 | 13.6686 | 13.7058 | 13.7186 | 13.7250 | 13.7339 | 13.8628 | **+0.0372** | [−0.0398, +0.1162] | **0.3484** |

### `#723` Closing-Spread Gap Progression (Combined `N = 3,680`, `#671` Close = `13.6686`)

| Iteration / Issue | Combined RMSE | Gap vs Close | Share of `#729` Gap Closed | Stress Decision |
| --- | ---: | ---: | ---: | :---: |
| `#729` Rotation | 13.8628 | +0.1942 | 0.0% | baseline |
| `#740` `v3-consensus` | 13.7966 | +0.1280 | 34.1% | `retain` |
| `#742` `v3-xRAPM` | 13.7723 | +0.1037 | 46.6% | `retain` |
| `#744` `v3-xRAPM-v4` | 13.7570 | +0.0884 | 54.5% | `retain` |
| `#748` `v3-xRAPM-v6` | 13.7339 | +0.0653 | 66.4% | `offline_advance` |
| `#750` `v3-xRAPM-v7` | 13.7312 | +0.0626 | 67.8% | `offline_advance` |
| `#752` `v3-xRAPM-v8` | 13.7250 | +0.0564 | 71.0% | `offline_advance` |
| `#754` `v3-xRAPM-v9` | 13.7186 | +0.0500 | 74.3% | `offline_advance` |
| **`#756` `v3-xRAPM-v10`** | **13.7058** | **+0.0372** | **80.8%** | **`offline_advance`** |

## Runtime, Memory & Audit Summary

- **DEV (`350.1s`, peak RSS `4.24 GB`):** `1,325` players, `227,768` events, `172` weeks, `8` playoff seasons; `sdv_current_impact` loaded `11` seasons (`2013..2023`), `166,151` rows, `291` snapshots, `2,460` avail games (`99.71%` minute match rate), `13,208` warm games.
- **Stress (`881.1s`, peak RSS `3.41 GB`):** `1,633` players, `307,119` events, `247` weeks, `11` playoff seasons; `sdv_current_impact` loaded `14` seasons (`2013..2026`), `213,158` rows, `366` snapshots, `6,140` avail games (`99.71%` minute match rate), `16,888` warm games.
- **Minutes (`Return-EB-v6`, inherited unchanged from `#754`):** DEV pooled MAE `5.3775` / RMSE `7.2774`; Stress combined MAE `5.1726` / RMSE `6.9721` (exact `0.000e+00` match to `#754`).
