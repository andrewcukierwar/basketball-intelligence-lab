# Issue #240: Expected-Rotation Context Replay for Game-Optimized Estimated Skills (2023–25)

**Issues:** `#240` (parent `#224`; builds on `#239` and `#170`)  
**Machine-readable results:** `data/processed/expected_impact/issue-240-rotation-replay-v1/results.json` (`76.13s`)  
**Runner:** `src/bil/models/skill_rotation_240.py`

> **Verdict: `retain_add_opp_until_availability_minutes` (negative result for naive rolling projected rotations; strong positive headroom in realized-minutes diagnostic).**
> All results below are **Experimental** retrospective development evidence on the exposed `2023-24` and `2024-25` seasons (`1,496` regular-season games / `31,952` appearances; `166` playoff games / `3,489` appearances; `1,494` matched team-outcome games) using frozen `#125` Estimated Skills bundles, pinned `#215` box snapshots, and Oct–Dec calibration fits frozen before January 1. The `#44` shadow study and game-agnostic `#125` reference are untouched.

---

## 1. Exact Parity Check Against `#239`

Re-running `#239`'s `add_opp − recal` contrast inside the `#240` runner reproduced `#239`'s exact headline values to four decimal places:
- **Regular season (`add_opp − recal`):** **`-3.0358`** normalized NLL (`game 95% CI [-3.3739, -2.7013]`, `player [-3.3693, -2.7063]`, `week [-3.3227, -2.7305]`) — matching `#239`'s `-3.0358`.
- **Playoffs (`add_opp − recal`):** **`-5.7052`** normalized NLL — matching `#239`'s `-5.7052`.

---

## 2. Conditional Next-Game Skill NLL Contrasts (Normalized `#239` Scale)

`add_opp_proj_rot` adds strictly-earlier (`day' < day`) projected-minute-weighted teammate (`tm_rot`, excluding self) and opponent (`opp_rot`) link-scale skill context on top of `#239`'s `opp` feature. `add_opp_oracle_rot_diagnostic` applies the **exact same frozen `add_opp_proj_rot` coefficients** to realized game minutes to isolate the headroom from better pregame minutes.

| Contrast | Regular Norm. Delta | 95% Game CI | 95% Player CI | 95% Week CI | Playoffs Norm. Delta |
| --- | ---: | --- | --- | --- | ---: |
| `add_opp − recal` (`#239` parity) | **`-3.0358`** | `[-3.3739, -2.7013]` | `[-3.3693, -2.7063]` | `[-3.3227, -2.7305]` | `-5.7052` |
| **`add_opp_proj_rot − add_opp` (primary `#240`)** | **`+0.1981`** | `[+0.0200, +0.3904]` | `[+0.0153, +0.3916]` | `[-0.0283, +0.4200]` | `+0.8328` |
| `add_opp_proj_rot − agnostic` | `-2.4528` | `[-2.8872, -2.0215]` | `[-2.8669, -2.0266]` | `[-2.8305, -2.0660]` | `-3.9830` |
| `add_opp_proj_rot − recal` | `-2.8376` | `[-3.2223, -2.4573]` | `[-3.2599, -2.4405]` | `[-3.1930, -2.4661]` | `-4.8725` |
| **`oracle_rot_diagnostic − proj_rot` *(diagnostic)*** | **`-1.8099`** | `[-1.9778, -1.6430]` | `[-2.0148, -1.6102]` | `[-2.0180, -1.6049]` | **`-1.6839`** |

---

## 3. Downstream Team-Game Outcomes (`1,494` Regular-Season Games, Frozen `#30` SPM + `#39` Minutes/Pace/Calibration)

To isolate skill-context value from rating refresh and minutes changes, each arm's daily next-game skill forecasts are mapped through the frozen `#30` linear box SPM prior and aggregated with identical `#39` projected minutes, pace, and calibration (`oracle_minutes_and_rot_diagnostic` additionally uses realized game minutes and is separately labeled):

| Arm | Margin RMSE | Win Log Loss | Notes |
| --- | ---: | ---: | --- |
| `agnostic` (`#125` game-agnostic) | `15.6501` | `0.66210` | Baseline box-SPM team prior |
| `recal` (Oct–Dec intercept) | `15.6432` | `0.66181` | Control |
| **`add_opp` (`#239` opponent context)** | **`15.2657`** | **`0.64422`** | **Best pregame arm** |
| `add_opp_proj_rot` (`#240` rolling projected rot.) | `15.2947` | `0.64574` | `+0.0290` RMSE vs `add_opp` |
| `add_opp_oracle_rot_diagnostic` *(realized rot. context only)* | `15.3371` | `0.64877` | Diagnostic |
| `oracle_minutes_and_rot_diagnostic` *(realized min + rot.)* | `15.2158` | `0.63992` | `-0.0789` RMSE vs `add_opp_proj_rot` |

### Key Paired Contrasts (95% Game / Week CIs)
- **`add_opp_proj_rot − add_opp`:** `+0.0290` RMSE (`game [+0.0061, +0.0514]`, `week [+0.0097, +0.0479]`), `+0.00152` log loss (`game [+0.00024, +0.00288]`, `week [+0.00030, +0.00268]`).
- **`add_opp_proj_rot − agnostic`:** `-0.3554` RMSE (`game [-0.4441, -0.2650]`, `week [-0.4524, -0.2504]`), `-0.01635` log loss (`game [-0.02140, -0.01093]`, `week [-0.02073, -0.01192]`).
- **`oracle_minutes_and_rot_diagnostic − add_opp_proj_rot`:** `-0.0789` RMSE (`game [-0.1274, -0.0289]`, `week [-0.1365, -0.0267]`), `-0.00583` log loss (`game [-0.00849, -0.00319]`, `week [-0.00904, -0.00295]`).

---

## 4. Scientific Interpretation & Decision

1. **Do not advance naive rolling-minutes rotation context (`add_opp_proj_rot`).** Without injury/availability news, 10-game rolling projected rotations add noise relative to `#239`'s team-level `add_opp` (`+0.1981` normalized NLL in regular season, `+0.8328` in playoffs, `+0.0290` downstream SPM RMSE).
2. **Realized rotation composition carries large real skill signal (`-1.8099` normalized NLL).** Substituting realized game minutes into the exact same frozen `add_opp_proj_rot` weights improves next-game conditional skill NLL by `-1.8099` (all 95% CIs strictly below zero) in regular season and `-1.6839` in playoffs.
3. **Path forward under `#224`:** Retain `#239` `add_opp` as the active historical context candidate and game-agnostic `#125` as the reference. Re-test rotation-aware Skills prospectively once `#170` availability-aware pregame minutes (which already cut minutes MAE by `-1.31` min on the Nov 27–30 cohort) accrue a multi-week 2026–27 cohort.
