# Multi-rating consensus, absence disruption, and lineup-controlled spatial shot quality (#740)

**December 19, 2026 · Experimental · [#740](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/740) (Parent [#723](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/723))**

**Formal gate decision: `retain` (strict 1% gain hurdle). Best offline benchmark to date: `13.797` combined RMSE across 3,680 exposed stress games.**

The frozen development winner (`core6_eb_lc`, selected strictly on 2021–22 & 2022–23 at `13.085` pooled dev RMSE) improved point RMSE over **every** prior model in **every** stress season (`2023–24`, `2024–25`, and `2025–26`), though individual-season contrasts vs `Rotation + Return` in `2024–25` (`−0.011`, `p = 0.84`) and Silver (`−0.068`, `p = 0.24`) are not statistically significant on their own:

- **−0.299 RMSE vs `Original Ten`** (`14.096 → 13.797`, weekly 95% `[-0.400, -0.206]`; passes all 6 hurdles on both Gold and Silver).
- **−0.096 RMSE vs `Ten + Return`** (`13.893 → 13.797`, weekly 95% `[-0.147, -0.044]`, `p = 0.0006`; combined win log loss `−0.00676`; beats `Ten + Return` with negative 95% upper bound on 2023–24, 2024–25, and Gold pooled `[-0.169, -0.045]`, `p = 0.0004`, with Gold win log loss `−0.00824`).
- **−0.099 RMSE vs `Ten + Return-EB`** (`13.895 → 13.797`, weekly 95% `[-0.151, -0.045]`).
- **−0.066 RMSE vs `#729 Rotation + Return`** (`13.863 → 13.797`, weekly 95% `[-0.124, -0.008]`, `p = 0.0248`; win log loss `0.58711 → 0.58466`).
- **Gap to `#671` closing spread cut from `+0.194` to `+0.128`** combined (`+0.106` on Gold, `+0.170` on Silver).

Under the predeclared [protocol](v3-consensus-protocol.md), the formal decision remains `retain` because the gains against `Ten + Return` and `Ten + Return-EB` (`-0.108`/`-0.111` on Gold, `-0.075`/`-0.074` on Silver) fall short of the 1% practical-gain hurdle (`0.138` on Gold, `0.142` on Silver) and Silver's single-season 25-week upper bound includes zero (`+0.018`). No prospective claim is made; all seasons here were previously inspected in M11/#686/#729. Nothing here modifies `#44`, `#170`, `#544`, `#680`, or any live job.

## Protocol lock and reproducibility

- **Reviewed clean commit**: `36033f386324f1116a4ec10c3e94b11c43140a2e` (cleared by independent Claude Opus 5.5 adversarial pre-score review before running `dev` or `stress`).
- **Development lock**: [v3-consensus-dev.json](v3-consensus-dev.json) (`SHA-256: 3a53094a25a6b7f63ec4c2a3ff3ea6ef3d1c6806515bf0b282453b23e54f186f`). Selected `core6_eb_lc` (`13.085` pooled dev RMSE vs `13.180` for `Rotation + Return`, `−0.095`, weekly 95% `[-0.168, -0.022]`, `p = 0.0106`; runner-up `all10_prec_eb_lc` `13.098`).
- **Stress lock**: [v3-consensus-stress.json](v3-consensus-stress.json) (`decision SHA-256: b0a019d6dc19ca14e0e7bd14fd7939f01deaff48534819de5e142fc9362bb17e`, private `predictions.json SHA-256: d5b2abfee680f058a01fc2aad17d229c13370a9d7a5b89e9e7372a0b42090b0c`).
- **Parity & authentication**: exact development parity within `1e-9` after extending history to 2025, exact `#536` ten-arm replay parity, fail-closed SHA-256 pins verified on `#684`, `#669` ledger, `#536` fixture, `panel-cache-v2` manifest (`7516c95e…`) and per-season `.npz` files, all 15 `shotdetail_2011..2025.tar.xz` archives, and all 14 `team_game_logs.parquet` files. Independent arithmetic rescore of `predictions.json` reproduced every RMSE to `1e-12` and every win log loss to `1e-9`.

## Final home margin including overtime

Identical `#536` oriented keys: 1,230 (`2023–24`), 1,225 (`2024–25`), 2,455 (Gold), 1,225 (Silver `2025–26`), and 3,680 (Combined).

| Model | 2023–24 | 2024–25 | Gold | Silver | Combined |
| --- | ---: | ---: | ---: | ---: | ---: |
| **#740 `core6_eb_lc`** | **13.691** | **13.603** | **13.647** | **14.092** | **13.797** |
| #729 Rotation + Return | 13.809 | 13.614 | 13.712 | 14.160 | 13.863 |
| Ten + Return | 13.812 | 13.696 | 13.754 | 14.166 | 13.893 |
| Ten + Return-EB (`matched`) | 13.809 | 13.706 | 13.758 | 14.166 | 13.895 |
| Original Ten | 14.005 | 13.863 | 13.934 | 14.414 | 14.096 |
| Original B | 14.020 | 13.849 | 13.935 | 14.490 | 14.122 |

Note that `Ten + Return-EB` vs `Ten + Return` was essentially flat (`+0.002` combined, `p = 0.34`): the `−0.096` to `−0.099` gain over the ten-arm matched controls comes from the pre-head multi-rating consensus, era-decoupled availability-disruption head, and Stage-2 lineup-controlled spatial shot-quality SRS rather than minute-weight recalibration alone.

## Decision contrasts and absolute target

Signed differences are `core6_eb_lc` minus reference. 10,000 paired Monday-week resamples with seed 535.

| Sample | Reference | Δ RMSE | Weekly 95% | Two-sided p |
| --- | --- | ---: | ---: | ---: |
| 2023–24 | Original Ten | −0.314 | −0.498, −0.123 | 0.0008 |
| 2023–24 | Ten + Return | −0.122 | −0.214, −0.028 | 0.0134 |
| 2023–24 | Rotation + Return | −0.118 | −0.205, −0.034 | 0.0066 |
| 2024–25 | Original Ten | −0.260 | −0.456, −0.095 | 0.0006 |
| 2024–25 | Ten + Return | −0.093 | −0.173, −0.013 | 0.0232 |
| 2024–25 | Rotation + Return | −0.011 | −0.106, +0.084 | 0.8436 |
| **Gold** | **Original Ten** | **−0.288** | **−0.419, −0.161** | **<0.0001** |
| **Gold** | **Ten + Return** | **−0.108** | **−0.169, −0.045** | **0.0004** |
| **Gold** | **Ten + Return-EB** | **−0.111** | **−0.175, −0.047** | **0.0004** |
| **Gold** | **Rotation + Return** | **−0.065** | **−0.130, +0.0005** | **0.0526** |
| **Silver** | **Original Ten** | **−0.322** | **−0.461, −0.191** | **<0.0001** |
| **Silver** | **Ten + Return** | **−0.075** | **−0.172, +0.018** | **0.1172** |
| **Silver** | **Ten + Return-EB** | **−0.074** | **−0.172, +0.018** | **0.1204** |
| **Silver** | **Rotation + Return** | **−0.068** | **−0.180, +0.048** | **0.2368** |
| **Combined** | **Original Ten** | **−0.299** | **−0.400, −0.206** | **<0.0001** |
| **Combined** | **Ten + Return** | **−0.096** | **−0.147, −0.044** | **0.0006** |
| **Combined** | **Ten + Return-EB** | **−0.099** | **−0.151, −0.045** | **0.0006** |
| **Combined** | **Rotation + Return** | **−0.066** | **−0.124, −0.008** | **0.0248** |

| Sample | Weeks | Both supported | RMSE | Absolute weekly 95% | MSE − 169 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2023–24 | 25 | 1,198 / 1,230 | 13.691 | 13.132, 14.263 | +18.433 |
| 2024–25 | 25 | 1,211 / 1,225 | 13.603 | 12.842, 14.339 | +16.035 |
| Gold | 50 | 2,409 / 2,455 (98.1%) | 13.647 | 13.179, 14.116 | +17.237 |
| Silver | 25 | 1,212 / 1,225 (98.9%) | 14.092 | 13.563, 14.609 | +29.582 |
| Combined | 75 | 3,621 / 3,680 (98.4%) | 13.797 | 13.447, 14.167 | +21.346 |

## Calibration and win probability

| Sample | Model | MAE | Margin bias | Win bias | Win log loss | Brier |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Gold | **#740 `core6_eb_lc`** | **10.665** | +0.171 | +0.0079 | **0.58655** | **0.20142** |
| Gold | Rotation + Return | 10.718 | +0.201 | +0.0108 | 0.58998 | 0.20283 |
| Gold | Ten + Return | 10.736 | +0.049 | +0.0078 | 0.59479 | 0.20477 |
| Gold | Original Ten | 10.879 | +0.066 | +0.0080 | 0.60163 | 0.20763 |
| Silver | **#740 `core6_eb_lc`** | 11.018 | +0.397 | −0.0029 | **0.58087** | 0.19832 |
| Silver | Rotation + Return | 11.018 | +0.451 | +0.0001 | 0.58134 | **0.19829** |
| Silver | Ten + Return | 11.107 | +0.368 | −0.0003 | 0.58466 | 0.19978 |
| Silver | Original Ten | 11.257 | +0.342 | −0.0013 | 0.59285 | 0.20326 |
| Combined | **#740 `core6_eb_lc`** | **10.783** | +0.246 | +0.0043 | **0.58466** | **0.20039** |
| Combined | Rotation + Return | 10.818 | +0.284 | +0.0072 | 0.58711 | 0.20132 |
| Combined | Ten + Return | 10.860 | +0.155 | +0.0051 | 0.59142 | 0.20311 |
| Combined | Original Ten | 11.005 | +0.158 | +0.0049 | 0.59871 | 0.20618 |

## Isolated post-decision closing-spread diagnostic

Run strictly after `decision.json` and `predictions.json` were sealed and hashed, verifying `#671` `lines.parquet` SHA-256 (`322bfd8c…`, [v3-consensus-close.json](v3-consensus-close.json), `SHA-256: c1015eb2bc678ab73a3ec55a429667b86aed607254fc6722bd6efdbae4ddf693`). Closing lines never inform training, calibration, tuning, or selection.

| Sample | Matched | Missing | #740 `core6_eb_lc` | Closing RMSE | Δ vs Close | Weekly 95% | Two-sided p |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2023–24 | 1,230 | 0 | 13.691 | 13.572 | +0.119 | −0.039, +0.284 | 0.1478 |
| 2024–25 | 1,225 | 0 | 13.603 | 13.509 | +0.094 | −0.028, +0.212 | 0.1248 |
| **Gold** | **2,455** | **0** | **13.647** | **13.541** | **+0.106** | **+0.008, +0.207** | **0.0344** |
| **Silver** | **1,225** | **0** | **14.092** | **13.922** | **+0.170** | **+0.041, +0.301** | **0.0078** |
| **Combined** | **3,680** | **0** | **13.797** | **13.669** | **+0.128** | **+0.047, +0.209** | **0.0030** |

In both individual Gold seasons (`2023–24` and `2024–25`), `#740` is within `+0.094`–`+0.119` RMSE of the Vegas closing spread (`p > 0.12` on each single season), cutting the combined gap to close from `+0.194` (`#729`) to `+0.128`. Closing the remaining `~0.13` gap to beat closing spreads requires fundamentally stronger player-talent modeling (replacing `#684`'s degraded player model `#699` and M11's static arms with modern shot-quality/tracking-aware daily player models) and deeper structural game dynamics beyond linear team-margin differentials.
