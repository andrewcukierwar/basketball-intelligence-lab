# M12 v3 Iteration 8 (`#754`, `v3-xRAPM-v9`) — Sealed Evaluation Results

- **Issue:** `#754` (parent `#723`; builds directly on merged `#752` / PR `#753`)
- **Scored commit:** `e5812dbc4b3ec390e92dfb61aa7cd9b6602b4eaa` (clean worktree; cleared pre-score by Claude Opus 5.5)
- **Tier:** `retrospective_exposed` (`prospective_claim: false`; Gold `2023–25` and Silver `2025–26` are exposed stress sets; `#671` closing-line comparison is isolated and `diagnostic_only: true`).
- **Selected candidate:** **`v9_eb6_bpm2_phys`** (`14/14` DEV checks passed; both prespecified candidates passed all 14 checks).
- **Locked stress decision:** **`offline_advance`** (`36/36` three-control Gold & Silver gates passed; `base_two_control_decision = offline_advance`, `screen_passed = true`) — **fourth consecutive `offline_advance`** (`#748`, `#750`, `#752`, `#754`).

## Executive Summary

- **Combined stress (`3,680` games, `2023–26`):** `v9_eb6_bpm2_phys` achieves new `#723` lows across all four primary and probabilistic metrics:
  - Margin RMSE **`13.7186`** (`−0.0064` vs `#752`, `−0.0126` vs `#750`, `−0.0153` vs `#748`, `−0.0384` vs `#744` `p = 0.0200`, `−0.1442` vs Rotation `#729` `p = 0.0000`, `−0.1743` vs Ten + Return `p = 0.0000`, `−0.3773` vs Original Ten `p = 0.0000`).
  - Margin MAE **`10.7158`** (`−0.0073` vs `#752`).
  - Win log loss **`0.58135`** (`−0.00027` vs `#752`) and win Brier **`0.19882`** (`−0.00015` vs `#752`).
- **Silver (`2025–26`, `n = 1,225`):** Reaches **`13.9347`** RMSE (`−0.0202` vs `#752` `95% CI [−0.0402, −0.0009], p = 0.0418`; `−0.0382` vs `#750` `p = 0.0050`; `−0.0538` vs `#748` `p = 0.0024`; `−0.2253` vs Rotation `p = 0.0008`), **`10.9086`** MAE, **`0.57295`** win log loss (`−0.00106` vs `#752`), and **`0.19522`** win Brier (`−0.00056` vs `#752`) — new `#723` lows on all four metrics, and within **`+0.0129`** RMSE of the `#671` closing spread (`13.9218`, `95% CI [−0.1209, +0.1471]`, `p = 0.8658`).
- **Return-EB-v6 projected minutes (`allocate_capacity_height`):** Cuts projected-minute error in every single DEV and Stress season (all 8 scopes, both MAE and RMSE), including **`−0.1602`** pooled DEV RMSE (`7.4376 → 7.2774`) and **`−0.1563`** combined Stress RMSE (`7.1284 → 6.9721`, first sub-`7.00` stress minute RMSE; MAE `5.2831 → 5.1726`, `−0.1105`).
- **Isolated `#671` closing-line diagnostic:** Combined gap narrows to **`+0.0500`** (`+0.04999`, `95% CI [−0.0275, +0.1313]`, `p = 0.2154`) vs `#671` Close (`13.6686`), closing **74.3%** of `#729`'s `+0.1942` gap.
- **Honest caveats:**
  - `2024–25` regressed modestly relative to `#752` (`13.5876` vs `13.5805`, `+0.0071`, `95% CI [−0.0148, +0.0300]`, `p = 0.5266`) and `#748` (`+0.0215`), leaving Gold essentially flat vs `#752` (`13.6095` vs `13.6089`, `+0.0006`, `p = 0.9332`; Gold MAE improved to `10.6196` vs `10.6225`, while Gold win log loss was `+0.00014` higher at `0.58555` vs `0.58541`).
  - Combined and Gold weekly-clustered 95% CIs vs `#752`, `#750`, and `#748` cross zero (only Silver vs `#752`/`#750`/`#748` and Combined vs `#744` and earlier exclude zero at 5%).
  - Combined win bias (`+0.00093`) is slightly larger in magnitude than `#752` (`+0.00073`) and `#750` (`+0.00021`), though well inside the `0.02` gate.
  - Because the four v9 components (`82f` `xSPM`, `m_3p`, `hca_dog` + `HetPlatt4`, and `Return-EB-v6`) were scored jointly as a single locked stress challenger, per-component attribution on stress is **Inferred** (not established by stress ablation).

## Artifacts & SHA-256 Hash Chain

| Artifact | Committed path | SHA-256 |
| --- | --- | --- |
| Development lock | `docs/research/v3-xrapm-v9-dev.json` | `e90db7525916b1a724be29e3e05c78c5c7541a1b6c7bd8349d166e1550757430` |
| Stress decision | `docs/research/v3-xrapm-v9-stress.json` | `afe14ba6ed98166e5625413f0a2cfee1fff1a002f170580d6056539cf44e6442` |
| Stress predictions (private) | stored privately in local build staging directory | `5acfc75253a44a36e4911caec2e212bf8428790082d32586fb424f3e9d4dd25f` |
| `#671` close diagnostic | `docs/research/v3-xrapm-v9-close.json` | `76ed2be3306c271e2c720ec864ba34813e7a944f24e642ceb6f786004d6dd660` |
| `#671` closing lines input | pinned external parquet (`diagnostic_only: true`) | `322bfd8c37090024a49de1aaf0093e94724795f133e14a33ad5e7d0bfb4467e7` |

- Byte-identity verified (`cmp -s`) between all 3 committed JSONs and their private seals.
- Independent rescore of all `3,680` private prediction rows across 5 scopes × 23 arms × 6 metrics matched `v3-xrapm-v9-stress.json` with max absolute error `0.000e+00`.
- Exact control reproduction (`0.000e+00` max diff across all metrics) confirmed against `v3-xrapm-v8-dev.json` (7 controls × 3 periods) and `v3-xrapm-v8-stress.json` (10 controls × 5 scopes).

## 1. Development Screen (`2021–23`, `N = 2,460`)

| Model | `2021–22` RMSE | `2022–23` RMSE | Pooled RMSE | Pooled MAE | Margin Bias | Win Log Loss | Win Brier | Win Bias | Checks |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `rotation` (`#729`) | 13.7732 | 12.5592 | 13.1802 | 10.3836 | +0.2225 | 0.61976 | 0.21490 | +0.00169 | — |
| `v3_740` | 13.6660 | 12.4768 | 13.0849 | 10.3018 | +0.2523 | 0.61523 | 0.21315 | +0.00028 | — |
| `v3_742` | 13.6360 | 12.4687 | 13.0654 | 10.2880 | +0.2644 | 0.61391 | 0.21262 | +0.00073 | — |
| `v4_744` | 13.5491 | 12.4927 | 13.0316 | 10.2547 | +0.2453 | 0.61180 | 0.21162 | −0.00010 | — |
| `v6_748` | 13.5131 | 12.4851 | 13.0093 | 10.2337 | +0.2156 | 0.61093 | 0.21129 | −0.00084 | — |
| `v7_750` | 13.4921 | 12.4902 | 13.0008 | 10.2299 | +0.1619 | 0.60996 | 0.21101 | −0.00639 | — |
| `v8_752` | 13.4854 | 12.4665 | 12.9859 | 10.2230 | +0.1513 | 0.60972 | 0.21095 | −0.00599 | — |
| `v9_eb5_bpm2_phys` | 13.4703 | 12.4552 | 12.9726 | 10.2096 | +0.1636 | 0.60885 | 0.21058 | −0.00540 | 14/14 |
| **`v9_eb6_bpm2_phys` (selected)** | **13.4726** | **12.4504** | **12.9716** | **10.2089** | **+0.1602** | **0.60875** | **0.21055** | **−0.00550** | **14/14** |

### Pooled DEV Weekly-Clustered Contrasts (`N = 2,460`, 50 weeks, 10,000 draws, seed 535)

| Contrast | Δ RMSE | 95% CI | Two-sided `p` |
| --- | ---: | ---: | ---: |
| `v9_eb5_bpm2_phys` − `rotation` | −0.2075 | [−0.3047, −0.1127] | 0.0000 |
| `v9_eb5_bpm2_phys` − `v3_740` | −0.1123 | [−0.1738, −0.0546] | 0.0002 |
| `v9_eb5_bpm2_phys` − `v3_742` | −0.0928 | [−0.1490, −0.0401] | 0.0004 |
| `v9_eb5_bpm2_phys` − `v4_744` | −0.0589 | [−0.0948, −0.0240] | 0.0004 |
| `v9_eb5_bpm2_phys` − `v6_748` | −0.0366 | [−0.0617, −0.0113] | 0.0052 |
| `v9_eb5_bpm2_phys` − `v7_750` | −0.0282 | [−0.0480, −0.0102] | 0.0012 |
| `v9_eb5_bpm2_phys` − `v8_752` | −0.0133 | [−0.0223, −0.0041] | 0.0058 |
| `v9_eb6_bpm2_phys` − `rotation` | −0.2086 | [−0.3029, −0.1159] | 0.0000 |
| `v9_eb6_bpm2_phys` − `v3_740` | −0.1133 | [−0.1732, −0.0560] | 0.0002 |
| `v9_eb6_bpm2_phys` − `v3_742` | −0.0938 | [−0.1483, −0.0421] | 0.0004 |
| `v9_eb6_bpm2_phys` − `v4_744` | −0.0600 | [−0.0948, −0.0264] | 0.0004 |
| `v9_eb6_bpm2_phys` − `v6_748` | −0.0377 | [−0.0633, −0.0126] | 0.0032 |
| `v9_eb6_bpm2_phys` − `v7_750` | −0.0292 | [−0.0495, −0.0109] | 0.0020 |
| **`v9_eb6_bpm2_phys` − `v8_752`** | **−0.0143** | **[−0.0258, −0.0028]** | **0.0168** |

## 2. Locked Gold (`2023–25`) & Silver (`2025–26`) Stress Results

### Margin RMSE by Scope

| Scope | `n` | Support | `candidate` (`v9_eb6_bpm2_phys`) | `v8_752` | `v7_750` | `v6_748` | `v4_744` | `v3_742` | `v3_740` | `rotation` | `ten_return` | `matched` | `ten` | Target Abs 95% CI | MSE − 169 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: |
| `2023–24` | 1,230 | 1,198/1,230 (0.97398) | **13.6312** | 13.6370 | 13.6378 | 13.6439 | 13.6578 | 13.6640 | 13.6906 | 13.8091 | 13.8124 | 13.8094 | 14.0051 | [13.0680, 14.2204] | +16.811 |
| `2024–25` | 1,225 | 1,211/1,225 (0.98857) | 13.5876 | 13.5805 | 13.5800 | **13.5661** | 13.5854 | 13.5911 | 13.6028 | 13.6139 | 13.6960 | 13.7061 | 13.8632 | [12.7944, 14.3487] | +15.623 |
| **Gold (`2023–25`)** | 2,455 | 2,409/2,455 (0.98126) | 13.6095 | 13.6089 | 13.6090 | **13.6051** | 13.6217 | 13.6276 | 13.6469 | 13.7121 | 13.7544 | 13.7579 | 13.9345 | [13.1230, 14.0943] | +16.218 |
| **Silver (`2025–26`)** | 1,225 | 1,212/1,225 (0.98939) | **13.9347** | 13.9549 | 13.9730 | 13.9886 | 14.0242 | 14.0578 | 14.0919 | 14.1600 | 14.1665 | 14.1663 | 14.4140 | [13.3844, 14.4636] | +25.177 |
| **Combined (`2023–26`)** | 3,680 | 3,621/3,680 (0.98397) | **13.7186** | 13.7250 | 13.7312 | 13.7339 | 13.7570 | 13.7723 | 13.7966 | 13.8628 | 13.8930 | 13.8952 | 14.0959 | [13.3613, 14.1003] | +19.200 |

### Weekly-Clustered Paired RMSE Contrasts (`candidate` minus control; 10,000 draws, seed 535)

| Control | `2023–24` Δ [95% CI] (`p`) | `2024–25` Δ [95% CI] (`p`) | Gold Δ [95% CI] (`p`) | Silver Δ [95% CI] (`p`) | Combined Δ [95% CI] (`p`) |
| --- | --- | --- | --- | --- | --- |
| `ten` | −0.3739 [−0.5733, −0.1604] (0.0004) | −0.2755 [−0.4602, −0.1029] (0.0010) | −0.3250 [−0.4592, −0.1881] (0.0000) | −0.4793 [−0.6680, −0.3075] (0.0000) | −0.3773 [−0.4919, −0.2687] (0.0000) |
| `matched` | −0.1781 [−0.2804, −0.0669] (0.0028) | −0.1184 [−0.2521, +0.0181] (0.0856) | −0.1484 [−0.2340, −0.0611] (0.0002) | −0.2316 [−0.3816, −0.0886] (0.0004) | −0.1766 [−0.2526, −0.1004] (0.0000) |
| `ten_return` | −0.1811 [−0.2837, −0.0693] (0.0022) | −0.1084 [−0.2405, +0.0242] (0.1090) | −0.1449 [−0.2297, −0.0583] (0.0002) | −0.2318 [−0.3820, −0.0891] (0.0006) | −0.1743 [−0.2498, −0.0984] (0.0000) |
| `rotation` | −0.1779 [−0.2907, −0.0648] (0.0018) | −0.0263 [−0.1698, +0.1119] (0.7336) | −0.1026 [−0.1928, −0.0143] (0.0218) | −0.2253 [−0.3616, −0.0925] (0.0008) | −0.1442 [−0.2218, −0.0692] (0.0000) |
| `v3_740` | −0.0594 [−0.1093, −0.0049] (0.0334) | −0.0151 [−0.1090, +0.0801] (0.7704) | −0.0374 [−0.0902, +0.0172] (0.1796) | −0.1572 [−0.2494, −0.0694] (0.0002) | −0.0780 [−0.1267, −0.0291] (0.0010) |
| `v3_742` | −0.0327 [−0.0808, +0.0148] (0.1830) | −0.0035 [−0.0896, +0.0855] (0.9362) | −0.0182 [−0.0670, +0.0318] (0.4690) | −0.1230 [−0.2207, −0.0396] (0.0030) | −0.0537 [−0.1005, −0.0085] (0.0168) |
| `v4_744` | −0.0265 [−0.0789, +0.0296] (0.3510) | +0.0023 [−0.0456, +0.0528] (0.9296) | −0.0122 [−0.0484, +0.0255] (0.5130) | −0.0894 [−0.1418, −0.0413] (0.0004) | −0.0384 [−0.0687, −0.0069] (0.0200) |
| `v6_748` | −0.0126 [−0.0488, +0.0282] (0.5190) | +0.0215 [−0.0182, +0.0629] (0.2988) | +0.0044 [−0.0235, +0.0334] (0.7732) | −0.0538 [−0.1035, −0.0159] (0.0024) | −0.0153 [−0.0402, +0.0088] (0.2128) |
| `v7_750` | −0.0066 [−0.0293, +0.0169] (0.5784) | +0.0076 [−0.0199, +0.0358] (0.5918) | +0.0005 [−0.0176, +0.0191] (0.9686) | −0.0382 [−0.0724, −0.0101] (0.0050) | −0.0126 [−0.0295, +0.0035] (0.1236) |
| `v8_752` | −0.0058 [−0.0237, +0.0108] (0.5244) | +0.0071 [−0.0148, +0.0300] (0.5266) | +0.0006 [−0.0129, +0.0147] (0.9332) | **−0.0202 [−0.0402, −0.0009] (0.0418)** | −0.0064 [−0.0180, +0.0055] (0.2824) |

### Secondary & Calibration Metrics

| Scope | Model | MAE | Margin Bias | Win Log Loss | Win Brier | Win Bias |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `2023–24` | `candidate` (`v9_eb6_bpm2_phys`) | **10.6493** | −0.0841 | 0.58685 | 0.20106 | +0.00856 |
| `2023–24` | `v8_752` | 10.6580 | −0.0848 | 0.58686 | 0.20109 | +0.00817 |
| `2023–24` | `v7_750` | 10.6543 | −0.0983 | **0.58659** | 0.20106 | +0.00751 |
| `2023–24` | `v6_748` | 10.6638 | −0.0908 | 0.58765 | 0.20143 | +0.00933 |
| `2023–24` | `rotation` | 10.8020 | −0.1020 | 0.59627 | 0.20552 | +0.01107 |
| `2024–25` | `candidate` (`v9_eb6_bpm2_phys`) | 10.5897 | +0.2916 | 0.58423 | 0.20017 | +0.00175 |
| `2024–25` | `v8_752` | 10.5868 | +0.3142 | 0.58395 | 0.20004 | +0.00174 |
| `2024–25` | `v7_750` | 10.5918 | +0.3007 | 0.58413 | 0.20018 | +0.00109 |
| `2024–25` | `v6_748` | **10.5825** | +0.3753 | **0.58359** | 0.20007 | +0.00513 |
| `2024–25` | `rotation` | 10.6343 | +0.5054 | 0.58367 | 0.20013 | +0.01051 |
| Gold | `candidate` (`v9_eb6_bpm2_phys`) | **10.6196** | +0.1034 | 0.58555 | 0.20062 | +0.00516 |
| Gold | `v8_752` | 10.6225 | +0.1143 | 0.58541 | **0.20056** | +0.00496 |
| Gold | `v7_750` | 10.6231 | +0.1008 | **0.58536** | 0.20062 | +0.00430 |
| Gold | `v6_748` | 10.6232 | +0.1418 | 0.58562 | 0.20075 | +0.00724 |
| Gold | `rotation` | 10.7183 | +0.2011 | 0.58998 | 0.20283 | +0.01079 |
| Silver | `candidate` (`v9_eb6_bpm2_phys`) | **10.9086** | +0.2474 | **0.57295** | **0.19522** | −0.00755 |
| Silver | `v8_752` | 10.9247 | +0.2560 | 0.57401 | 0.19578 | −0.00775 |
| Silver | `v7_750` | 10.9407 | +0.2550 | 0.57512 | 0.19627 | −0.00800 |
| Silver | `v6_748` | 10.9314 | +0.3425 | 0.57555 | 0.19638 | −0.00437 |
| Silver | `rotation` | 11.0182 | +0.4511 | 0.58134 | 0.19829 | +0.00006 |
| **Combined** | **`candidate` (`v9_eb6_bpm2_phys`)** | **10.7158** | +0.1513 | **0.58135** | **0.19882** | +0.00093 |
| Combined | `v8_752` | 10.7231 | +0.1615 | 0.58162 | 0.19897 | +0.00073 |
| Combined | `v7_750` | 10.7288 | +0.1521 | 0.58195 | 0.19917 | +0.00021 |
| Combined | `v6_748` | 10.7258 | +0.2086 | 0.58227 | 0.19930 | +0.00337 |
| Combined | `rotation` | 10.8181 | +0.2843 | 0.58711 | 0.20132 | +0.00722 |

### Three-Control Stress Decision Gates (`36/36` Passed → `offline_advance`)

| Scope | Control | Δ RMSE | Min Gain Req | CI Upper | Support | Log Loss | Margin Bias | Win Bias | Passed |
| --- | --- | ---: | ---: | ---: | :---: | :---: | :---: | :---: | :---: |
| Gold | `ten` | −0.3250 | 0.1393 | −0.1881 | Pass | Pass | Pass | Pass | **True** |
| Gold | `ten_return` | −0.1449 | 0.1375 | −0.0583 | Pass | Pass | Pass | Pass | **True** |
| Gold | `matched` | −0.1484 | 0.1376 | −0.0611 | Pass | Pass | Pass | Pass | **True** |
| Silver | `ten` | −0.4793 | 0.1441 | −0.3075 | Pass | Pass | Pass | Pass | **True** |
| Silver | `ten_return` | −0.2318 | 0.1417 | −0.0891 | Pass | Pass | Pass | Pass | **True** |
| Silver | `matched` | −0.2316 | 0.1417 | −0.0886 | Pass | Pass | Pass | Pass | **True** |

## 3. Return-EB-v6 Projected Minutes Audit

| Scope | Team-Games | `Return-EB-v5` MAE | `Return-EB-v6` MAE (Δ) | `Return-EB-v5` RMSE | `Return-EB-v6` RMSE (Δ) |
| --- | ---: | ---: | ---: | ---: | ---: |
| DEV `2021–22` | 2,460 | 5.5291 | **5.4194** (−0.1097) | 7.5254 | **7.3710** (−0.1544) |
| DEV `2022–23` | 2,460 | 5.4580 | **5.3356** (−0.1223) | 7.3488 | **7.1825** (−0.1663) |
| **DEV Pooled** | 4,920 | 5.4935 | **5.3775** (−0.1160) | 7.4376 | **7.2774** (−0.1602) |
| Stress `2023–24` | 2,460 | 5.1772 | **5.0845** (−0.0927) | 7.0069 | **6.8672** (−0.1396) |
| Stress `2024–25` | 2,450 | 5.3207 | **5.2013** (−0.1195) | 7.2036 | **7.0373** (−0.1663) |
| Stress Gold | 4,910 | 5.2488 | **5.1428** (−0.1061) | 7.1057 | **6.9526** (−0.1531) |
| Stress Silver | 2,450 | 5.3518 | **5.2323** (−0.1195) | 7.1737 | **7.0110** (−0.1627) |
| **Stress Combined** | 7,360 | 5.2831 | **5.1726** (−0.1105) | 7.1284 | **6.9721** (−0.1563) |

- Audit counts (`v9_audit`):
  - DEV (`2014–2022`): `1,325` players, `227,768` box events, `172` weeks solved, `8` playoff seasons loaded, `11` `player_bio` seasons loaded (`2013–2023`), `82` `xSPM` features, `5,238` deficit team-games redistributed.
  - Stress (`2014–2025`): `1,633` players, `307,119` box events, `247` weeks solved, `11` playoff seasons loaded, `14` `player_bio` seasons loaded (`2013–2026`), `82` `xSPM` features, `8,821` deficit team-games redistributed.
- Peak memory (measured via `/usr/bin/time -l`): DEV `4.93 GiB` max RSS (`6.26 GiB` peak footprint, `4m55s`); Stress `5.13 GiB` max RSS (`8.47 GiB` peak footprint, `8m25s`, `0` swaps).

## 4. Isolated `#671` Closing-Spread Diagnostic (`diagnostic_only: true`, `0` missing games)

| Scope | `n` | `#671` Close RMSE | `v9_eb6_bpm2_phys` RMSE | Gap vs Close | 95% CI | Two-sided `p` |
| --- | ---: | ---: | ---: | ---: | :---: | ---: |
| `2023–24` | 1,230 | 13.5720 | 13.6312 | +0.0593 | [−0.0939, +0.2219] | 0.4578 |
| `2024–25` | 1,225 | 13.5089 | 13.5876 | +0.0788 | [−0.0459, +0.1957] | 0.2072 |
| Gold (`2023–25`) | 2,455 | 13.5405 | 13.6095 | +0.0690 | [−0.0285, +0.1685] | 0.1650 |
| **Silver (`2025–26`)** | 1,225 | 13.9218 | **13.9347** | **+0.0129** | **[−0.1209, +0.1471]** | **0.8658** |
| **Combined (`2023–26`)** | 3,680 | 13.6686 | **13.7186** | **+0.0500** | **[−0.0275, +0.1313]** | **0.2154** |

### Combined Gap to `#671` Closing Spread Across `#723` Frontier

| Iteration | Model | Combined RMSE | Gap vs Close (`13.6686`) | Share of `#729` Gap Closed |
| --- | --- | ---: | ---: | ---: |
| `#729` | `rotation` | 13.8628 | +0.1942 | 0.0% |
| `#740` | `core6_eb_lc` | 13.7966 | +0.1280 | 34.1% |
| `#742` | `equal8_xrapm` | 13.7723 | +0.1037 | 46.6% |
| `#744` | `v4_fambal_od` | 13.7570 | +0.0884 | 54.5% |
| `#748` | `v6_sdv_ltout_eb4` | 13.7339 | +0.0653 | 66.4% |
| `#750` | `v7_roster_70f_ctx` | 13.7312 | +0.0626 | 67.8% |
| `#752` | `v8_hier_po` | 13.7250 | +0.0564 | 71.0% |
| **`#754`** | **`v9_eb6_bpm2_phys`** | **13.7186** | **+0.0500** | **74.3%** |
