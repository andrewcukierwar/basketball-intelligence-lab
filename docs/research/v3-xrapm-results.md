# Dual-target `v3-xRAPM` and drift-proof equal-weight consensus (#742)

**December 19, 2026 · Experimental (`retrospective_exposed`) · [#742](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/742) (Parent [#723](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/723))**

**Formal gate decision: `retain` (missed only the strict 1% practical-gain hurdle against `Ten + Return` and `Ten + Return-EB`; cleared every statistical, calibration, support, and bias hurdle on both Gold and Silver). Best offline benchmark to date: `13.772` combined RMSE across 3,680 exposed stress games (`+0.087` vs Vegas closing spreads on Gold, `p = 0.0886`, not statistically distinguishable from close across 2,455 games).**

The frozen development winner (`equal8_xrapm`, selected strictly on 2021–22 & 2022–23 at `13.065` pooled dev RMSE — equal-weight `Core6 + v3_xrapm_luck + v3_xrapm_actual`, `w684 = 0.0`, decayed slope calibration `slope_hl_days = 250.0`, zero hand-tuned arm weights) improved point RMSE over **every** prior model in **every** stress season (`2023–24`, `2024–25`, and `2025–26`) and outperformed `#740`, `#729 Rotation + Return`, `Ten + Return`, `Ten + Return-EB`, and `Original Ten` on combined RMSE, MAE, win log loss, and Brier score (note that single-season RMSE contrasts vs `#740` in `2024–25` [`−0.012`, `p = 0.319`] and vs `Rotation + Return` in `2024–25` [`−0.023`, `p = 0.705`] and Silver [`−0.102`, `p = 0.115`] are not individually statistically significant, and `2024–25` win log loss [`0.58497` vs `0.58437` / `0.58367`] and Brier [`0.20097` vs `0.20065` / `0.20013`] are slightly worse than `#740` and `Rotation + Return`):

- **−0.024 RMSE vs `#740` (`core6_eb_lc`)** (`13.797 → 13.772`, weekly 95% `[-0.038, -0.011]`, `p = 0.0008`), including **−0.019 on Gold** (`p = 0.0140`) and **−0.034 on Silver** (`[-0.059, -0.010]`, `p = 0.0062`).
- **−0.090 RMSE vs `#729 Rotation + Return`** (`13.863 → 13.772`, weekly 95% `[-0.157, -0.025]`, `p = 0.0060`; combined win log loss `0.58711 → 0.58395`, Brier `0.20132 → 0.20009`).
- **−0.121 RMSE vs `Ten + Return`** (`13.893 → 13.772`, weekly 95% `[-0.172, -0.067]`, `p = 0.0002`; combined win log loss `−0.00747`, Gold win log loss `−0.00843`, Silver win log loss `−0.00555`; negative weekly 95% upper bound on **both** Gold `[-0.191, -0.061]`, `p = 0.0002`, and Silver `[-0.205, -0.015]`, `p = 0.0208`).
- **−0.123 RMSE vs `Ten + Return-EB` (`matched`)** (`13.895 → 13.772`, weekly 95% `[-0.176, -0.068]`, `p < 0.0001`; negative weekly 95% upper bound on **both** Gold `[-0.197, -0.064]`, `p = 0.0002`, and Silver `[-0.206, -0.015]`, `p = 0.0210`).
- **−0.324 RMSE vs `Original Ten`** (`14.096 → 13.772`, weekly 95% `[-0.428, -0.227]`, `p < 0.0001`; passes all 6 hurdles on both Gold and Silver).
- **Gap to `#671` closing spread cut from `+0.194` (`#729`) and `+0.128` (`#740`) to `+0.104`** combined (`+0.087` on Gold, `p = 0.0886` NS; `+0.136` on Silver, `p = 0.0372`).

Under the predeclared [protocol](v3-xrapm-protocol.md), the formal three-control decision remains `retain`: `equal8_xrapm` passed **every** hurdle on `Original Ten` and passed `support`, `margin_bias`, `win_bias`, `log_loss`, and `paired_week_interval` (`ci_high < 0`) on **both** Gold and Silver against `Ten + Return` and `Ten + Return-EB`, missing **only** the `1%` practical-gain threshold (`−0.127` / `−0.130` vs `0.138` required on Gold; `−0.109` / `−0.109` vs `0.142` required on Silver). No prospective claim is made (`tier = retrospective_exposed`, `prospective_claim = false`); all seasons here were previously inspected in M11/#686/#729/#740 and certain `xSPM` inputs (`draft`, `pre-nba`, `synergy`, `matchups-v2`) are historical tables verified by SHA-256 rather than independently notarized pre-tip logs. Nothing here modifies `#44`, `#170`, `#544`, `#680`, or any live job.

## Protocol lock and reproducibility

- **Reviewed clean commit**: `39554c577c68ec2fe5896bd494ec045e54885770` (cleared by independent Claude Opus 5.5 adversarial pre-score review at `76e0752`, then updated for the `#691` `numpy.linalg.cholesky` + `solve_triangular` guard with byte-identical `predictions.json` SHA-256 `6ca4ac80…`).
- **Development lock**: [v3-xrapm-dev.json](v3-xrapm-dev.json) (`SHA-256: 4873ccc2ad759464d590bfaf8b72b06573ec57019c3609a505e693f2a6d1f7cc`). Selected `equal8_xrapm` (`13.065` pooled dev RMSE: `13.636` in 2021–22, `12.469` in 2022–23; `−0.020` vs `#740` `13.085`, `[-0.035, -0.003]`, `p = 0.0222`; `−0.115` vs `Rotation + Return` `13.180`, `[-0.194, -0.035]`, `p = 0.0052`). The second prespecified candidate `fambal_xrapm_hca` scored `13.056` pooled (`13.607` in 2021–22) but missed the per-season 2022–23 gate against `#740` (`12.480` vs `12.477`, `+0.003`), so the selection rule deterministically chose `equal8_xrapm`.
- **Stress lock**: [v3-xrapm-stress.json](v3-xrapm-stress.json) (`decision SHA-256: 22a3fcc6c02a5b2ed6b36898b502aaa62230336bcc83b5584b4832d86b939981`, private `predictions.json SHA-256: 6ca4ac80970090cc0531af7616fc561532ce690997daa6171dcc1e97483b990c` stored privately in the local build staging directory).
- **Parity & authentication**: exact development parity within `1e-9` across all 2,460 development games after extending history through 2025–26, exact `#536` ten-arm replay parity, and fail-closed SHA-256 verification on every input (`#684`, `#669` ledger, `#536` fixture, `panel-cache-v2` manifest `7516c95e…` and per-season `.npz` files, 15 `shotdetail` archives, 14 `team_game_logs`, 14 `player_game_logs`, 14 `matchups-v2-reviewed` parquets, 30 `nba-draft-2026-12-07` parquets, `player-age-v2`, `pre-nba-674`, and `synergy-673`). Independent arithmetic rescore of private `predictions.json` reproduced every RMSE to `1e-12` and every win log loss to `1e-9`.

## Final home margin including overtime

Identical `#536` oriented keys: 1,230 (`2023–24`), 1,225 (`2024–25`), 2,455 (Gold), 1,225 (Silver `2025–26`), and 3,680 (Combined).

| Model | 2023–24 | 2024–25 | Gold | Silver | Combined |
| --- | ---: | ---: | ---: | ---: | ---: |
| **#742 `equal8_xrapm`** | **13.664** | **13.591** | **13.628** | **14.058** | **13.772** |
| #740 `core6_eb_lc` | 13.691 | 13.603 | 13.647 | 14.092 | 13.797 |
| #729 Rotation + Return | 13.809 | 13.614 | 13.712 | 14.160 | 13.863 |
| Ten + Return | 13.812 | 13.696 | 13.754 | 14.166 | 13.893 |
| Ten + Return-EB (`matched`) | 13.809 | 13.706 | 13.758 | 14.166 | 13.895 |
| Original Ten | 14.005 | 13.863 | 13.934 | 14.414 | 14.096 |
| Original B | 14.020 | 13.849 | 13.935 | 14.490 | 14.122 |

Giving our new strictly-causal `v3-xRAPM` dual-target player model only `25%` weight (`2/8` equal-weight consensus alongside M11's `Core6`, completely dropping `#684`'s `15%` blend) delivered a larger RMSE reduction out-of-sample on stress (`−0.0243` combined, `−0.0341` on Silver) than on development (`−0.0195`).

## Decision contrasts and absolute target

Signed differences are `equal8_xrapm` minus reference. 10,000 paired Monday-week resamples with seed 535.

| Sample | Reference | Δ RMSE | Weekly 95% | Two-sided p |
| --- | --- | ---: | ---: | ---: |
| 2023–24 | Original Ten | −0.341 | −0.525, −0.145 | 0.0006 |
| 2023–24 | Ten + Return | −0.148 | −0.242, −0.052 | 0.0026 |
| 2023–24 | Ten + Return-EB | −0.145 | −0.239, −0.048 | 0.0038 |
| 2023–24 | Rotation + Return | −0.145 | −0.247, −0.045 | 0.0044 |
| 2023–24 | #740 `core6_eb_lc` | −0.027 | −0.049, −0.005 | 0.0134 |
| 2024–25 | Original Ten | −0.272 | −0.468, −0.107 | 0.0002 |
| 2024–25 | Ten + Return | −0.105 | −0.189, −0.019 | 0.0198 |
| 2024–25 | Ten + Return-EB | −0.115 | −0.207, −0.024 | 0.0150 |
| 2024–25 | Rotation + Return | −0.023 | −0.130, +0.084 | 0.7046 |
| 2024–25 | #740 `core6_eb_lc` | −0.012 | −0.034, +0.012 | 0.3190 |
| **Gold** | **Original Ten** | **−0.307** | **−0.439, −0.178** | **<0.0001** |
| **Gold** | **Ten + Return** | **−0.127** | **−0.191, −0.061** | **0.0002** |
| **Gold** | **Ten + Return-EB** | **−0.130** | **−0.197, −0.064** | **0.0002** |
| **Gold** | **Rotation + Return** | **−0.084** | **−0.160, −0.009** | **0.0278** |
| **Gold** | **#740 `core6_eb_lc`** | **−0.019** | **−0.035, −0.004** | **0.0140** |
| **Silver** | **Original Ten** | **−0.356** | **−0.503, −0.221** | **<0.0001** |
| **Silver** | **Ten + Return** | **−0.109** | **−0.205, −0.015** | **0.0208** |
| **Silver** | **Ten + Return-EB** | **−0.109** | **−0.206, −0.015** | **0.0210** |
| **Silver** | **Rotation + Return** | **−0.102** | **−0.225, +0.025** | **0.1146** |
| **Silver** | **#740 `core6_eb_lc`** | **−0.034** | **−0.059, −0.010** | **0.0062** |
| **Combined** | **Original Ten** | **−0.324** | **−0.428, −0.227** | **<0.0001** |
| **Combined** | **Ten + Return** | **−0.121** | **−0.172, −0.067** | **0.0002** |
| **Combined** | **Ten + Return-EB** | **−0.123** | **−0.176, −0.068** | **<0.0001** |
| **Combined** | **Rotation + Return** | **−0.090** | **−0.157, −0.025** | **0.0060** |
| **Combined** | **#740 `core6_eb_lc`** | **−0.024** | **−0.038, −0.011** | **0.0008** |

| Sample | Weeks | Both supported | RMSE | Absolute weekly 95% | MSE − 169 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2023–24 | 25 | 1,198 / 1,230 | 13.664 | 13.096, 14.248 | +17.704 |
| 2024–25 | 25 | 1,211 / 1,225 | 13.591 | 12.833, 14.324 | +15.717 |
| Gold | 50 | 2,409 / 2,455 (98.1%) | 13.628 | 13.157, 14.099 | +16.713 |
| Silver | 25 | 1,212 / 1,225 (98.9%) | 14.058 | 13.523, 14.580 | +28.621 |
| Combined | 75 | 3,621 / 3,680 (98.4%) | 13.772 | 13.421, 14.146 | +20.677 |

## Calibration and win probability

| Sample | Model | MAE | Margin bias | Win bias | Win log loss | Brier |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Gold | **#742 `equal8_xrapm`** | **10.652** | +0.166 | +0.0075 | **0.58636** | **0.20132** |
| Gold | #740 `core6_eb_lc` | 10.665 | +0.171 | +0.0079 | 0.58655 | 0.20142 |
| Gold | Rotation + Return | 10.718 | +0.201 | +0.0108 | 0.58998 | 0.20283 |
| Gold | Ten + Return | 10.736 | +0.049 | +0.0078 | 0.59479 | 0.20477 |
| Gold | Original Ten | 10.879 | +0.066 | +0.0080 | 0.60163 | 0.20763 |
| Silver | **#742 `equal8_xrapm`** | **10.996** | +0.389 | −0.0034 | **0.57911** | **0.19763** |
| Silver | #740 `core6_eb_lc` | 11.018 | +0.397 | −0.0029 | 0.58087 | 0.19832 |
| Silver | Rotation + Return | 11.018 | +0.451 | +0.0001 | 0.58134 | 0.19829 |
| Silver | Ten + Return | 11.107 | +0.368 | −0.0003 | 0.58466 | 0.19978 |
| Silver | Original Ten | 11.257 | +0.342 | −0.0013 | 0.59285 | 0.20326 |
| Combined | **#742 `equal8_xrapm`** | **10.767** | +0.240 | +0.0039 | **0.58395** | **0.20009** |
| Combined | #740 `core6_eb_lc` | 10.783 | +0.246 | +0.0043 | 0.58466 | 0.20039 |
| Combined | Rotation + Return | 10.818 | +0.284 | +0.0072 | 0.58711 | 0.20132 |
| Combined | Ten + Return | 10.860 | +0.155 | +0.0051 | 0.59142 | 0.20311 |
| Combined | Original Ten | 11.005 | +0.158 | +0.0049 | 0.59871 | 0.20618 |

## Isolated post-decision closing-spread diagnostic

Run strictly after `decision.json` and `predictions.json` were sealed and hashed, verifying `#671` `lines.parquet` SHA-256 (`322bfd8c…`, [v3-xrapm-close.json](v3-xrapm-close.json), `SHA-256: 6db1a69281092663d972799c307e6f61c616c71b6b8a421b2d28d735c62fa1dd`). Closing lines never inform training, calibration, tuning, or selection.

| Sample | Matched | Missing | #742 `equal8_xrapm` | Closing RMSE | Δ vs Close | Weekly 95% | Two-sided p |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2023–24 | 1,230 | 0 | 13.664 | 13.572 | +0.092 | −0.071, +0.263 | 0.2762 |
| 2024–25 | 1,225 | 0 | 13.591 | 13.509 | +0.082 | −0.033, +0.192 | 0.1614 |
| **Gold** | **2,455** | **0** | **13.628** | **13.541** | **+0.087** | **−0.012, +0.188** | **0.0886** |
| **Silver** | **1,225** | **0** | **14.058** | **13.922** | **+0.136** | **+0.006, +0.270** | **0.0372** |
| **Combined** | **3,680** | **0** | **13.772** | **13.669** | **+0.104** | **+0.024, +0.186** | **0.0110** |

Across all 2,455 Gold games (`2023–25`), `#742` is within `+0.087` RMSE of Vegas closing spreads (`p = 0.0886`, 95% CI crossing zero at `−0.012`), cutting the combined gap to close by 46% relative to `#729` (`+0.194 → +0.104`). Pushing past closing spreads (`< 13.669`) and clearing the `1%` practical-gain hurdle (`>= 0.142` vs `Ten + Return`) requires: (1) upgrading `v3-xRAPM` itself with properly unit-scaled full `matchups-v2` columns, defender-distance tracking (`ptshot-673`), non-linear `xSPM` priors, and full warm-start history replacing `#684` everywhere (including inside `LC xORTG`); (2) de-duplicated family weighting without the 2022 HCA-trend penalty; and (3) integrating `Return-EB-v2` minute projections and separate offense/defense game heads.
