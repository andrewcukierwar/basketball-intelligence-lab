# Issue #744 Results — `Return-EB-v3` Minutes, Shooter-Skill Spatial `xPTS` `v3-xRAPM-v4` & Warm O/D Consensus

**Issue**: [#744](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/744) · **Parent**: [#723](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/723) · **Protocol**: [v3-xrapm-v4-protocol.md](v3-xrapm-v4-protocol.md) · **Tier**: `retrospective_exposed` (`prospective_claim = false`) · **Scored Commit**: `16dc2218903b07619d6bbcb995181adf5009afbf`

## Executive summary

- **Prespecified stress decision**: **`retain`** (`base_two_control_decision = retain`).
  - **Silver (`2025–26`) passed every three-control gate**: against `Original Ten` (`−0.3898`), `Ten + Return` (`−0.1423` vs `0.1417` min gain, weekly CI upper bound `−0.0142`), and `Ten + Return-EB` (`−0.1421` vs `0.1417` min gain, weekly CI upper bound `−0.0138`), all six hurdles passed (support, point gain, weekly upper CI `< 0`, win log loss, margin bias, win bias) — the first candidate in the `#723` series to clear all three-control Silver gates.
  - **Gold (`2023–25`) missed full `offline_advance` by `0.0048` RMSE**: every hurdle passed against `Original Ten` (`−0.3128`), and support, weekly CI upper bound `< 0` (`−0.0577` vs `ten_return`, `−0.0613` vs `matched`), win log loss, margin bias, and win bias passed against all three controls; only the 1% practical-gain point hurdle missed against `Ten + Return` (`−0.1327` vs `0.1375` minimum, shortfall `0.0048`) and `Ten + Return-EB` (`−0.1362` vs `0.1376` minimum, shortfall `0.0013`).
- **Best stress point RMSE in the `#723` lineage in every season**: selected candidate `v4_fambal_od` achieved **`13.7570` combined RMSE** across all 3,680 exposed stress games (`13.6217` Gold, `14.0242` Silver), improving point RMSE over every prior control (`#742` `13.7723`, `#740` `13.7966`, `#729 Rotation` `13.8628`, `Ten + Return` `13.8930`, `Ten + Return-EB` `13.8952`, `Original Ten` `14.0959`) in every individual season (`2023–24`, `2024–25`, `2025–26`).
  - Statistically significant combined RMSE improvements over `Original Ten` (`−0.3389`, `p = 0.0000`), `Ten + Return-EB` (`−0.1382`, `p = 0.0002`), `Ten + Return` (`−0.1360`, `p = 0.0002`), `#729 Rotation` (`−0.1058`, `p = 0.0038`), and `#740` (`−0.0396`, `p = 0.0400`).
  - The incremental point RMSE improvement over `#742` (`−0.0153` combined, 95% CI `[−0.0487, +0.0172]`, `p = 0.3652`; `−0.0336` Silver, `p = 0.2698`; `−0.0060` Gold, `p = 0.7576`) is not individually statistically significant in any single stress scope.
- **Secondary metric caveats**: On Silver (`2025–26`) and Combined (`3,680` games), `v4_fambal_od` improves over every control on RMSE, MAE (`10.7513`), win log loss (`0.58360`), and Brier (`0.19985`). On Gold, `2023–24` MAE (`10.6996` vs `#742` `10.6929`) and win log loss (`0.58797` vs `#742` `0.58776`) are slightly worse than `#742`; `2024–25` win log loss (`0.58507` vs `#742` `0.58497`, `#740` `0.58437`, `Rotation` `0.58367`) and Brier (`0.20070` vs `#740` `0.20065`, `Rotation` `0.20013`) are slightly worse than those baselines; and Gold pooled win log loss (`0.58652` vs `#742` `0.58636`) is slightly worse than `#742`.
- **Major minutes-projection gain (`Return-EB-v3`)**: Cut player-game minutes error across all 7,360 stress team-games from `5.8107` to `5.4562` MAE (`−0.3545` min) and `7.6532` to `7.3599` RMSE (`−0.2933` min), recovering `2,188` long-term returning / newly-active player-games and suppressing `35,155` unlisted healthy DNP-CD boosts.
- **Isolated `#671` closing-spread diagnostic**: Gap to Vegas closing spreads narrowed to **`+0.0884` combined** (`13.7570` vs `13.6686`, `p = 0.0296`) — a **54.5%** reduction from `#729 Rotation`'s `+0.1942` gap — with **every individual stress season, Gold (`+0.0812`, `p = 0.1124`), and Silver (`+0.1023`, `p = 0.1254`) statistically indistinguishable from Vegas closing spreads**.

## Artifact lineage & SHA-256 verification

All development and stress computations ran from clean commit `16dc2218903b07619d6bbcb995181adf5009afbf` after independent pre-score review by Claude Opus 5.5. Private game-level predictions are stored privately in the local build staging directory (never committed to git) and were independently rescored to `0.00e+00` maximum RMSE and log-loss error across all 3,680 rows.

| Artifact | Committed path / storage | SHA-256 |
| --- | --- | --- |
| Development lock | `docs/research/v3-xrapm-v4-dev.json` | `2025aa02401639dd5f7f46d4f986772937a13e83e8109e1c8033820bcf221d06` |
| Stress decision | `docs/research/v3-xrapm-v4-stress.json` | `54771045bbe5b70aa4e0f23a4199a1b7e95bde7e2a9cf9857186e902f916594e` |
| Closing diagnostic | `docs/research/v3-xrapm-v4-close.json` | `3c677ad3c30732b3dedfdc003079ca852490a2463f4fce5b04d4e48a12263982` |
| Stress predictions (private) | Local build staging directory | `f0b68b7c89d4db4cabfa99837816d8e306ef75495f34ff91d05ee7ae5584089c` |
| `#671` market lines | External verified parquet | `322bfd8c37090024a49de1aaf0093e94724795f133e14a33ad5e7d0bfb4467e7` |

## Development selection (`2021–22` & `2022–23`, 2,460 games)

Exact `#742` control reproduction (`v3_742` vs `docs/research/v3-xrapm-dev.json`) matched to `0.00e+00` across `2021–22`, `2022–23`, and pooled development. Both prespecified candidates passed every development gate; `v4_fambal_od` won by pooled RMSE (`13.0316` vs `13.0341`).

| Model | `2021–22` RMSE | `2022–23` RMSE | Pooled RMSE | Pooled MAE | Pooled Bias | Pooled Log Loss | Pooled Brier | Pooled Win Bias |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `Rotation + Return` | 13.7732 | 12.5592 | 13.1802 | 10.3836 | +0.2225 | 0.61976 | 0.21490 | +0.00169 |
| `#740` (`v3_740`) | 13.6660 | 12.4768 | 13.0849 | 10.3018 | +0.2523 | 0.61523 | 0.21315 | +0.00028 |
| `#742` (`v3_742`) | 13.6360 | 12.4687 | 13.0654 | 10.2880 | +0.2644 | 0.61391 | 0.21262 | +0.00073 |
| `v4_equal10_od` | 13.5575 | 12.4888 | 13.0341 | 10.2554 | +0.2452 | 0.61210 | 0.21176 | −0.00016 |
| **`v4_fambal_od` (selected)** | **13.5491** | 12.4927 | **13.0316** | **10.2547** | +0.2453 | **0.61180** | **0.21162** | −0.00010 |

- Pooled DEV weekly contrasts for `v4_fambal_od`: `−0.1486` vs `Rotation` (`[−0.2373, −0.0575]`, `p = 0.0012`); `−0.0533` vs `#740` (`[−0.0932, −0.0129]`, `p = 0.0096`); `−0.0338` vs `#742` (`[−0.0663, −0.0015]`, `p = 0.0406`).
- Pooled DEV minutes accuracy (`4,920` team-games): `Return-EB` `6.1064` MAE / `8.0302` RMSE → `Return-EB-v3` **`5.6998` MAE / `7.7361` RMSE** (`798` recovered player-games, `14,262` unlisted DNP-CD boosts suppressed).

## Stress margin RMSE (`2023–26`, 3,680 games)

| Scope | Games | Both-team support | `v4_fambal_od` | `#742` (`v3_742`) | `#740` (`v3_740`) | `Rotation` | `Ten + Return` | `Ten + Return-EB` | `Original Ten` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `2023–24` | 1,230 | 1,198 / 1,230 (97.40%) | **13.6578** | 13.6640 | 13.6906 | 13.8091 | 13.8124 | 13.8094 | 14.0051 |
| `2024–25` | 1,225 | 1,211 / 1,225 (98.86%) | **13.5854** | 13.5911 | 13.6028 | 13.6139 | 13.6960 | 13.7061 | 13.8632 |
| **Gold (`2023–25`)** | 2,455 | 2,409 / 2,455 (98.13%) | **13.6217** | 13.6276 | 13.6469 | 13.7121 | 13.7544 | 13.7579 | 13.9345 |
| **Silver (`2025–26`)** | 1,225 | 1,212 / 1,225 (98.94%) | **14.0242** | 14.0578 | 14.0919 | 14.1600 | 14.1665 | 14.1663 | 14.4140 |
| **Combined (`2023–26`)** | 3,680 | 3,621 / 3,680 (98.40%) | **13.7570** | 13.7723 | 13.7966 | 13.8628 | 13.8930 | 13.8952 | 14.0959 |

### Absolute sub-13 target tracking (`v4_fambal_od`)

| Scope | RMSE | Weekly 95% CI | MSE − 169 | Point < 13 | Upper CI < 13 |
| --- | ---: | --- | ---: | :---: | :---: |
| `2023–24` | 13.6578 | `[13.0822, 14.2510]` | +17.53 | No | No |
| `2024–25` | 13.5854 | `[12.8011, 14.3426]` | +15.56 | No | No |
| Gold (`2023–25`) | 13.6217 | `[13.1357, 14.1069]` | +16.55 | No | No |
| Silver (`2025–26`) | 14.0242 | `[13.4699, 14.5658]` | +27.68 | No | No |
| Combined (`2023–26`) | 13.7570 | `[13.3988, 14.1398]` | +20.25 | No | No |

## Weekly-clustered paired RMSE contrasts (10,000 draws, seed 535)

| Scope | vs `Original Ten` | vs `Ten + Return-EB` | vs `Ten + Return` | vs `Rotation` | vs `#740` | vs `#742` |
| --- | --- | --- | --- | --- | --- | --- |
| `2023–24` | `−0.3473` `[−0.5353, −0.1525]` `p=0.0002` | `−0.1516` `[−0.2417, −0.0610]` `p=0.0014` | `−0.1546` `[−0.2456, −0.0630]` `p=0.0014` | `−0.1513` `[−0.2646, −0.0384]` `p=0.0102` | `−0.0329` `[−0.0832, +0.0214]` `p=0.2112` | `−0.0062` `[−0.0509, +0.0404]` `p=0.7698` |
| `2024–25` | `−0.2778` `[−0.4639, −0.1149]` `p=0.0004` | `−0.1207` `[−0.2403, −0.0025]` `p=0.0456` | `−0.1107` `[−0.2259, +0.0042]` `p=0.0598` | `−0.0285` `[−0.1527, +0.0862]` `p=0.6682` | `−0.0174` `[−0.0876, +0.0531]` `p=0.6364` | `−0.0057` `[−0.0690, +0.0570]` `p=0.8612` |
| **Gold** | `−0.3128` `[−0.4449, −0.1867]` `p=0.0000` | `−0.1362` `[−0.2112, −0.0613]` `p=0.0002` | `−0.1327` `[−0.2060, −0.0577]` `p=0.0002` | `−0.0904` `[−0.1738, −0.0082]` `p=0.0308` | `−0.0252` `[−0.0677, +0.0181]` `p=0.2562` | `−0.0060` `[−0.0447, +0.0324]` `p=0.7576` |
| **Silver** | `−0.3898` `[−0.5519, −0.2402]` `p=0.0000` | `−0.1421` `[−0.2726, −0.0138]` `p=0.0262` | `−0.1423` `[−0.2721, −0.0142]` `p=0.0250` | `−0.1359` `[−0.2583, −0.0128]` `p=0.0318` | `−0.0677` `[−0.1351, +0.0006]` `p=0.0508` | `−0.0336` `[−0.0961, +0.0239]` `p=0.2698` |
| **Combined** | `−0.3389` `[−0.4451, −0.2404]` `p=0.0000` | `−0.1382` `[−0.2045, −0.0715]` `p=0.0002` | `−0.1360` `[−0.2016, −0.0703]` `p=0.0002` | `−0.1058` `[−0.1763, −0.0374]` `p=0.0038` | `−0.0396` `[−0.0769, −0.0017]` `p=0.0400` | `−0.0153` `[−0.0487, +0.0172]` `p=0.3652` |

## Secondary stress metrics (MAE, bias, win log loss, Brier, win bias)

| Scope | Model | MAE | Margin Bias | Win Log Loss | Win Brier | Win Bias |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Gold (`2023–25`) | `v4_fambal_od` | **10.6490** | +0.1674 | 0.58652 | **0.20116** | +0.00753 |
| Gold (`2023–25`) | `#742` (`v3_742`) | 10.6524 | +0.1660 | **0.58636** | 0.20132 | +0.00747 |
| Gold (`2023–25`) | `#740` (`v3_740`) | 10.6649 | +0.1712 | 0.58655 | 0.20142 | +0.00786 |
| Gold (`2023–25`) | `Rotation` | 10.7183 | +0.2011 | 0.58998 | 0.20283 | +0.01079 |
| Gold (`2023–25`) | `Ten + Return` | 10.7361 | +0.0487 | 0.59479 | 0.20477 | +0.00777 |
| Silver (`2025–26`) | `v4_fambal_od` | **10.9564** | +0.3430 | **0.57773** | **0.19721** | −0.00504 |
| Silver (`2025–26`) | `#742` (`v3_742`) | 10.9961 | +0.3892 | 0.57911 | 0.19763 | −0.00337 |
| Silver (`2025–26`) | `#740` (`v3_740`) | 11.0183 | +0.3971 | 0.58087 | 0.19832 | −0.00288 |
| Silver (`2025–26`) | `Rotation` | 11.0182 | +0.4511 | 0.58134 | 0.19829 | +0.00006 |
| Silver (`2025–26`) | `Ten + Return` | 11.1072 | +0.3679 | 0.58466 | 0.19978 | −0.00029 |
| Combined (`2023–26`) | `v4_fambal_od` | **10.7513** | +0.2258 | **0.58360** | **0.19985** | +0.00334 |
| Combined (`2023–26`) | `#742` (`v3_742`) | 10.7668 | +0.2403 | 0.58395 | 0.20009 | +0.00386 |
| Combined (`2023–26`) | `#740` (`v3_740`) | 10.7825 | +0.2464 | 0.58466 | 0.20039 | +0.00429 |
| Combined (`2023–26`) | `Rotation` | 10.8181 | +0.2843 | 0.58711 | 0.20132 | +0.00722 |
| Combined (`2023–26`) | `Ten + Return` | 10.8596 | +0.1549 | 0.59142 | 0.20311 | +0.00509 |

## Player-game minutes accuracy (`Return-EB` vs `Return-EB-v3`)

| Scope | Team-games | `Return-EB` MAE | `Return-EB-v3` MAE | Δ MAE | `Return-EB` RMSE | `Return-EB-v3` RMSE | Δ RMSE |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `2023–24` | 2,460 | 5.7088 | **5.3423** | −0.3665 | 7.5108 | **7.2343** | −0.2766 |
| `2024–25` | 2,450 | 5.8433 | **5.4964** | −0.3469 | 7.7309 | **7.4396** | −0.2913 |
| Gold (`2023–25`) | 4,910 | 5.7759 | **5.4192** | −0.3567 | 7.6214 | **7.3374** | −0.2840 |
| Silver (`2025–26`) | 2,450 | 5.8803 | **5.5304** | −0.3500 | 7.7164 | **7.4046** | −0.3118 |
| Combined (`2023–26`) | 7,360 | 5.8107 | **5.4562** | −0.3545 | 7.6532 | **7.3599** | −0.2933 |

## Isolated `#671` closing-spread diagnostic (strictly post-seal, 0 missing games)

| Scope | Games | `v4_fambal_od` | Vegas Close | `v4_fambal_od − Close` | Weekly 95% CI | `p` |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| `2023–24` | 1,230 | 13.6578 | 13.5720 | +0.0858 | `[−0.0778, +0.2508]` | 0.3028 |
| `2024–25` | 1,225 | 13.5854 | 13.5089 | +0.0765 | `[−0.0476, +0.1910]` | 0.2184 |
| **Gold (`2023–25`)** | 2,455 | 13.6217 | 13.5405 | +0.0812 | `[−0.0193, +0.1819]` | 0.1124 |
| **Silver (`2025–26`)** | 1,225 | 14.0242 | 13.9218 | +0.1023 | `[−0.0271, +0.2350]` | 0.1254 |
| **Combined (`2023–26`)** | 3,680 | 13.7570 | 13.6686 | +0.0884 | `[+0.0087, +0.1694]` | 0.0296 |

Lineage progression on combined stress gap to Vegas closing spreads (`3,680` games): `#729 Rotation` (`+0.1942`) → `#740` (`+0.1280`, 34% cut) → `#742` (`+0.1037`, 47% cut) → **`#744` (`+0.0884`, 54.5% cut)**.
