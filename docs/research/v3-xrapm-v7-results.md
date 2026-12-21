# Issue #750 Results — Roster-Events & Injury-Unpadded Return-EB-v5, 70f Audited xSPM, Physical Availability Interactions & Heteroskedastic Calibration (`v3-xRAPM-v7`)

**Decision**: **`offline_advance`** (second consecutive full three-control pass across both Gold and Silver in `#723` history) · **Selected DEV Candidate**: `v7_roster_70f_ctx` · **Tier**: `retrospective_exposed` (`prospective_claim = false`) · **Parent**: [#723](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/723) · **Issue**: [#750](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/750)

## Executive summary

Iteration 6 (`#750`) preserved `#748`'s `2018–2026` SDV-extended pregame availability ledger and 6-season `v3-xRAPM` decay schedule (`day_hl = 700.0`, `season_decay = 0.80`, `XRAPM_MAX_SEASON_AGE = 6`) while introducing four prespecified upgrades: (1) **`Return-EB-v5`** projected minutes using SHA-256-pinned NBA transaction `roster_events.parquet` (departures, external-team arrivals, neutral `SameDayConflict` sentinel taking no roster action) plus listed-absence denominator exclusion (`out_denom_fixed`), arrival unpadding (`arrivals_unpadded`), and competitive-leverage `blowout_scale = 30.0`; (2) **70-feature audited `player_game` `xSPM`** (adding 5 strictly-causal features from 11 SHA-256-pinned `player_game.parquet` files: `xPTS` per FGA plus live-ball turnovers, dead-ball turnovers, shooting fouls drawn, and rim-contest fouls drawn per 100 possessions); (3) **physical availability-context Stage-1 features** (`b2b_lost`, `new_tm_share_diff`, `hca_inj_centered`); and (4) **heteroskedastic injury-uncertainty win-probability calibration (`HetPlatt`)** using `0.5 * tanh(2 * c * z_inj)` variance scaling.

- **Development (`2021–22` & `2022–23`, 2,460 games)**: Both prespecified candidates passed all 12 gates; `v7_roster_70f_ctx` won at **`13.0008`** pooled RMSE (`−0.0085` vs `#748`'s `13.0093`, `[−0.0333, +0.0176]`, `p = 0.4958`; `2021–22 −0.0211`, `2022–23 +0.0051`) and `0.60996` win log loss (`−0.00098`).
- **Locked Stress (`2023–26`, 3,680 games) — Full `offline_advance`**:
  - **Passed all 36 three-control hurdles** (support, ≥1% point gain, weekly 95% CI upper bound `< 0`, win log loss, margin bias, and win bias) against **all three controls** (`Original Ten`, `Ten + Return`, `Ten + Return-EB`) on **both Gold and Silver**.
  - **Combined (`2023–26`, 3,680 games)**: **`13.7312`** RMSE — new `#723` low point (`−0.0027` vs `#748`, `[−0.0180, +0.0140]`, `p = 0.7472`), with statistically significant gains over `#744` (`−0.0257`, `p = 0.0368`), `#742` (`−0.0411`, `p = 0.0416`), `#740` (`−0.0654`, `p = 0.0036`), `#729 Rotation` (`−0.1316`, `p = 0.0004`), `Ten + Return` (`−0.1617`, `p = 0.0000`), `Ten + Return-EB` (`−0.1640`, `p = 0.0000`), and `Original Ten` (`−0.3647`, `p = 0.0000`).
  - **New `#723` lows on win probability & Silver RMSE, with honest `2024–25` / MAE tradeoffs vs `#748`**:
    - `2023–24`: `13.6378` (`−0.0060` vs `#748`), MAE `10.6543` (`−0.0095`), log loss `0.58659` (`−0.00106`), Brier `0.20106` (`−0.00038`).
    - `2024–25`: `13.5800` (`+0.0139` worse than `#748`'s `13.5661`), MAE `10.5918` (`+0.0093`), log loss `0.58413` (`+0.00054`), Brier `0.20018` (`+0.00011`), though still ahead of `#744`, `#742`, `#740`, and `Rotation` on RMSE and MAE.
    - **Gold (`2023–25`, 2,455 games)**: `13.6090` (`+0.0039` vs `#748`, `p = 0.7370`), MAE `10.6231` (`−0.0001`), win log loss **`0.58536`** (`−0.00026`), Brier **`0.20062`** (`−0.00013`).
    - **Silver (`2025–26`, 1,225 games)**: **`13.9730`** (`−0.0156` vs `#748`, `p = 0.1588`; `−0.0512` vs `#744`, `p = 0.0012`), win log loss **`0.57512`** (`−0.00042`), Brier **`0.19627`** (`−0.00011`), MAE `10.9407` (`+0.0093` worse than `#748`'s `10.9314`).
    - **Combined (`2023–26`, 3,680 games)**: win log loss **`0.58195`** (`−0.00031`), Brier **`0.19917`** (`−0.00013`), margin bias **`+0.1521`** (down from `+0.2086`), win bias **`+0.00021`** (down from `+0.00337`), MAE `10.7288` (`+0.0030` vs `#748`'s `10.7258`).
  - **Major projected-minute improvement across every scope (`Return-EB-v5`)**: improved **both MAE and RMSE in all 6 of 6 scopes** (DEV `−0.1968` MAE / `−0.2918` RMSE; Gold `−0.1614 / −0.2419`; Silver `−0.1744 / −0.2400`; Combined `5.2831 / 7.1284`, **`−0.1658` MAE / `−0.2412` RMSE** vs `#748`).
  - **Isolated `#671` closing-spread diagnostic (`13.6686` combined)**: Combined gap narrowed from `#729`'s `+0.1942` → `#740`'s `+0.1280` → `#742`'s `+0.1037` → `#744`'s `+0.0884` → `#748`'s `+0.0653` → **`#750`'s `+0.0626`** (a **67.8%** reduction from `#729`). Every scope remains **not statistically distinguishable from `#671` closing spreads at 5%** — `2023–24` (`+0.0659`, `p = 0.4274`), `2024–25` (`+0.0711`, `p = 0.2706`), Gold (`+0.0685`, `p = 0.1932`), Silver (`+0.0512`, `p = 0.4796`), and Combined (`+0.0626`, `[−0.0180, +0.1461]`, `p = 0.1330`).
- **Caveats & attribution**: Because `Return-EB-v5`, 70f audited `xSPM`, physical availability-context features, and `HetPlatt` were scored together as one prespecified candidate on stress, per-component stress contributions are **Inferred (untested by per-component stress ablation)**; in particular, the net combined margin RMSE gain over `#748` (`−0.0027`, `p = 0.7472`) is within sampling noise, whereas the projected-minute accuracy gains (`−0.2412` RMSE) are large and uniform across all 6 scopes, and probabilistic accuracy (`win_log_loss` and `win_brier`) improved on Gold, Silver, and Combined (with `win_bias` improving on Gold and Combined, while Silver `win_bias` widened from `−0.00437` to `−0.00800`).

## Provenance and audit seals

- **Scored commit**: `bd63bb615605e2cb1790c2a7ef0f0e29e779833b` (cleared pre-score `CLEAR TO SCORE` by independent Claude Opus 5.5 adversarial review on clean worktree; `ruff`, `ruff format --check` across 1,416 files, strict `mypy src` across 367 files, and `pytest` across v7/v6/`#691` test suites clean; zero code edits between lock, stress, and close).
- **Committed aggregate artifacts** (byte-identical to private seals stored privately in the local build staging directory):
  - Development lock (`docs/research/v3-xrapm-v7-dev.json`): `a2dcb2f887a198c0ec036e554505dfa2a236d3ccab08e323c4ef4f8f1c20ab44`
  - Stress decision (`docs/research/v3-xrapm-v7-stress.json`): `f8cc8087e97baf2ee95ee655ab6b387a664babd4ce660049afd94fa931644400`
  - Close diagnostic (`docs/research/v3-xrapm-v7-close.json`): `008cadbd401b713b9a96cb52b790bea98f7e1605060f60475ee9639448aacefc`
- **Private predictions seal**: `9dfa4e063b634ba0c2604c6b43b28245109681ac51d27759479ba107c45ca944` (stored privately in the local build staging directory; independent arithmetic rescore across all 3,680 rows matched every reported RMSE and win log loss value to `0.00e+00`).
- **Pinned `#671` lines parquet**: `322bfd8c37090024a49de1aaf0093e94724795f133e14a33ad5e7d0bfb4467e7` (0 missing games across all 3,680 stress games; `diagnostic_only = true`).
- **Exact prior-iteration reproduction & parity**: `v6_748`, `v4_744`, `v3_742`, `v3_740`, and `Rotation` reproduced `#748`'s `v3-xrapm-v6-dev.json` to `0.00e+00` across `2021–22`, `2022–23`, and pooled DEV; the one-shot stress run (`5m26s`, `4.54 GB` max RSS) passed fail-closed `1e-9` dev-to-stress parity on all 6 models and `1e-12` minute parity on `return_eb_v4_748` and `return_eb_v5`.
- **v7 input & audit coverage (`2014–26` stress)**: loaded `2,355` roster-event players, `307,119` xSPM player-log events across 12 seasons (`2014–25`, joined with 11 audited `player_game` seasons `2014–16`, `2018–25`; `2017–18` absent and carried over with decay as specified), `9,048` SDV injury-report games (`17,892` reported team-games, `2,919` pre-2021 games, `22` T−30 gap backfills), and `Return-EB-v5` interventions (`out_denom_fixed = 96,436`, `arrivals_unpadded = 8,907`, `departures_removed = 1,278`, `arrivals_seeded = 704`, `recovered_player_games = 3,464`).

## Development screen (`2021–22` & `2022–23`, 2,460 games)

| Model | 2021–22 RMSE | 2022–23 RMSE | Pooled RMSE | Pooled MAE | Pooled Log Loss | Pooled Brier | Pooled Margin Bias | Pooled Win Bias | Eligible |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `Rotation + Return` | 13.7732 | 12.5592 | 13.1802 | 10.3836 | 0.61976 | 0.21490 | +0.2225 | +0.00169 | — |
| `#740` (`v3_740`) | 13.6660 | 12.4768 | 13.0849 | 10.3018 | 0.61523 | 0.21315 | +0.2523 | +0.00028 | — |
| `#742` (`v3_742`) | 13.6360 | **12.4687** | 13.0654 | 10.2880 | 0.61391 | 0.21262 | +0.2644 | +0.00073 | — |
| `#744` (`v4_744`) | 13.5491 | 12.4927 | 13.0316 | 10.2547 | 0.61180 | 0.21162 | +0.2453 | −0.00010 | — |
| `#748` (`v6_748`) | 13.5131 | 12.4851 | 13.0093 | 10.2337 | 0.61093 | 0.21129 | +0.2156 | −0.00084 | — |
| `v7_roster_70f` | 13.4995 | 12.4951 | 13.0070 | 10.2356 | 0.61017 | 0.21108 | +0.2122 | −0.00533 | Pass (12/12) |
| **`v7_roster_70f_ctx`** | **13.4921** | 12.4902 | **13.0008** | **10.2299** | **0.60996** | **0.21101** | +0.1619 | −0.00639 | **Selected** |

Pooled development weekly-clustered paired contrasts (10,000 draws, seed 535):
- `v7_roster_70f_ctx − Rotation`: `−0.1793` `[−0.2786, −0.0811]`, `p = 0.0002`
- `v7_roster_70f_ctx − v3_740`: `−0.0841` `[−0.1440, −0.0279]`, `p = 0.0024`
- `v7_roster_70f_ctx − v3_742`: `−0.0646` `[−0.1171, −0.0148]`, `p = 0.0094`
- `v7_roster_70f_ctx − v4_744`: `−0.0308` `[−0.0646, +0.0007]`, `p = 0.0558`
- `v7_roster_70f_ctx − v6_748`: `−0.0085` `[−0.0333, +0.0176]`, `p = 0.4958` (`2021–22`: `−0.0211`, `p = 0.1476`; `2022–23`: `+0.0051`, `p = 0.8412`)
- `v7_roster_70f − v6_748`: `−0.0023` `[−0.0245, +0.0204]`, `p = 0.8408`

## Locked Gold/Silver stress results (`2023–26`, 3,680 games)

### Margin RMSE & target diagnostics

| Scope | Support | **`v7_roster_70f_ctx`** | `#748` (`v6_748`) | `#744` (`v4_744`) | `#742` (`v3_742`) | `#740` (`v3_740`) | `Rotation` | `Ten + Return` | `Ten + Return-EB` | `Original Ten` | Candidate 95% Week CI | MSE − 169 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| `2023–24` | 1198/1230 (97.40%) | **13.6378** | 13.6439 | 13.6578 | 13.6640 | 13.6906 | 13.8091 | 13.8124 | 13.8094 | 14.0051 | `[13.0748, 14.2254]` | +16.990 |
| `2024–25` | 1211/1225 (98.86%) | 13.5800 | **13.5661** | 13.5854 | 13.5911 | 13.6028 | 13.6139 | 13.6960 | 13.7061 | 13.8632 | `[12.7908, 14.3447]` | +15.416 |
| **Gold (`2023–25`)** | 2409/2455 (98.13%) | 13.6090 | **13.6051** | 13.6217 | 13.6276 | 13.6469 | 13.7121 | 13.7544 | 13.7579 | 13.9345 | `[13.1232, 14.0922]` | +16.205 |
| **Silver (`2025–26`)** | 1212/1225 (98.94%) | **13.9730** | 13.9886 | 14.0242 | 14.0578 | 14.0919 | 14.1600 | 14.1665 | 14.1663 | 14.4140 | `[13.4330, 14.5035]` | +26.244 |
| **Combined (`2023–26`)** | 3621/3680 (98.40%) | **13.7312** | 13.7339 | 13.7570 | 13.7723 | 13.7966 | 13.8628 | 13.8930 | 13.8952 | 14.0959 | `[13.3762, 14.1139]` | +19.547 |

### Weekly-clustered paired RMSE contrasts (`v7_roster_70f_ctx − control`, 10,000 draws, seed 535)

| Scope | vs `#748` (`v6_748`) | vs `#744` (`v4_744`) | vs `#742` (`v3_742`) | vs `#740` (`v3_740`) | vs `Rotation` | vs `Ten + Return` | vs `Ten + Return-EB` | vs `Original Ten` |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `2023–24` | `−0.0060` `[−0.0340, +0.0253]`, `p = 0.6912` | `−0.0200` `[−0.0628, +0.0280]`, `p = 0.3946` | `−0.0261` `[−0.0700, +0.0197]`, `p = 0.2666` | `−0.0528` `[−0.1009, +0.0006]`, `p = 0.0530` | `−0.1713` `[−0.2810, −0.0569]`, `p = 0.0034` | `−0.1745` `[−0.2702, −0.0727]`, `p = 0.0010` | `−0.1716` `[−0.2674, −0.0697]`, `p = 0.0014` | `−0.3673` `[−0.5595, −0.1627]`, `p = 0.0000` |
| `2024–25` | `+0.0139` `[−0.0142, +0.0460]`, `p = 0.3800` | `−0.0054` `[−0.0459, +0.0365]`, `p = 0.7948` | `−0.0111` `[−0.0929, +0.0720]`, `p = 0.7962` | `−0.0228` `[−0.1131, +0.0676]`, `p = 0.6362` | `−0.0339` `[−0.1761, +0.1044]`, `p = 0.6482` | `−0.1160` `[−0.2428, +0.0104]`, `p = 0.0734` | `−0.1261` `[−0.2541, +0.0040]`, `p = 0.0578` | `−0.2832` `[−0.4616, −0.1153]`, `p = 0.0004` |
| **Gold** | `+0.0039` `[−0.0163, +0.0258]`, `p = 0.7370` | `−0.0127` `[−0.0421, +0.0184]`, `p = 0.4048` | `−0.0186` `[−0.0656, +0.0283]`, `p = 0.4344` | `−0.0378` `[−0.0891, +0.0138]`, `p = 0.1552` | `−0.1031` `[−0.1926, −0.0151]`, `p = 0.0210` | `−0.1454` `[−0.2245, −0.0640]`, `p = 0.0000` | `−0.1489` `[−0.2287, −0.0663]`, `p = 0.0000` | `−0.3254` `[−0.4570, −0.1934]`, `p = 0.0000` |
| **Silver** | `−0.0156` `[−0.0384, +0.0056]`, `p = 0.1588` | **`−0.0512`** `[−0.0846, −0.0190]`, **`p = 0.0012`** | **`−0.0848`** `[−0.1592, −0.0167]`, **`p = 0.0166`** | **`−0.1189`** `[−0.1947, −0.0439]`, **`p = 0.0020`** | **`−0.1871`** `[−0.3196, −0.0583]`, **`p = 0.0040`** | **`−0.1935`** `[−0.3285, −0.0609]`, **`p = 0.0034`** | **`−0.1933`** `[−0.3284, −0.0606]`, **`p = 0.0032`** | **`−0.4410`** `[−0.6200, −0.2787]`, **`p = 0.0000`** |
| **Combined** | `−0.0027` `[−0.0180, +0.0140]`, `p = 0.7472` | **`−0.0257`** `[−0.0483, −0.0016]`, **`p = 0.0368`** | **`−0.0411`** `[−0.0809, −0.0019]`, **`p = 0.0416`** | **`−0.0654`** `[−0.1082, −0.0207]`, **`p = 0.0036`** | **`−0.1316`** `[−0.2069, −0.0570]`, **`p = 0.0004`** | **`−0.1617`** `[−0.2302, −0.0912]`, **`p = 0.0000`** | **`−0.1640`** `[−0.2334, −0.0930]`, **`p = 0.0000`** | **`−0.3647`** `[−0.4737, −0.2600]`, **`p = 0.0000`** |

### Secondary metrics (Gold, Silver, Combined)

| Scope | Model | MAE | Win Log Loss | Win Brier | Margin Bias | Win Bias |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| **Gold** | **`v7_roster_70f_ctx`** | **10.6231** | **0.58536** | **0.20062** | +0.1008 | +0.00430 |
| **Gold** | `#748` (`v6_748`) | 10.6232 | 0.58562 | 0.20075 | +0.1418 | +0.00724 |
| **Gold** | `#744` (`v4_744`) | 10.6490 | 0.58652 | 0.20116 | +0.1674 | +0.00753 |
| **Gold** | `Rotation` | 10.7183 | 0.58998 | 0.20283 | +0.2011 | +0.01079 |
| **Gold** | `Ten + Return` | 10.7361 | 0.59479 | 0.20477 | +0.0487 | +0.00777 |
| **Silver** | **`v7_roster_70f_ctx`** | 10.9407 | **0.57512** | **0.19627** | +0.2550 | −0.00800 |
| **Silver** | `#748` (`v6_748`) | **10.9314** | 0.57555 | 0.19638 | +0.3425 | −0.00437 |
| **Silver** | `#744` (`v4_744`) | 10.9564 | 0.57773 | 0.19721 | +0.3430 | −0.00504 |
| **Silver** | `Rotation` | 11.0182 | 0.58134 | 0.19829 | +0.4511 | +0.00006 |
| **Silver** | `Ten + Return` | 11.1072 | 0.58466 | 0.19978 | +0.3679 | −0.00029 |
| **Combined** | **`v7_roster_70f_ctx`** | 10.7288 | **0.58195** | **0.19917** | +0.1521 | +0.00021 |
| **Combined** | `#748` (`v6_748`) | **10.7258** | 0.58227 | 0.19930 | +0.2086 | +0.00337 |
| **Combined** | `#744` (`v4_744`) | 10.7513 | 0.58360 | 0.19985 | +0.2258 | +0.00334 |
| **Combined** | `Rotation` | 10.8181 | 0.58711 | 0.20132 | +0.2843 | +0.00722 |
| **Combined** | `Ten + Return` | 10.8596 | 0.59142 | 0.20311 | +0.1549 | +0.00509 |

### Three-control stress gate outcome

- **Gold (`2023–25`)**: **PASS** against all three controls:
  - `Original Ten`: `−0.3254` vs `0.1393` min gain, CI upper `−0.1934`
  - `Ten + Return`: `−0.1454` vs `0.1375` min gain, CI upper `−0.0640`
  - `Ten + Return-EB`: `−0.1489` vs `0.1376` min gain, CI upper `−0.0663`
- **Silver (`2025–26`)**: **PASS** against all three controls:
  - `Original Ten`: `−0.4410` vs `0.1441` min gain, CI upper `−0.2787`
  - `Ten + Return`: `−0.1935` vs `0.1417` min gain, CI upper `−0.0609`
  - `Ten + Return-EB`: `−0.1933` vs `0.1417` min gain, CI upper `−0.0606`
- **Overall**: **`decision = offline_advance`** (`base_two_control_decision = offline_advance`).

### Projected-minute accuracy (`Return-EB` → `#744 Return-EB-v3` → `#748 Return-EB-v4` → `#750 Return-EB-v5`)

| Scope | `Return-EB` MAE / RMSE | `#744 Return-EB-v3` MAE / RMSE | `#748 Return-EB-v4` MAE / RMSE | **`#750 Return-EB-v5` MAE / RMSE** | `v5 − #748` MAE | `v5 − #748` RMSE |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| DEV (`2021–23`) | 6.1064 / 8.0302 | 5.6998 / 7.7361 | 5.6904 / 7.7294 | **5.4935 / 7.4376** | −0.1968 | −0.2918 |
| `2023–24` | 5.7088 / 7.5108 | 5.3423 / 7.2343 | 5.3287 / 7.2384 | **5.1772 / 7.0069** | −0.1515 | −0.2315 |
| `2024–25` | 5.8433 / 7.7309 | 5.4964 / 7.4396 | 5.4921 / 7.4556 | **5.3207 / 7.2036** | −0.1713 | −0.2521 |
| **Gold (`2023–25`)** | 5.7759 / 7.6214 | 5.4192 / 7.3374 | 5.4102 / 7.3476 | **5.2488 / 7.1057** | −0.1614 | −0.2419 |
| **Silver (`2025–26`)** | 5.8803 / 7.7164 | 5.5304 / 7.4046 | 5.5263 / 7.4137 | **5.3518 / 7.1737** | −0.1744 | −0.2400 |
| **Combined (`2023–26`)** | 5.8107 / 7.6532 | 5.4562 / 7.3599 | 5.4489 / 7.3697 | **5.2831 / 7.1284** | −0.1658 | −0.2412 |

## Isolated post-seal `#671` closing-spread diagnostic (`diagnostic_only = true`)

| Scope | N (Missing) | **`v7_roster_70f_ctx`** | `#748` (`v6_748`) | `#671` Close | `v7 − Close` | 95% Week CI | `p` |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| `2023–24` | 1230 (0) | 13.6378 | 13.6439 | 13.5720 | +0.0659 | `[−0.0946, +0.2338]` | 0.4274 |
| `2024–25` | 1225 (0) | 13.5800 | 13.5661 | 13.5089 | +0.0711 | `[−0.0586, +0.1950]` | 0.2706 |
| **Gold (`2023–25`)** | 2455 (0) | 13.6090 | 13.6051 | 13.5405 | +0.0685 | `[−0.0340, +0.1714]` | 0.1932 |
| **Silver (`2025–26`)** | 1225 (0) | 13.9730 | 13.9886 | 13.9218 | +0.0512 | `[−0.0841, +0.1862]` | 0.4796 |
| **Combined (`2023–26`)** | 3680 (0) | 13.7312 | 13.7339 | 13.6686 | +0.0626 | `[−0.0180, +0.1461]` | 0.1330 |

Across `#729 → #740 → #742 → #744 → #748 → #750`, the combined gap to `#671` closing spreads narrowed monotonically from `+0.1942` → `+0.1280` (34.1% cut) → `+0.1037` (46.6% cut) → `+0.0884` (54.5% cut) → `+0.0653` (66.4% cut) → **`+0.0626` (67.8% cut)**. On Silver (`2025–26`), `v7_roster_70f_ctx` sits `+0.0512` from closing spreads (`p = 0.4796`).
