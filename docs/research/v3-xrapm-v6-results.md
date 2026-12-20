# Issue #748 Results — Extended 2018–2026 SDV Injury Ledger, T−30 Gap Backfill & Long-Term Absence-Shock Head (`v3-xRAPM-v6`)

**Decision**: **`offline_advance`** (first full three-control pass across both Gold and Silver in `#723` history) · **Selected DEV Candidate**: `v6_sdv_eb4_lt` · **Tier**: `retrospective_exposed` (`prospective_claim = false`) · **Parent**: [#723](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/723) · **Issue**: [#748](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/748)

## Executive summary

Iteration 5 (`#748`) kept `#744`'s responsive 6-season `v3-xRAPM-v4` backbone (`day_hl = 700.0`, `season_decay = 0.80`, `XRAPM_MAX_SEASON_AGE = 6`, `50/50 Core6 + v3-xRAPM-v4`) completely untouched and introduced genuinely new pregame availability data — SHA-256-pinned official NBA injury reports for `2018–19` through `2025–26` (`sportsdataverse/sportsdataverse-data`, adding `2,919` pre-2021 regular-season games and fail-closed T−30 gap backfills for `22` missing `#669` team-games across `2021–26`) — together with `2018+` availability-era Stage-1 training, the strictly-causal 450-day long-term `OUT` absence-shock feature (`lt_out_30`, threshold `12.0` min, penalty `250.0`), and `Return-EB-v4` competitive-leverage minutes.

- **Development (`2021–22` & `2022–23`, 2,460 games)**: Both prespecified candidates passed all 11 gates; `v6_sdv_eb4_lt` won at **`13.0093`** pooled RMSE (`−0.0223` vs `#744`'s `13.0316`; `2021–22 −0.0360`, `2022–23 −0.0076`) and `0.61093` win log loss (`−0.00087`).
- **Locked Stress (`2023–26`, 3,680 games) — Full `offline_advance`**:
  - **Passed all 36 three-control hurdles** (support, ≥1% point gain, weekly 95% CI upper bound `< 0`, win log loss, margin bias, and win bias) against **all three controls** (`Original Ten`, `Ten + Return`, `Ten + Return-EB`) on **both Gold and Silver**.
  - **Combined (`2023–26`, 3,680 games)**: **`13.7339`** RMSE — statistically significant improvements over **every** prior `#723` milestone: `−0.0230` vs `#744` (`[−0.0431, −0.0040]`, `p = 0.0182`), `−0.0384` vs `#742` (`p = 0.0398`), `−0.0627` vs `#740` (`p = 0.0042`), `−0.1288` vs `#729 Rotation` (`p = 0.0010`), `−0.1590` vs `Ten + Return` (`p = 0.0000`), `−0.1613` vs `Ten + Return-EB` (`p = 0.0000`), and `−0.3620` vs `Original Ten` (`p = 0.0000`).
  - **Every season improved over `#744` on RMSE, MAE, win log loss, and Brier** (with two small bias regressions: `2023–24` margin bias `−0.0908` vs `−0.0681` and Combined win bias `+0.00337` vs `+0.00334`):
    - `2023–24`: `13.6439` (`−0.0139`), MAE `10.6638`, log loss `0.58765`, Brier `0.20143`.
    - `2024–25`: `13.5661` (`−0.0193`), MAE `10.5825`, log loss **`0.58359`** and Brier **`0.20007`** (first iteration to beat `#729 Rotation`, `#740`, `#742`, and `#744` simultaneously on `2024–25` win log loss and Brier).
    - **Gold (`2023–25`, 2,455 games)**: **`13.6051`** (`−0.0166` vs `#744`; `−0.1493` vs `Ten + Return`, `p = 0.0000`).
    - **Silver (`2025–26`, 1,225 games)**: **`13.9886`** — first model in `#723` history below `14.00` on Silver (`−0.0356` vs `#744`, `p = 0.0560`; `−0.1779` vs `Ten + Return`, `p = 0.0064`; win log loss `0.57555`, Brier `0.19638`).
  - **Isolated `#671` closing-spread diagnostic (`13.6686` combined)**: Combined gap narrowed from `#729`'s `+0.1942` → `#740`'s `+0.1280` → `#742`'s `+0.1037` → `#744`'s `+0.0884` → **`#748`'s `+0.0653`** (a **66.4%** reduction from `#729`). `v6_sdv_eb4_lt` is **not statistically distinguishable from `#671` closing spreads at 5% in any scope** — `2023–24` (`+0.0719`, `p = 0.3828`), `2024–25` (`+0.0572`, `p = 0.3506`), Gold (`+0.0646`, `p = 0.2060`), Silver (`+0.0667`, `p = 0.3688`), and Combined (`+0.0653`, `[−0.0151, +0.1482]`, `p = 0.1162`).
- **Minutes & caveats**: `v6_sdv_eb4_lt` improved projected-minute MAE over `#744` in all 6 scopes (DEV `−0.0094`, combined stress `−0.0073`), while minute RMSE improved on DEV (`−0.0067`) and worsened slightly in all 5 stress scopes (`+0.0041` to `+0.0160`, combined `+0.0098`). Comparing SDV against `#669` on the `2021–23` DEV seasons shows ~13% of team-games differ by 1–2 players (**Inferred**: pre-2021 SDV availability likely has slightly lower player-matching fidelity than `#669`). **Inferred (untested by per-component stress ablation)**: because the extended `2018–2026` SDV ledger, `lt_out_30`, and `Return-EB-v4` were scored together as a prespecified unit on stress, individual stress contributions of each sub-component were not isolated by stress ablations.

## Provenance and audit seals

- **Scored commit**: `b2d690ae0378f342736cd76ddde61626cab2cfdf` (cleared pre-score `CLEAR TO SCORE` by independent Claude Opus 5.5 adversarial review on clean worktree; full repo `pytest` 3,710 passed / 6 skipped, `ruff`, and strict `mypy src` across 365 files clean; zero code edits between lock, stress, and close).
- **Committed aggregate artifacts** (byte-identical to private seals stored privately in the local build staging directory):
  - Development lock (`docs/research/v3-xrapm-v6-dev.json`): `bbf30eb763c0088e4cb04a03456effcda7590f736035b1d872a50e4ae0757594`
  - Stress decision (`docs/research/v3-xrapm-v6-stress.json`): `22d9fc8ced618b00a51fde800d288ec3d920d57db494ee9554adbd698179f11f`
  - Close diagnostic (`docs/research/v3-xrapm-v6-close.json`): `27f3e3cb59011e580a1ff6df71955301829371732ecd3eb3df67f3d87f6fd66c`
- **Private predictions seal**: `1e93fe44b482120ec0fb3c450b18e2e965d515161d4fa5f9017892cfe4bd785b` (stored privately in the local build staging directory; independent arithmetic rescore across all 3,680 rows matched every reported RMSE and win log loss value to `0.00e+00`).
- **Pinned `#671` lines parquet**: `322bfd8c37090024a49de1aaf0093e94724795f133e14a33ad5e7d0bfb4467e7` (0 missing games across all 3,680 stress games; `diagnostic_only = true`).
- **Exact prior-iteration reproduction & parity**: `v4_744`, `v3_742`, `v3_740`, and `Rotation` reproduced `#744`'s `v3-xrapm-v4-dev.json` to `0.00e+00` across `2021–22`, `2022–23`, and pooled DEV; the one-shot stress run (`4m23s`, `4.45 GB` max RSS) passed fail-closed `1e-9` dev-to-stress parity on all 5 models and `1e-12` minute parity on both `return_eb_v3_744` and `v6_sdv_eb4_lt`.
- **SDV ledger coverage**: loaded `9,048` games (`17,892` reported team-games) across `2018–26`, adding `2,919` pre-2021 SDV regular-season games and backfilling `22` missing `#669` team-games across `2021–26` (`4` on DEV, `18` on stress) under strict fail-closed T−30 UTC clocks.

## Development screen (`2021–22` & `2022–23`, 2,460 games)

| Model | 2021–22 RMSE | 2022–23 RMSE | Pooled RMSE | Pooled MAE | Pooled Log Loss | Pooled Brier | Pooled Margin Bias | Pooled Win Bias | Eligible |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `Rotation + Return` | 13.7732 | 12.5592 | 13.1802 | 10.3836 | 0.61976 | 0.21490 | +0.2225 | +0.00169 | — |
| `#740` (`v3_740`) | 13.6660 | 12.4768 | 13.0849 | 10.3018 | 0.61523 | 0.21315 | +0.2523 | +0.00028 | — |
| `#742` (`v3_742`) | 13.6360 | 12.4687 | 13.0654 | 10.2880 | 0.61391 | 0.21262 | +0.2644 | +0.00073 | — |
| `#744` (`v4_744`) | 13.5491 | 12.4927 | 13.0316 | 10.2547 | 0.61180 | 0.21162 | +0.2453 | −0.00010 | — |
| `v6_sdv_eb3_lt` | 13.5217 | **12.4822** | 13.0123 | 10.2368 | 0.61124 | 0.21141 | +0.2238 | −0.00057 | Pass (11/11) |
| **`v6_sdv_eb4_lt`** | **13.5131** | 12.4851 | **13.0093** | **10.2337** | **0.61093** | **0.21129** | +0.2156 | −0.00084 | **Selected** |

Pooled development weekly-clustered paired contrasts (10,000 draws, seed 535):
- `v6_sdv_eb4_lt − Rotation`: `−0.1709` `[−0.2643, −0.0785]`, `p = 0.0002`
- `v6_sdv_eb4_lt − v3_740`: `−0.0756` `[−0.1311, −0.0225]`, `p = 0.0038`
- `v6_sdv_eb4_lt − v3_742`: `−0.0561` `[−0.1068, −0.0087]`, `p = 0.0188`
- `v6_sdv_eb4_lt − v4_744`: `−0.0223` `[−0.0494, +0.0028]`, `p = 0.0782`
- `v6_sdv_eb3_lt − v4_744`: `−0.0192` `[−0.0441, +0.0042]`, `p = 0.1058`

## Locked Gold/Silver stress results (`2023–26`, 3,680 games)

### Margin RMSE & target diagnostics

| Scope | Support | **`v6_sdv_eb4_lt`** | `#744` (`v4_744`) | `#742` (`v3_742`) | `#740` (`v3_740`) | `Rotation` | `Ten + Return` | `Ten + Return-EB` | `Original Ten` | Candidate 95% Week CI | MSE − 169 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| `2023–24` | 1198/1230 (97.40%) | **13.6439** | 13.6578 | 13.6640 | 13.6906 | 13.8091 | 13.8124 | 13.8094 | 14.0051 | `[13.0724, 14.2358]` | +17.155 |
| `2024–25` | 1211/1225 (98.86%) | **13.5661** | 13.5854 | 13.5911 | 13.6028 | 13.6139 | 13.6960 | 13.7061 | 13.8632 | `[12.7751, 14.3293]` | +15.039 |
| **Gold (`2023–25`)** | 2409/2455 (98.13%) | **13.6051** | 13.6217 | 13.6276 | 13.6469 | 13.7121 | 13.7544 | 13.7579 | 13.9345 | `[13.1160, 14.0935]` | +16.099 |
| **Silver (`2025–26`)** | 1212/1225 (98.94%) | **13.9886** | 14.0242 | 14.0578 | 14.0919 | 14.1600 | 14.1665 | 14.1663 | 14.4140 | `[13.4448, 14.5240]` | +26.680 |
| **Combined (`2023–26`)** | 3621/3680 (98.40%) | **13.7339** | 13.7570 | 13.7723 | 13.7966 | 13.8628 | 13.8930 | 13.8952 | 14.0959 | `[13.3749, 14.1177]` | +19.621 |

### Weekly-clustered paired RMSE contrasts (`v6_sdv_eb4_lt − control`, 10,000 draws, seed 535)

| Scope | vs `#744` (`v4_744`) | vs `#742` (`v3_742`) | vs `#740` (`v3_740`) | vs `Rotation` | vs `Ten + Return` | vs `Ten + Return-EB` | vs `Original Ten` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `2023–24` | `−0.0139` `[−0.0485, +0.0201]`, `p = 0.4418` | `−0.0201` `[−0.0648, +0.0278]`, `p = 0.3950` | `−0.0468` `[−0.0972, +0.0096]`, `p = 0.1008` | `−0.1653` `[−0.2806, −0.0483]`, `p = 0.0064` | `−0.1685` `[−0.2614, −0.0695]`, `p = 0.0010` | `−0.1655` `[−0.2580, −0.0669]`, `p = 0.0012` | `−0.3612` `[−0.5474, −0.1622]`, `p = 0.0000` |
| `2024–25` | `−0.0193` `[−0.0459, +0.0079]`, `p = 0.1654` | `−0.0250` `[−0.0970, +0.0467]`, `p = 0.5072` | `−0.0367` `[−0.1181, +0.0438]`, `p = 0.3826` | `−0.0478` `[−0.1812, +0.0788]`, `p = 0.4872` | `−0.1299` `[−0.2509, −0.0039]`, `p = 0.0430` | `−0.1400` `[−0.2662, −0.0103]`, `p = 0.0324` | `−0.2971` `[−0.4893, −0.1246]`, `p = 0.0004` |
| **Gold** | `−0.0166` `[−0.0387, +0.0052]`, `p = 0.1320` | `−0.0225` `[−0.0657, +0.0200]`, `p = 0.3070` | `−0.0417` `[−0.0898, +0.0066]`, `p = 0.0942` | `−0.1069` `[−0.1942, −0.0204]`, `p = 0.0152` | `−0.1493` `[−0.2273, −0.0691]`, `p = 0.0000` | `−0.1528` `[−0.2330, −0.0713]`, `p = 0.0000` | `−0.3293` `[−0.4622, −0.1985]`, `p = 0.0000` |
| **Silver** | `−0.0356` `[−0.0774, +0.0007]`, `p = 0.0560` | `−0.0692` `[−0.1405, +0.0000]`, `p = 0.0502` | `−0.1033` `[−0.1814, −0.0259]`, `p = 0.0106` | `−0.1715` `[−0.3078, −0.0400]`, `p = 0.0098` | `−0.1779` `[−0.3072, −0.0461]`, `p = 0.0064` | `−0.1777` `[−0.3074, −0.0457]`, `p = 0.0064` | `−0.4254` `[−0.6099, −0.2602]`, `p = 0.0000` |
| **Combined** | **`−0.0230`** `[−0.0431, −0.0040]`, **`p = 0.0182`** | **`−0.0384`** `[−0.0758, −0.0013]`, **`p = 0.0398`** | **`−0.0627`** `[−0.1052, −0.0199]`, **`p = 0.0042`** | **`−0.1288`** `[−0.2044, −0.0554]`, **`p = 0.0010`** | **`−0.1590`** `[−0.2273, −0.0903]`, **`p = 0.0000`** | **`−0.1613`** `[−0.2302, −0.0911]`, **`p = 0.0000`** | **`−0.3620`** `[−0.4730, −0.2573]`, **`p = 0.0000`** |

*(Note: on Silver vs `#742`, the stored weekly 95% CI upper bound is `+0.00005`, just above zero.)*

### Secondary metrics (Gold, Silver, Combined)

| Scope | Model | MAE | Win Log Loss | Win Brier | Margin Bias | Win Bias |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| **Gold** | **`v6_sdv_eb4_lt`** | **10.6232** | **0.58562** | **0.20075** | +0.1418 | +0.00724 |
| **Gold** | `#744` (`v4_744`) | 10.6490 | 0.58652 | 0.20116 | +0.1674 | +0.00753 |
| **Gold** | `Rotation` | 10.7183 | 0.58998 | 0.20283 | +0.2011 | +0.01079 |
| **Gold** | `Ten + Return` | 10.7361 | 0.59479 | 0.20477 | +0.0487 | +0.00777 |
| **Silver** | **`v6_sdv_eb4_lt`** | **10.9314** | **0.57555** | **0.19638** | +0.3425 | −0.00437 |
| **Silver** | `#744` (`v4_744`) | 10.9564 | 0.57773 | 0.19721 | +0.3430 | −0.00504 |
| **Silver** | `Rotation` | 11.0182 | 0.58134 | 0.19829 | +0.4511 | +0.00006 |
| **Silver** | `Ten + Return` | 11.1072 | 0.58466 | 0.19978 | +0.3679 | −0.00029 |
| **Combined** | **`v6_sdv_eb4_lt`** | **10.7258** | **0.58227** | **0.19930** | +0.2086 | +0.00337 |
| **Combined** | `#744` (`v4_744`) | 10.7513 | 0.58360 | 0.19985 | +0.2258 | +0.00334 |
| **Combined** | `Rotation` | 10.8181 | 0.58711 | 0.20132 | +0.2843 | +0.00722 |
| **Combined** | `Ten + Return` | 10.8596 | 0.59142 | 0.20311 | +0.1549 | +0.00509 |

### Three-control stress gate outcome

- **Gold (`2023–25`)**: **PASS** against all three controls:
  - `Original Ten`: `−0.3293` vs `0.1393` min gain, CI upper `−0.1985`
  - `Ten + Return`: `−0.1493` vs `0.1375` min gain, CI upper `−0.0691`
  - `Ten + Return-EB`: `−0.1528` vs `0.1376` min gain, CI upper `−0.0713`
- **Silver (`2025–26`)**: **PASS** against all three controls:
  - `Original Ten`: `−0.4254` vs `0.1441` min gain, CI upper `−0.2602`
  - `Ten + Return`: `−0.1779` vs `0.1417` min gain, CI upper `−0.0461`
  - `Ten + Return-EB`: `−0.1777` vs `0.1417` min gain, CI upper `−0.0457`
- **Overall**: **`decision = offline_advance`** (`base_two_control_decision = offline_advance`).

### Projected-minute accuracy (`Return-EB` → `#744 Return-EB-v3` → `#748 v6_sdv_eb4_lt`)

| Scope | `Return-EB` MAE / RMSE | `#744 Return-EB-v3` MAE / RMSE | `#748 v6_sdv_eb4_lt` MAE / RMSE | `v6 − #744` MAE | `v6 − #744` RMSE |
| --- | ---: | ---: | ---: | ---: | ---: |
| DEV (`2021–23`) | 6.1064 / 8.0302 | 5.6998 / 7.7361 | **5.6904** / **7.7294** | −0.0094 | −0.0067 |
| `2023–24` | 5.7088 / 7.5108 | 5.3423 / **7.2343** | **5.3287** / 7.2384 | −0.0135 | +0.0041 |
| `2024–25` | 5.8433 / 7.7309 | 5.4964 / **7.4396** | **5.4921** / 7.4556 | −0.0044 | +0.0160 |
| **Gold (`2023–25`)** | 5.7759 / 7.6214 | 5.4192 / **7.3374** | **5.4102** / 7.3476 | −0.0090 | +0.0101 |
| **Silver (`2025–26`)** | 5.8803 / 7.7164 | 5.5304 / **7.4046** | **5.5263** / 7.4137 | −0.0041 | +0.0091 |
| **Combined (`2023–26`)** | 5.8107 / 7.6532 | 5.4562 / **7.3599** | **5.4489** / 7.3697 | −0.0073 | +0.0098 |

## Isolated post-seal `#671` closing-spread diagnostic (`diagnostic_only = true`)

| Scope | N (Missing) | **`v6_sdv_eb4_lt`** | `#744` (`v4_744`) | `#671` Close | `v6 − Close` | 95% Week CI | `p` |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| `2023–24` | 1230 (0) | 13.6439 | 13.6578 | 13.5720 | +0.0719 | `[−0.0886, +0.2339]` | 0.3828 |
| `2024–25` | 1225 (0) | 13.5661 | 13.5854 | 13.5089 | +0.0572 | `[−0.0649, +0.1705]` | 0.3506 |
| **Gold (`2023–25`)** | 2455 (0) | 13.6051 | 13.6217 | 13.5405 | +0.0646 | `[−0.0347, +0.1653]` | 0.2060 |
| **Silver (`2025–26`)** | 1225 (0) | 13.9886 | 14.0242 | 13.9218 | +0.0667 | `[−0.0747, +0.2078]` | 0.3688 |
| **Combined (`2023–26`)** | 3680 (0) | 13.7339 | 13.7570 | 13.6686 | +0.0653 | `[−0.0151, +0.1482]` | 0.1162 |

Across `#729 → #740 → #742 → #744 → #748`, the combined gap to `#671` closing spreads narrowed monotonically from `+0.1942` → `+0.1280` (34.1% cut) → `+0.1037` (46.6% cut) → `+0.0884` (54.5% cut) → **`+0.0653` (66.4% cut)**. Every individual scope — including the full 3,680-game combined sample (`p = 0.1162`) — is now not statistically distinguishable from closing spreads at 5%.
