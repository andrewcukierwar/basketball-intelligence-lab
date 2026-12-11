# M11 final comparative study: preregistered analysis plan (#349)

This plan registers the M11 final study before its new analyses run. It extends the
[M11 protocol](m11-benchmark-protocol.md) and the [M11 v1 benchmark](m11-v1-benchmark.md)
(#348, ADR-0065). It changes neither of them. The runner is `bil.evaluation.m11_final`, and the
freeze manifest is [m11-final-freeze.json](m11-final-freeze.json), which hashes this file.

**Evidence class.** Every result is **Experimental**. Gold 2023–25 is previously inspected and
Silver 2025–26 is development-exposed (ADR-0051). Every arm's own frozen shared-view numbers have
already been published, so the leaderboard tables are not new evidence. The new analyses are:
- the ten-arm head-to-head;
- error correlation and disagreement by regime;
- the pre-2023 meta-ensemble.

They are registered here before they run, but the cohorts are not untouched. There is no 2026–27
cohort pin, and no model has 2026–27 daily exports, so no untouched cohort is scored. A promotion
below makes a mechanism an M12 candidate that M12 (#48) must test on a fresh, preregistered
cohort. It is not a confirmatory finding.

## 1. Arms

One reference arm per family. This follows ADR-0065 and extends it to the three R2 frontier
families.

| Family | Arm | Bound artifact | Game replacement (unrated minutes) |
| --- | --- | --- | --- |
| EPM v2 (#438) | `epm_v2` | `epm_v2/outer-v1/combined`, native head + #218 cold proxy | #218 cold proxy |
| EPM v1 continuity | `ei_daily` | M11 rating cache (M9.6 replay) | M9.6 cold pair |
| DARKO | `darko_dpm` | M11 rating cache (M9.6 replay) | M9.6 cold pair |
| LEBRON v2 | `lebron` | M11 rating cache (lag-1 rater) | −2.7 |
| OpenRAPM v3 | `openrapm` | `openrapm/v3/asof` partitions | 0 |
| PIPM | `pipm_classic` | `pipm-validation-v1/native` | −2.0 (frozen cold prior) |
| BPM 2.0 | `bpm_bpm2` | `bpm-validation-v2/native` | −2.0 (frozen cold prior) |
| xPM (M11a) | `xpm` | `xpm-validation-v2/native` (`xpm-freeze-v2`) | −2.0 (#355 wrapper) |
| PULSE (M11b) | `current_pulse` | `pulse-validation-v1/native-rebind` (`pulse-freeze-v1`) | 0 (spec §3.8) |
| ARC/LOKI (M11c) | `arc` | `arc_loki/validation-v3/canonical` (`arc-loki-freeze-v2`) | 0 (as validated) |

The baselines `team_daily` and `hca` are scored as in M11 v1.

Exclusions, recorded before scoring:
- `loki` does not advance (#349 maintainer note of 2026-12-10).
- `season_pulse_ahead` is a second PULSE estimand; `current_pulse` is the daily reference.
- xPM, PULSE and ARC/LOKI ablation arms are excluded. They belong to their own validations.
- M11 v1's exclusions stand.

Every game replacement value is the one used in that arm's own frozen shared run, so each arm's
numbers reproduce its validation.

**Freeze status at HEAD.** These freezes pass their own checks at HEAD: `bpm-freeze-v3`,
`epm-freeze-v3`, `lebron-freeze-v2`, `openrapm-freeze-v3` and `pulse-freeze-v1`. The rest are
historical at HEAD and are bound to their artifacts by hash:
- `pipm-freeze-v1`: ADR-0058 harness drift only.
- `xpm-freeze-v2`: ADR-0063/#465 drift; provenance verified at `4278667`.
- `arc-loki-freeze-v2`: #470 housekeeping; replay verified at `25eed2c` (#468).

BPM's exports were made under `bpm-freeze-v2`. `bpm-freeze-v3` is its mechanical rebind with
identical ratings (ADR-0071), so the manifest binds the v2 export digest and records the v3
check. The scorer never fits or modifies a model.

## 2. Shared run and leaderboard

- `m11_final shared` runs the unedited `m11_run.run` on all ten arms. Every arm is a paired
  reference.
- Views, heads, cohorts, segments, calibration, stability and next-season RAPM are exactly
  M11's.
- The leaderboard co-reports, for every cohort:
  - `context_matched` MSE (registered primary) beside `var_mse`, and `context_calibrated`;
  - projected- and actual-minutes margin RMSE, log loss, Brier and logistic calibration;
  - year-to-year stability and next-season independent RAPM correlation.
- **Reproduction checks:**
  - The seven M11 v1 arms must reproduce `m11-v1-benchmark.json` within 1e-9 (possession MSE)
    and 1e-9 (margin RMSE).
  - `xpm`, `current_pulse` and `arc` must reproduce their own validation's shared run to the
    same tolerance.
  - Any failure stops the study.

## 3. Head-to-head

`analysis` recomputes every arm's possession signal and checks it against the shared run's MSE
within 1e-9. It then reports, for every unordered pair of the twelve names:
- the paired MSE difference with game- and ISO-week-clustered 95% bootstrap intervals;
- the paired `var_mse` difference with the same intervals.

Both are reported for `context_matched` and `context_calibrated`, with 2,000 resamples and
seed 2023.

## 4. Regimes, error correlation and disagreement

Regimes are possession masks, fixed before scoring and computed from pinned box logs and context
columns only. No model output and no outcome on or after the cohort season enters a mask.

| Regime | Definition |
| --- | --- |
| `all` | every eligible possession |
| `rookie`, `established`, `low_minute`, `traded` | M11's registered segments (`m11_run._segments`) |
| `def_specialist` | The defensive lineup includes a player whose prior regular season had ≥ 1,000 minutes and (STL + BLK) per 36 minutes at or above the 90th percentile of that season's ≥ 1,000-minute players. |
| `starter_heavy` | ≥ 8 of the 10 on-court players averaged ≥ 28 minutes per appearance in the prior regular season. |
| `bench_heavy` | ≤ 3 of the 10 on-court players meet that bar. |
| `clutch` | 4th period or overtime, `final_two_minutes`, and \|`margin_clipped`\| ≤ 5 |
| `blowout` | \|`margin_clipped`\| ≥ 20, the clip bound |
| playoffs | each cohort's playoff possessions, ratings held at the last regular-season checkpoint |

**Per regime (`context_matched` head):**
- each arm's MSE, `mean_error` and `var_mse`;
- the paired MSE and `var_mse` difference against each base reference (`darko_dpm`, `epm_v2`),
  with game-clustered intervals;
- each arm's signal correlation and RMS disagreement against each base reference;
- the **blend slope** `b` against each base reference, with game-clustered intervals. `b` is the
  least-squares slope of `y − (pₐ + p_b)/2` on `(pₐ − p_b)/2`. A value of `b = +1` means arm `a`
  alone is right, `b = −1` means the reference alone is right, and `b ≈ 0` means a 50/50 blend is
  optimal. The implied weight on `a` is `(1 + b)/2`. This is an outer-sample diagnostic and is
  never used to choose anything.

**Offense vs. defense.** The same statistics are computed on the offense-only and defense-only
signals, which zero the other component as in M11's role views. Full 10×10 signal correlation
matrices are reported for the total, offense and defense signals on `all`.

**Game errors.** For the projected- and actual-minutes views, the study reports the 10×10
correlation matrix of margin errors (`margin − prediction`) and of the calibrated predictions.

## 5. Leak-free meta-ensemble and residual orthogonality

All weights are fit once on the shared context head's own fit set: the 2021–23 regular
development possessions before 2023-07-01, and the 2021–23 walk-forward development games used
for the M11 game heads. They are then applied unchanged to Gold, Silver and the playoffs. No
outcome on or after 2023-07-01 enters a weight.

- **Possessions.** Target `y − level − context offset` (the frozen shared head). Fit unit-weight
  OLS on an intercept plus each included arm's offense and defense signals.
- **Games (projected minutes).** Fit OLS of the actual margin on an intercept plus each included
  arm's raw projected margin.

Registered ensembles:
- `single:X`: each arm alone, giving a dev-scaled, level-corrected view of each arm;
- `base`: `darko_dpm` + `epm_v2`;
- `base+X`: for each other arm X;
- `all`: all ten arms;
- `all−X`: all ten arms minus each arm X.

Reported tests, on Gold, Silver and playoffs:
- **Increment:** `base+X − base`.
- **Unique signal:** `all − all−X`.
- **Ensemble gain:** `all − base`.

Each test reports the paired MSE and `var_mse` difference with game- and week-clustered intervals.
Games report the paired margin MSE difference. Dev weights and in-sample dev MSE are published.

## 6. Promotion criteria (falsifiable; fixed before the analysis)

**Orthogonal signal (model level).** Arm X adds orthogonal signal if either condition holds:

1. **Possessions.** In Gold, the `base+X − base` paired MSE and paired `var_mse` game-clustered
   95% intervals both lie wholly below 0, and both Silver point estimates are below 0.
2. **Games.** In Gold, the `base+X − base` projected margin MSE game-clustered interval lies
   wholly below 0, and the Silver point estimate is below 0.

X carries **unique** signal if, in addition, the Gold `all − all−X` possession or game interval
lies wholly below 0.

**Mechanism verdicts.** Each mechanism maps to its carrying arm and to the decisive ablation in
that arm's frozen validation (Gold, decision metric). A mechanism is an ablation gain when the
ablated arm is significantly worse. Unless the row says otherwise, deltas are ablated arm minus
full arm, so a positive interval is a gain. The ARC row is `arc` − `arc_box_reg` on the calibrated
view, where a negative interval would be an EBV gain.

| Mechanism | Carrying arm | Decisive frozen ablation (Gold) | Ablation gain? |
| --- | --- | --- | --- |
| 2PA luck adjustment (25% vs 0%) | `xpm` | `w2-0`, possession −0.23 [−0.55, +0.08] | no |
| Luck adjustment vs raw targets | `xpm` | `raw`, possession +1.99 [+0.92, +3.07] | yes |
| Future-margin stack tuning | `xpm` | `stack-poss`, game +1.24 [+0.27, +2.26] | yes |
| Box Adj teammate reallocation | `openrapm` | Box Adj, possession +0.55 [−0.92, +2.04] (full − ablated; the ablated arm is better on the point estimate) | no |
| Stint-level Kalman filtering | `current_pulse` | `kalman-off`, possession +11.33 [+8.87, +13.86] | yes |
| Full block covariance (vs diagonal) | `current_pulse` | `kalman-diag`, possession −0.14 [−0.69, +0.38] | no |
| Four-model GBDT prior stack (vs ridge + LightGBM) | `current_pulse` | `current-ridge-lgbm`, possession −0.21 [−0.39, −0.04] (ablation better) | no |
| Possession-scarcity action-EV (EBV) prior | `arc` | `arc` − `arc_box_reg`, calibrated possession +0.65 [−0.83, +2.06] | no |

The verdict combines the two tests:
- **Promote to M12 (candidate):** the carrying arm adds orthogonal signal and the ablation is a
  gain.
- **Test in M12 (conditional):** exactly one of the two holds. M12 must isolate the mechanism in
  its own preregistered ablation before relying on it.
- **Do not promote:** neither holds. This applies regardless of theoretical appeal or external
  reputation, as #349's falsification rule requires.

The attribution from model-level orthogonal signal to a single mechanism is **Inferred**,
because a carrying arm bundles several mechanisms. A mechanism whose arm adds signal only through
a different component is not promoted by that alone; this is why the ablation condition is
required.

## 7. Known limitations, stated before running

- The `context_matched` primary carries per-arm level bias (#403). `var_mse`, the calibrated view
  and the meta-ensemble's dev intercept are the level-neutral readings.
- The development fit set overlaps the period on which most arms selected their own
  hyperparameters, so dev-fit ensemble weights may overweight arms tuned on 2021–23. This biases
  toward finding *no* out-of-sample gain, not toward a false gain.
- OLS on collinear signals gives unstable individual weights. The tests compare predictions, and
  individual weights are not interpreted.
- Regime masks other than M11's are Original definitions and have no external validation.
