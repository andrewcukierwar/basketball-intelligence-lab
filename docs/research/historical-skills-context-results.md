# Historical context for Estimated Skills — 2023–25 results

[Issue #239][issue] · [Frozen protocol](historical-skills-context-protocol.md) · [EXP-0031](../experiment-log.md#exp-0031--historical-context-for-estimated-skills-202325)

## Summary and verdict

**Verdict: `eligible_for_240` (primary gate passed).** All results below are **Experimental** retrospective development evidence on the exposed 2023–24 and 2024–25 seasons using the frozen `#125` Estimated Skills bundles (`efcce2605c3d629c` and `920be8426207cbba`), pinned `#215` box snapshots, and October–December calibration fits frozen before January 1.

- **Primary contrast (`add_opp − recal`, pooled regular season):** **−3.0358** normalized units (threshold `<= −1.0`), with all three 2,000-draw paired 95% cluster bootstrap intervals strictly below zero:
  - Game CI (seed `23900`, stratified by season): `[−3.3733, −2.7116]`
  - Player CI (seed `23901`, pooled across both seasons): `[−3.3823, −2.7011]`
  - Monday-week CI (seed `23902`, stratified by season): `[−3.3184, −2.7275]`
- **Consistency across seasons:** Both regular seasons are negative and nearly identical in magnitude: **−3.0133** in 2023–24 and **−3.0586** in 2024–25.
- **Improvement over frozen agnostic baseline (`add_opp − agnostic`):** **−2.6509** normalized units (game CI `[−3.0457, −2.2755]`, player CI `[−3.0257, −2.2678]`, week CI `[−2.9421, −2.3379]`), clearing the required `< 0` gate even though Oct–Dec intercept recalibration alone (`recal − agnostic = +0.3849`) slightly drifted out-of-sample.
- **Playoffs & subgroups:** The opponent-allowed gain generalized to playoffs (**−5.7052** vs `recal`, game CI `[−6.8196, −4.6198]`; **−4.8158** vs `agnostic`), every evaluation month (`Jan`, `Feb`, `Mar–end`) in both seasons, and every sparse/cold/designation subgroup.
- **Other context families (descriptive):** `add_team` (`−0.0763`) and `add_designation` (`−0.0337`) were small with CIs spanning zero; `add_rest` slightly worsened NLL (`+0.1463`); `add_seasonality` degraded sharply (`+28.8981` regular, `+146.04` playoffs in `full`) because the linear calendar progression term fit on Oct–Dec extrapolated poorly into Jan–June. `full − full_without_opp` remained **−2.7754**, confirming opponent-allowed context is the dominant transferable signal.
- **Boundary:** This result applies strictly to conditional next-game skill rates given an observed appearance on a scheduled side. It leaves game-agnostic Skills/SPM and published EI artifacts unchanged. Downstream rotation-aware evaluation requires `#240` (blocked on `#170` availability/minutes).

## Schedule audit, parity, and coverage

All schedule counts match the protocol's metadata-only audit exactly (`480`/`484` calibration games, `750`/`746` regular evaluation games, `82`/`84` playoff games; `0` and `5` unknown-designation games).

| Check | 2023–24 | 2024–25 | Requirement |
| --- | --- | --- | --- |
| `SkillsReplay` vs `bundle_values` max abs gap | `2.31e-14` | `2.84e-14` | `<= 1e-9` |
| Calibration games / appearance rows (`[Oct 1, Jan 1)`) | `480` / `10,319` | `484` / `10,436` | `>= 1,000` per stat |
| Regular evaluation games / playoff games (`>= Jan 1`) | `750` / `82` | `746` / `84` | Exact schedule match |
| Unknown designation games (total) | `0` | `5` | Mapped to `0.0` post-std |
| Frozen daily forecast files (`>= Jan 1`) | `141` | `144` | All `max_source_date < t` |
| Min support per stat (games / players / weeks) | `750` / `504` / `15` | `746` / `515` / `15` | `>= 100` / `>= 100` / `>= 12` |

Across both outer seasons (`>= Jan 1`), `35,437` appearance rows had at least one scorable statistic (`31,949` regular season across `1,496` games, `674` players, `30` weeks; `3,488` playoffs across `166` games, `307` players, `20` weeks), including `51` cold appearance rows served by the frozen predate league fallback, and `30,941` zero-exposure stat entries excluded. All `2,000` bootstrap replicates had positive denominators (`0` zero-denominator replicates).

## Pooled regular-season arm contrasts (normalized NLL)

Units are average per-statistic NLL difference divided by the prespecified practical scales (`0.001` per 36-minute unit for rates; `0.0002` per attempt for fractions). Negative values favor the first arm.

| Contrast | Normalized Delta | 95% Game CI | 95% Player CI | 95% Week CI |
| --- | --- | --- | --- | --- |
| **`add_opp − recal` (primary)** | **−3.0358** | `[−3.3733, −2.7116]` | `[−3.3823, −2.7011]` | `[−3.3184, −2.7275]` |
| **`add_opp − agnostic` (gate)** | **−2.6509** | `[−3.0457, −2.2755]` | `[−3.0257, −2.2678]` | `[−2.9421, −2.3379]` |
| `recal − agnostic` | +0.3849 | `[+0.1989, +0.5666]` | `[+0.2274, +0.5409]` | `[+0.1687, +0.6023]` |
| `add_team − recal` | −0.0763 | `[−0.1826, +0.0320]` | `[−0.1819, +0.0298]` | `[−0.2046, +0.0513]` |
| `add_designation − recal` | −0.0337 | `[−0.1282, +0.0622]` | `[−0.1244, +0.0492]` | `[−0.1194, +0.0530]` |
| `add_rest − recal` | +0.1463 | `[+0.0652, +0.2236]` | `[+0.0731, +0.2210]` | `[+0.0531, +0.2597]` |
| `add_seasonality − recal` | +28.8981 | `[+27.0730, +30.5737]` | `[+27.3938, +30.3933]` | `[+19.6149, +38.1350]` |
| `full − recal` | +26.2823 | `[+24.3656, +27.9976]` | `[+24.7604, +27.8923]` | `[+16.8422, +35.6175]` |
| `full_without_opp − recal` | +29.0577 | `[+27.2163, +30.7384]` | `[+27.5410, +30.5752]` | `[+19.5917, +38.3800]` |
| `full − full_without_opp` | **−2.7754** | `[−3.1842, −2.3900]` | `[−3.1237, −2.4237]` | `[−3.1426, −2.3976]` |

## Per-statistic regular-season breakdown (`add_opp − recal`)

Eleven of thirteen statistics improved with 95% game CIs strictly below zero; only `fg3_pct` and `ft_pct` were null.

| Statistic | Scale | `add_opp − recal` NLL | Normalized (`×scale`) | 95% Game CI | `add_opp − agnostic` NLL |
| --- | --- | --- | --- | --- | --- |
| `fta_per_36` | 0.0010 | −0.008459 | −8.46× | `[−0.010913, −0.006067]` | −0.009627 |
| `ast_per_36` | 0.0010 | −0.005705 | −5.70× | `[−0.006977, −0.004488]` | −0.006009 |
| `blk_per_36` | 0.0010 | −0.004242 | −4.24× | `[−0.005113, −0.003334]` | −0.004126 |
| `fga_per_36` | 0.0010 | −0.004187 | −4.19× | `[−0.005553, −0.002867]` | −0.004251 |
| `tov_per_36` | 0.0010 | −0.004109 | −4.11× | `[−0.005671, −0.002510]` | −0.001704 |
| `stl_per_36` | 0.0010 | −0.003338 | −3.34× | `[−0.004470, −0.002229]` | −0.002410 |
| `dreb_per_36` | 0.0010 | −0.002840 | −2.84× | `[−0.003765, −0.001892]` | −0.002269 |
| `fg3_share` | 0.0002 | −0.000496 | −2.48× | `[−0.000664, −0.000333]` | −0.000262 |
| `oreb_per_36` | 0.0010 | −0.001771 | −1.77× | `[−0.002419, −0.001163]` | −0.001418 |
| `fg2_pct` | 0.0002 | −0.000266 | −1.33× | `[−0.000388, −0.000154]` | −0.000220 |
| `pf_per_36` | 0.0010 | −0.001079 | −1.08× | `[−0.001816, −0.000378]` | −0.000448 |
| `fg3_pct` | 0.0002 | −0.000003 | −0.01× | `[−0.000052, +0.000043]` | +0.000005 |
| `ft_pct` | 0.0002 | +0.000017 | +0.09× | `[−0.000055, +0.000090]` | +0.000038 |

## Monthly, playoff, and descriptive subgroup stability

| Slice | Rows | `add_opp − recal` (norm.) | `add_opp − agnostic` (norm.) |
| --- | --- | --- | --- |
| 2023–24 Jan / Feb / Mar–end | 4,991 / 3,730 / 7,360 | −2.5788 / −2.8445 / −3.3810 | — |
| 2024–25 Jan / Feb / Mar–end | 4,893 / 3,738 / 7,237 | −3.2629 / −2.2293 / −3.3506 | — |
| Playoffs pooled (166 games) | 3,488 | −5.7052 (`[−6.8196, −4.6198]`) | −4.8158 (`[−6.0688, −3.5888]`) |
| Known designation (regular) | 31,894 | −3.0320 | −2.6414 |
| Unknown designation (regular) | 55 | −5.8762 | −9.7920 |
| Cold players (regular fallback) | 51 | −6.4095 | −6.7260 |
| Sparse `1–9` prior appearances | 634 | −3.4215 | −3.6353 |
| Low mean prior minutes (`< 15`) | 6,982 | −2.0564 | −2.0979 |
| Layoff `>= 10` days | 1,306 | −2.2949 | −2.7828 |
| Low shooting opportunity (`FGA < 5`) | 10,052 | −3.0298 | −3.3203 |

Note: Missing player box rows cannot establish DNPs; sparse and cold subsets are descriptive only.

## Provenance and pinned private artifacts

- **Protocol:** `docs/research/historical-skills-context-protocol.md` (`5448db460abffa39fa8077281efc29c95483d5772faf656e4a95e4f810a839e5`)
- **Executable commit (fit & score):** `5a5e77a6f1cfc8b15fc7bc6e7a1811d0563721ba` (pre-run independent review on `b89f44e`; both blockers fixed and committed before execution)
- **Private forecast archive:** `data/processed/expected_impact/issue-239-v1/index.json` (`67dd87ea4355cd969befb1155cd3cc0cc8996b89ee6d751819f60c8ba9fb2222`, 11.3 s runtime)
- **Private score artifact:** `data/processed/expected_impact/issue-239-v1/scores.json` (`dc57746dfd6e953523c3033a4e1d63b706f0e6150ec3c3c4021c6fb29d5f1c39`, 4.8 s runtime)
- **Calibration row digests:** `6c814505420d9dfb6c12f63344e2c7d15e79137ceff1e06928d329f932f6098d` (2023–24), `ac50e00583e14666a85a1e3970b879646273e84967782e314ecb3c6daf90004e` (2024–25)
- **Pinned parents:** `#125` manifest `97e083eae593e922a65e36412adc9b1f218a38a34e1dba318c0056f68e5bf529`, `#125` results `efcc73c338a138cc045a8cb2d3e5b57d7999cc0cb05a61517692e7e92db121ed`, `#215` box pins `36cee3a185b5c581fe5ec7343928a035c25840b96012eca013ea7fef6063807f`.
- **Boundary:** Retrospective development evidence on exposed 2023–25 archives. The 2025–26 holdout remains unread. No external EPM ratings were read or used (ADR-0001).

[issue]: https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/239
