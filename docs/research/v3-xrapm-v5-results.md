# Issue #746 Results — Age-Adaptive Prime-Horizon `v3-xRAPM-v5` & Competitive-Leverage `Return-EB-v4` Minutes

**Decision**: `retain` (incumbent `#744` `v4_fambal_od` retained at `13.7570` combined RMSE) · **Selected DEV Candidate**: `v5_fambal60_age` · **Tier**: `retrospective_exposed` (`prospective_claim = false`) · **Parent**: [#723](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/723) · **Issue**: [#746](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/746)

## Executive summary

Iteration 4 (`#746`) tested two zero-new-data refinements on top of `#744`: blowout-deweighted `Return-EB-v4` projected minutes (`1 / (1 + (|margin| / 16.0)^2)`) and uncapped slow prime-horizon age-adaptive `v3-xRAPM-v5` (`day_hl = 3200.0`, `season_decay = 0.97`, `max_season_age = None`, `prime_mult = 0.25` for ages `23.5–31.0`). On strictly-development (`2021–22` & `2022–23`, 2,460 games), `v5_fambal60_age` passed all 11 prespecified gates and improved pooled RMSE by `−0.0172` (`13.0143` vs `#744`'s `13.0316`) and win log loss by `−0.00176` (`0.61004` vs `0.61180`).

On locked Gold/Silver stress (`2023–26`, 3,680 games), **the result was an instructive negative (`decision = retain`)**:
- **Gold (`2023–25`, 2,455 games)**: `v5_fambal60_age` essentially tied `#744` (`13.6213` vs `13.6217`, `Δ = −0.0004`, `p = 0.9942`), posting marginally lower Gold MAE (`10.6444` vs `10.6490`), win log loss (`0.58645` vs `0.58652`), Brier (`0.20108` vs `0.20116`), and `2024–25` RMSE (`13.5823` vs `13.5854`). Gold still missed the 1% practical-gain hurdle against `Ten + Return` by `0.0044` (`−0.1331` vs `0.1375`) and against `Ten + Return-EB` by `0.0010` (`−0.1366` vs `0.1376`).
- **Silver (`2025–26`, 1,225 games)**: `v5_fambal60_age` **regressed significantly** against `#744` (`14.0822` vs `14.0242`, `Δ = +0.0581`, 95% CI `[+0.0119, +0.1028]`, `p = 0.0134`; win log loss `0.58125` vs `0.57773`), failing both the practical-gain and weekly-CI hurdles against `Ten + Return` and `Ten + Return-EB` (which `#744` had cleared).
- **Combined (`2023–26`, 3,680 games)**: **`13.7765`** vs `#744`'s **`13.7570`** (`+0.0195`, 95% CI `[−0.0065, +0.0444]`, `p = 0.1372`). Against `#671` closing spreads (`13.6686`), the combined gap widened from `#744`'s `+0.0884` back to `+0.1078` (`p = 0.0140`).
- **Minutes & inferred attribution**: `Return-EB-v4` blowout deweighting improved projected-minute MAE in every scope (combined `5.4562 → 5.4466`, `−0.0096` min; `2023–24` `−0.0202` min), while its minute RMSE worsened slightly in 5 of 6 scopes (combined `7.3599 → 7.3701`, `+0.0102` min; only `2023–24` improved at `−0.0017` min). **Inferred (untested by stress ablation)**: because neither `Return-EB-v4` nor `v3-xRAPM-v5` was scored standalone on stress, the Silver regression is hypothesized to stem from fitting the uncapped multi-year horizon (`day_hl = 3200`, `season_decay = 0.97`, `max_season_age = None`, `prime_mult = 0.25`) and the `40/60` consensus weight shift on a 2-season DEV window — by `2025–26`, the uncapped horizon spans 12 NBA seasons (`2014–2025`), potentially allowing stale prime-era possessions under 4× weaker shrinkage to dampen responsiveness to `2025–26` role changes.

**Incumbent preserved**: `#744` (`v4_fambal_od`, `13.7570` combined RMSE, `+0.0884` vs Vegas close) remains the active `#723` benchmark.

## Provenance and audit seals

- **Scored commit**: `fe3a5139652c0f19d100a28189ce20e02df68575` (cleared pre-score `CLEAR TO SCORE` by independent Claude Opus 5.5 adversarial review on clean worktree; zero code edits between lock, stress, and close).
- **Committed aggregate artifacts** (byte-identical to private seals stored privately in the local build staging directory):
  - Development lock (`docs/research/v3-xrapm-v5-dev.json`): `37cb3d238a4132cb6e0a24ee1673a2ae270a3690788601903d6ddafa592d5131`
  - Stress decision (`docs/research/v3-xrapm-v5-stress.json`): `14816a83ad353027f49fec27de0c80b9ae1722c0f4d64b83eea2d6555c7f1918`
  - Close diagnostic (`docs/research/v3-xrapm-v5-close.json`): `cee3e6b7c0d51e56e1325bb96908cb02a24b0a49aaab92b8f61a449d4868a317`
- **Private predictions seal**: `3fba3511f13016504523b5cd3a96f30ae94128cb5d795fd181b012de33fae8cf` (stored privately in the local build staging directory; independent arithmetic rescore across 3,680 rows matched all reported RMSE and win log loss values to `0.00e+00`).
- **Pinned `#671` lines parquet**: `322bfd8c37090024a49de1aaf0093e94724795f133e14a33ad5e7d0bfb4467e7` (0 missing games across all 3,680 stress games; `diagnostic_only = true`).
- **Exact prior-iteration reproduction & parity**: `v4_744`, `v3_742`, `v3_740`, and `Rotation` reproduced `#744`'s `v3-xrapm-v4-dev.json` to `0.00e+00` across `2021–22`, `2022–23`, and pooled DEV; the one-shot stress run passed fail-closed `1e-9` dev-to-stress parity on all 5 models and `1e-12` minute parity on `Return-EB-v3` and `Return-EB-v4`.

## Development screen (`2021–22` & `2022–23`, 2,460 games)

| Model | 2021–22 RMSE | 2022–23 RMSE | Pooled RMSE | Pooled MAE | Pooled Log Loss | Pooled Brier | Pooled Margin Bias | Pooled Win Bias | Eligible |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `Rotation + Return` | 13.7732 | 12.5592 | 13.1802 | 10.3836 | 0.61976 | 0.21490 | +0.2225 | +0.00169 | — |
| `#740` (`v3_740`) | 13.6660 | 12.4768 | 13.0849 | 10.3018 | 0.61523 | 0.21315 | +0.2523 | +0.00028 | — |
| `#742` (`v3_742`) | 13.6360 | 12.4687 | 13.0654 | 10.2880 | 0.61391 | 0.21262 | +0.2644 | +0.00073 | — |
| `#744` (`v4_744`) | 13.5491 | 12.4927 | 13.0316 | 10.2547 | 0.61180 | 0.21162 | +0.2453 | −0.00010 | — |
| `v5_fambal50_age` | 13.5235 | 12.4876 | 13.0159 | 10.2433 | 0.61031 | 0.21110 | +0.2331 | −0.00063 | Pass (11/11) |
| **`v5_fambal60_age`** | **13.5142** | 12.4945 | **13.0143** | 10.2444 | **0.61004** | **0.21099** | +0.2319 | −0.00064 | **Selected** |

Pooled development weekly-clustered paired contrasts (10,000 draws, seed 535):
- `v5_fambal60_age − Rotation`: `−0.1658` `[−0.2639, −0.0679]`, `p = 0.0012`
- `v5_fambal60_age − v3_740`: `−0.0706` `[−0.1268, −0.0139]`, `p = 0.0178`
- `v5_fambal60_age − v3_742`: `−0.0511` `[−0.0980, −0.0039]`, `p = 0.0360`
- `v5_fambal60_age − v4_744`: `−0.0172` `[−0.0457, +0.0121]`, `p = 0.2476`
- `v5_fambal50_age − v4_744`: `−0.0157` `[−0.0388, +0.0080]`, `p = 0.1940`

## Locked Gold/Silver stress results (`2023–26`, 3,680 games)

### Margin RMSE & target diagnostics

| Scope | Support | `v5_fambal60_age` | `#744` (`v4_744`) | `#742` (`v3_742`) | `#740` (`v3_740`) | `Rotation` | `Ten + Return` | `Ten + Return-EB` | `Original Ten` | Candidate 95% Week CI | MSE − 169 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| `2023–24` | 1198/1230 (97.40%) | 13.6601 | **13.6578** | 13.6640 | 13.6906 | 13.8091 | 13.8124 | 13.8094 | 14.0051 | `[13.0852, 14.2620]` | +17.599 |
| `2024–25` | 1211/1225 (98.86%) | **13.5823** | 13.5854 | 13.5911 | 13.6028 | 13.6139 | 13.6960 | 13.7061 | 13.8632 | `[12.7870, 14.3507]` | +15.478 |
| **Gold (`2023–25`)** | 2409/2455 (98.13%) | **13.6213** | 13.6217 | 13.6276 | 13.6469 | 13.7121 | 13.7544 | 13.7579 | 13.9345 | `[13.1291, 14.1085]` | +16.541 |
| **Silver (`2025–26`)** | 1212/1225 (98.94%) | 14.0822 | **14.0242** | 14.0578 | 14.0919 | 14.1600 | 14.1665 | 14.1663 | 14.4140 | `[13.5327, 14.6230]` | +29.309 |
| **Combined (`2023–26`)** | 3621/3680 (98.40%) | 13.7765 | **13.7570** | 13.7723 | 13.7966 | 13.8628 | 13.8930 | 13.8952 | 14.0959 | `[13.4134, 14.1653]` | +20.791 |

### Weekly-clustered paired RMSE contrasts (`v5_fambal60_age − control`, 10,000 draws, seed 535)

| Scope | vs `#744` (`v4_744`) | vs `#742` (`v3_742`) | vs `#740` (`v3_740`) | vs `Rotation` | vs `Ten + Return` | vs `Ten + Return-EB` | vs `Original Ten` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `2023–24` | `+0.0024` `[−0.0385, +0.0363]`, `p = 0.8756` | `−0.0038` `[−0.0707, +0.0619]`, `p = 0.8990` | `−0.0305` `[−0.1024, +0.0416]`, `p = 0.3940` | `−0.1490` `[−0.2778, −0.0211]`, `p = 0.0216` | `−0.1522` `[−0.2585, −0.0447]`, `p = 0.0056` | `−0.1492` `[−0.2546, −0.0423]`, `p = 0.0072` | `−0.3450` `[−0.5483, −0.1357]`, `p = 0.0006` |
| `2024–25` | `−0.0031` `[−0.0515, +0.0423]`, `p = 0.9062` | `−0.0088` `[−0.0981, +0.0762]`, `p = 0.8550` | `−0.0205` `[−0.1140, +0.0697]`, `p = 0.6694` | `−0.0316` `[−0.1724, +0.1042]`, `p = 0.6728` | `−0.1138` `[−0.2464, +0.0231]`, `p = 0.1022` | `−0.1238` `[−0.2605, +0.0169]`, `p = 0.0854` | `−0.2809` `[−0.4892, −0.0983]`, `p = 0.0016` |
| **Gold** | `−0.0004` `[−0.0309, +0.0279]`, `p = 0.9942` | `−0.0063` `[−0.0622, +0.0471]`, `p = 0.8156` | `−0.0255` `[−0.0837, +0.0312]`, `p = 0.3808` | `−0.0907` `[−0.1840, +0.0012]`, `p = 0.0518` | `−0.1331` `[−0.2181, −0.0471]`, `p = 0.0016` | `−0.1366` `[−0.2233, −0.0490]`, `p = 0.0014` | `−0.3131` `[−0.4582, −0.1739]`, `p = 0.0000` |
| **Silver** | **`+0.0581`** `[+0.0119, +0.1028]`, `p = 0.0134` | `+0.0245` `[−0.0615, +0.1033]`, `p = 0.5540` | `−0.0097` `[−0.1024, +0.0795]`, `p = 0.8312` | `−0.0778` `[−0.2063, +0.0499]`, `p = 0.2368` | `−0.0843` `[−0.2329, +0.0560]`, `p = 0.2500` | `−0.0841` `[−0.2332, +0.0564]`, `p = 0.2518` | `−0.3318` `[−0.5040, −0.1731]`, `p = 0.0000` |
| **Combined** | `+0.0195` `[−0.0065, +0.0444]`, `p = 0.1372` | `+0.0042` `[−0.0423, +0.0491]`, `p = 0.8446` | `−0.0201` `[−0.0699, +0.0291]`, `p = 0.4244` | `−0.0863` `[−0.1634, −0.0117]`, `p = 0.0236` | `−0.1165` `[−0.1909, −0.0414]`, `p = 0.0024` | `−0.1187` `[−0.1943, −0.0429]`, `p = 0.0024` | `−0.3194` `[−0.4333, −0.2127]`, `p = 0.0000` |

### Secondary metrics (Gold, Silver, Combined)

| Scope | Model | MAE | Win Log Loss | Win Brier | Margin Bias | Win Bias |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| **Gold** | `v5_fambal60_age` | **10.6444** | **0.58645** | **0.20108** | +0.1731 | +0.00796 |
| **Gold** | `#744` (`v4_744`) | 10.6490 | 0.58652 | 0.20116 | +0.1674 | +0.00753 |
| **Gold** | `Rotation` | 10.7183 | 0.58998 | 0.20283 | +0.2011 | +0.01079 |
| **Gold** | `Ten + Return` | 10.7361 | 0.59479 | 0.20477 | +0.0487 | +0.00777 |
| **Silver** | `v5_fambal60_age` | 11.0094 | 0.58125 | 0.19875 | +0.3603 | −0.00426 |
| **Silver** | `#744` (`v4_744`) | **10.9564** | **0.57773** | **0.19721** | +0.3430 | −0.00504 |
| **Silver** | `Rotation` | 11.0182 | 0.58134 | 0.19829 | +0.4511 | +0.00006 |
| **Silver** | `Ten + Return` | 11.1072 | 0.58466 | 0.19978 | +0.3679 | −0.00029 |
| **Combined** | `v5_fambal60_age` | 10.7659 | 0.58472 | 0.20031 | +0.2354 | +0.00389 |
| **Combined** | `#744` (`v4_744`) | **10.7513** | **0.58360** | **0.19985** | +0.2258 | +0.00334 |
| **Combined** | `Rotation` | 10.8181 | 0.58711 | 0.20132 | +0.2843 | +0.00722 |
| **Combined** | `Ten + Return` | 10.8596 | 0.59142 | 0.20311 | +0.1549 | +0.00509 |

### Three-control stress gate outcome

- **Gold**: passed all 6 hurdles against `Original Ten` (`−0.3131`); failed only the 1% practical-gain hurdle against `Ten + Return` (`−0.1331` vs `0.1375`, shortfall `0.0044`) and `Ten + Return-EB` (`−0.1366` vs `0.1376`, shortfall `0.0010`), passing support, weekly CI, log loss, and both biases.
- **Silver**: passed all 6 hurdles against `Original Ten` (`−0.3318`); failed both practical gain and weekly CI against `Ten + Return` (`−0.0843`, CI upper `+0.0560`) and `Ten + Return-EB` (`−0.0841`, CI upper `+0.0564`).
- **Overall**: `decision = retain` (`base_two_control_decision = retain`).

### Projected-minute accuracy (`Return-EB` → `Return-EB-v3` → `Return-EB-v4`)

| Scope | `Return-EB` MAE / RMSE | `Return-EB-v3` MAE / RMSE | `Return-EB-v4` MAE / RMSE | `v4 − v3` MAE | `v4 − v3` RMSE |
| --- | ---: | ---: | ---: | ---: | ---: |
| DEV (`2021–23`) | 6.1064 / 8.0302 | 5.6998 / 7.7361 | **5.6964** / 7.7478 | −0.0034 | +0.0117 |
| `2023–24` | 5.7088 / 7.5108 | 5.3423 / 7.2343 | **5.3220** / **7.2326** | −0.0202 | −0.0017 |
| `2024–25` | 5.8433 / 7.7309 | 5.4964 / 7.4396 | **5.4894** / 7.4557 | −0.0070 | +0.0161 |
| **Gold (`2023–25`)** | 5.7759 / 7.6214 | 5.4192 / 7.3374 | **5.4055** / 7.3448 | −0.0136 | +0.0073 |
| **Silver (`2025–26`)** | 5.8803 / 7.7164 | 5.5304 / 7.4046 | **5.5290** / 7.4206 | −0.0014 | +0.0160 |
| **Combined (`2023–26`)** | 5.8107 / 7.6532 | 5.4562 / 7.3599 | **5.4466** / 7.3701 | −0.0096 | +0.0102 |

## Isolated post-seal `#671` closing-spread diagnostic (`diagnostic_only = true`)

| Scope | N (Missing) | `v5_fambal60_age` | `#744` (`v4_744`) | `#671` Close | `v5 − Close` | 95% Week CI | `p` |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| `2023–24` | 1230 (0) | 13.6601 | 13.6578 | 13.5720 | +0.0882 | `[−0.0758, +0.2473]` | 0.2860 |
| `2024–25` | 1225 (0) | 13.5823 | 13.5854 | 13.5089 | +0.0734 | `[−0.0680, +0.1962]` | 0.2874 |
| **Gold (`2023–25`)** | 2455 (0) | 13.6213 | 13.6217 | 13.5405 | +0.0808 | `[−0.0244, +0.1836]` | 0.1320 |
| **Silver (`2025–26`)** | 1225 (0) | 14.0822 | 14.0242 | 13.9218 | +0.1604 | `[+0.0185, +0.3062]` | 0.0246 |
| **Combined (`2023–26`)** | 3680 (0) | 13.7765 | 13.7570 | 13.6686 | +0.1078 | `[+0.0233, +0.1904]` | 0.0140 |

Gold (`+0.0808`, `p = 0.1320`), `2023–24` (`+0.0882`, `p = 0.2860`), and `2024–25` (`+0.0734`, `p = 0.2874`) are not statistically distinguishable from `#671` closing spreads at 5%, whereas Silver (`+0.1604`, `p = 0.0246`) and Combined (`+0.1078`, `p = 0.0140`) are significantly worse than closing spreads.

## Key lesson for Iteration 5

**Inferred**: across `#729 → #740 → #742 → #744`, our observed Gold + Silver gains (`13.8628 → 13.7966 → 13.7723 → 13.7570`, cutting the combined Vegas gap by 54.5%) coincided with iterations that introduced new causal data or structural features, whereas `#746` introduced no new datasets, relaxed multi-year decay/shrinkage (`day_hl = 3200`, `season_decay = 0.97`, uncapped 12-season horizon, `prime_mult = 0.25`), and shifted consensus weights to `40/60` on a 2-season DEV window — gaining `−0.0172` on DEV, essentially tying on Gold (`−0.0004`), and regressing `+0.0581` (`p = 0.0134`) on Silver. For Iteration 5, rather than aggressively tuning decay/shrinkage hyperparameters on a 2-season DEV window, we prioritize **new pregame information** on top of `#744`'s baseline (e.g., separate Offense/Defense M11 consensus calibration, external `2019–2021` injury reports and `action_type` shot quality, coach/rest/schedule context, and pregame referee crew assignments), and would evaluate `Return-EB-v4` blowout deweighting separately given its mixed minute profile (lower MAE in all 6 scopes, higher RMSE in 5 of 6).
