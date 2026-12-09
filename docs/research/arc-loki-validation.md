# ARC and LOKI M11 Benchmark Validation & Mechanism Ablations (#367 / #459)

- **Tracking issue:** [#362](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/362)
- **Validation & correction issues:** [#367](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/367), [#459](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/459) (companion model-fix issue: [#460](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/460))
- **Specification & ADR:** [arc-loki-methodology.md](arc-loki-methodology.md) (`#363`), `ADR-0060` in [DECISIONS.md](../DECISIONS.md)
- **Outcome status:** **`outcome_exposed`** — rescored under `#459` after Gold and Silver outcomes were previously inspected in PR #449.
- **Freeze record (v1 rescore):** [arc-loki-freeze-v1-rescore.json](arc-loki-freeze-v1-rescore.json) (commit `e1cd64b`, `sha256: a02557a5d89a6c55c35c8eaec41e6289504a384270463368930a023547669bb4`)
- **Pre-scoring historical freeze tags:** `m11c-prescoring-freeze` (`d3dc1ea`, `sha256: 2cf1abd3...`, under which PR #449's original `benchmark.json` ran) and `m11c-prescoring-freeze-initial` (`0796efb`, `sha256: f4565a2e...`). Both tags are pushed to `origin`.
- **Machine-readable results:** [arc-loki-validation-v2.json](arc-loki-validation-v2.json)
- **Zero-label compliance:** Zero published `lumahoops.org` ARC or LOKI ratings were read, downloaded, or used in any stage of `#363`–`#367` or `#459`.

---

## 1. Executive Summary & Corrected Verdicts

This report supersedes the initial `#367` validation report (PR #449) following the 2026-12-09 adversarial review (`#459`). Model code (`action_ev.py`, `arc.py`, `loki.py`) and model ratings are **unchanged** from PR #449; `#459` corrects the validation runner's freeze-to-benchmark binding, adds level-neutral (`context_calibrated` and demeaned/`var_mse`) paired CIs, adds paired game-level CIs, adds calibration, next-season independent RAPM, and xPM v2 comparators, and corrects the verdicts below.

### Root Cause of the v1 Level Artifacts (Snapshot-Universe Growth)

Under BIL's `#403` amendment to `docs/research/m11-benchmark-protocol.md`, `context_matched` (the registered primary possession view) subtracts each role's unweighted snapshot mean, creating a constant level offset $-5(\overline{O} - \overline{D})$. Because v1 `arc.py` and `loki.py` never prune inactive or retired players from daily snapshots, snapshot size grows from ~862 players (2021) to ~1,054 (2023) to ~1,255 (2025). Differences in how each arm rates inactive players become per-arm constant offsets (`bias_sq` ranging from `0.04` for `arc` on Silver to `29.47` for `loki_no_context` on Gold). **Every headline possession-level ablation "win" reported in PR #449 was driven by `bias_sq` rather than variance reduction (`var_mse`).** Activity pruning and matched-arm refits are tracked separately in `#460` (outcome-informed v2).

### Corrected Hypothesis Verdicts (Level-Neutral Evidence)

1. **Bottom-up EBV prior vs. opaque box-to-RAPM linear prior (`arc` vs. `arc_box_reg`) — INCONCLUSIVE ON POSSESSIONS, DIRECTIONAL ON GAMES, NEGATIVE ON NEXT-SEASON RAPM (DOES NOT ADVANCE ON ACCURACY ALONE):**
   - While `arc` leads `arc_box_reg` on protocol-primary `context_matched` MSE (`−4.25` Gold, `−3.22` Silver), that gap is entirely a `bias_sq` artifact (`2.27` vs. `7.45` Gold; `0.04` vs. `3.71` Silver).
   - On level-neutral possession views, **`arc_box_reg` has lower `var_mse` and `context_calibrated` MSE in both cohorts**, with paired CIs spanning zero: calibrated `+0.65 [−0.83, +2.06]` (Gold) and `+1.53 [−0.85, +3.91]` (Silver); demeaned `+0.92 [−0.57, +2.34]` (Gold) and `+0.46 [−1.88, +2.86]` (Silver).
   - On pregame projected-minutes game RMSE, `arc` has a directional edge whose 95% CIs span zero: `−0.0323 [−0.0746, +0.0115]` (Gold), `−0.0345 [−0.1076, +0.0382]` (Silver). On actual-minutes game RMSE, `arc` is significantly better on Gold (`−0.0560 [−0.1083, −0.0053]`) and directional on Silver (`−0.0650 [−0.1484, +0.0149]`).
   - On next-season independent zero-prior RAPM prediction, `arc_box_reg` clearly outperforms `arc` (`mean_r = 0.4975`, `RMSE = 2.057` vs. `0.4318`, `3.060`).
   - **Takeaway:** Bottom-up EBV delivers exact `< 1e-9` 8-leaf additive explainability at roughly comparable level-neutral possession accuracy to `arc_box_reg`, with a modest directional game-margin edge, but does **not** beat `arc_box_reg` on `var_mse`, calibrated MSE, or next-season independent RAPM.
2. **Covariant cross-skill shrinkage (`loki` vs. `loki_diag`) — MODEST DIRECTIONAL SIGNAL ONLY (CIs SPAN ZERO ON DEMEANED POSSESSIONS AND GAMES):**
   - On calibrated possession MSE, `loki` beats `loki_diag` by `−0.29 [−0.65, +0.06]` (Gold) and `−0.97 [−1.54, −0.43]` (Silver); on demeaned (`var_mse`) possession MSE, both CIs span zero (`−0.20 [−0.55, +0.12]` Gold; `−0.23 [−0.77, +0.28]` Silver). On projected game RMSE, `loki` and `loki_diag` are indistinguishable (`+0.0020` Gold; `+0.0070` Silver); on Gold actual-minutes game RMSE, `loki_diag` is slightly better (`+0.0108 [+0.0030, +0.0189]`).
   - Note: `#460` also identified that LOKI's pre-2023 `0.7057` vs. `0.7580` covariant check was in-sample; an out-of-sample re-check is deferred to `#460`.
3. **Aging & Team Context (`loki` vs. `loki_no_aging`, `loki_no_context`) — NOT SUPPORTED (LEVEL ARTIFACT):**
   - Both large `context_matched` wins (`−6.91 / −9.06` and `−13.81 / −12.54`) vanish in demeaned MSE (`+0.11 / +0.07` and `−0.25 / −0.18`, all CIs span zero) and **significantly hurt** on Silver `context_calibrated` MSE (`+1.81 [+0.72, +2.89]` and `+0.87 [+0.04, +1.66]`).
4. **LOKI vs. ARC (`loki` vs. `arc`) — INDISTINGUISHABLE ON LEVEL-NEUTRAL POSSESSIONS, ARC WINS ON ACTUAL-MINUTES GAMES:**
   - The `+13.94 / +8.91` matched gap disappears in calibrated (`+0.12 [−0.93, +1.09]` Gold; `−1.42 [−2.99, +0.20]` Silver) and demeaned (`+0.30` Gold; `+0.17` Silver) possession MSE. On actual-minutes game RMSE, `arc` beats `loki` significantly on both cohorts (`+0.0698 [+0.0369, +0.1040]` Gold; `+0.0653 [+0.0165, +0.1143]` Silver).

---

## 2. Shared M11 Benchmark Leaderboards (with xPM v2 Comparator)

`xpm` (v2) rows are loaded from the frozen M11a shared-harness benchmark (`data/processed/xpm-validation-v2/shared/benchmark.json`, `xpm-freeze-v2.json`). M11b PULSE (`#361`) has not yet shipped a frozen daily M11 validation export (documented deviation).

### 2.1 `outer_gold_2023_25` (*previously inspected*, 2023–25)

| Model | Poss MSE (`matched`) | `var_mse` | `bias_sq` | Poss MSE (`calibrated`) | Proj RMSE | Proj LL | Actual RMSE | Actual LL |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `xpm` (M11a v2) | **14255.7792** | **14255.0477** | 0.7315 | 14257.1549 | **13.9899** | **0.6036** | **13.8858** | **0.5924** |
| `ei_daily` | 14259.2906 | 14258.0163 | 1.2743 | 14262.7362 | 14.0862 | 0.6078 | 14.0056 | 0.5991 |
| **`arc`** | 14260.2475 | 14257.9730 | 2.2745 | 14258.2680 | 14.0298 | 0.6062 | 13.9264 | 0.5950 |
| `arc_unit_scale` | 14260.8951 | 14257.8128 | 3.0823 | 14258.2865 | 14.0350 | 0.6060 | 13.9372 | 0.5949 |
| `lebron` | 14263.1291 | 14258.8929 | 4.2363 | 14261.6829 | 14.0552 | 0.6086 | 14.0646 | 0.6006 |
| `arc_box_reg` | 14264.5003 | 14257.0524 | 7.4479 | 14257.6134 | 14.0621 | 0.6073 | 13.9824 | 0.5968 |
| `darko_dpm` | 14267.4987 | 14255.7555 | 11.7431 | **14256.4059** | 14.0610 | 0.6075 | 13.8946 | 0.5930 |
| **`loki`** | 14274.1855 | 14258.2713 | 15.9142 | 14258.3907 | 14.0453 | 0.6074 | 13.9962 | 0.5984 |
| `openrapm` | 14274.4625 | 14260.2516 | 14.2109 | 14260.3967 | 14.0096 | 0.6065 | 13.9753 | 0.5955 |
| `loki_diag` | 14276.1003 | 14258.4749 | 17.6254 | 14258.6812 | 14.0433 | 0.6074 | 13.9853 | 0.5982 |
| `team_daily` | 14277.6356 | 14274.5010 | 3.1345 | 14277.6434 | 14.0913 | 0.6097 | 14.0913 | 0.6097 |
| `loki_no_aging` | 14281.0956 | 14258.1659 | 22.9296 | 14258.1960 | 14.0453 | 0.6074 | 13.9779 | 0.5977 |
| `loki_no_context` | 14287.9939 | 14258.5232 | 29.4707 | 14258.5301 | 14.0451 | 0.6073 | 13.9869 | 0.5979 |
| `hca` | 14293.6486 | 14290.5128 | 3.1358 | 14293.6486 | 15.7346 | 0.6897 | 15.7346 | 0.6897 |

### 2.2 `silver_2025_26` (*development-exposed*, 2025–26)

| Model | Poss MSE (`matched`) | `var_mse` | `bias_sq` | Poss MSE (`calibrated`) | Proj RMSE | Proj LL | Actual RMSE | Actual LL |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `xpm` (M11a v2) | **14283.0029** | **14283.0028** | **0.0000** | 14288.3467 | 14.5107 | 0.5981 | 14.3022 | 0.5880 |
| **`arc`** | 14283.9419 | 14283.9068 | 0.0351 | 14287.3809 | 14.6851 | 0.6049 | 14.4515 | 0.5939 |
| `arc_unit_scale` | 14284.3202 | 14283.9393 | 0.3809 | 14287.2766 | 14.6798 | 0.6049 | 14.4620 | 0.5945 |
| `ei_daily` | 14285.3535 | 14284.9731 | 0.3804 | 14292.1804 | 14.7528 | 0.6111 | 14.5789 | 0.6013 |
| `lebron` | 14286.0714 | 14283.2123 | 2.8591 | 14287.3644 | 14.6739 | 0.6032 | 14.5358 | 0.5944 |
| `arc_box_reg` | 14287.1592 | 14283.4466 | 3.7125 | 14285.8531 | 14.7196 | 0.6073 | 14.5166 | 0.5975 |
| `darko_dpm` | 14290.4903 | 14283.1726 | 7.3177 | 14285.5079 | 14.7287 | 0.6073 | 14.4502 | 0.5934 |
| **`loki`** | 14292.8493 | 14284.0795 | 8.7698 | 14285.9658 | 14.7016 | 0.6061 | 14.5168 | 0.5979 |
| `openrapm` | 14293.4255 | 14283.3200 | 10.1054 | **14284.2645** | **14.4334** | **0.5870** | **14.2618** | **0.5780** |
| `loki_diag` | 14293.4993 | 14284.3083 | 9.1911 | 14286.9352 | 14.6946 | 0.6059 | 14.5052 | 0.5974 |
| `loki_no_aging` | 14301.9109 | 14284.0071 | 17.9038 | 14284.1544 | 14.7062 | 0.6062 | 14.5107 | 0.5974 |
| `team_daily` | 14303.8279 | 14300.4129 | 3.4149 | 14303.8360 | 14.5440 | 0.5948 | 14.5440 | 0.5948 |
| `loki_no_context` | 14305.3892 | 14284.2625 | 21.1267 | 14285.0998 | 14.6855 | 0.6055 | 14.4921 | 0.5970 |
| `hca` | 14321.5694 | 14318.1694 | 3.4000 | 14321.5694 | 16.4301 | 0.6873 | 16.4301 | 0.6873 |

---

## 3. Preregistered Mechanism Ablations (Matched, Calibrated, Demeaned & Games)

Negative $\Delta$ = first arm has lower error. All intervals are game-clustered 95% bootstrap CIs.

### 3.1 Regular-Season Possession MSE (Gold / Silver)

| Pair | Matched (protocol primary) | Calibrated (#403 dev intercepts) | Demeaned (`var_mse` analogue) |
| --- | --- | --- | --- |
| `arc − arc_box_reg` | −4.25 [−6.10, −2.58] / −3.22 [−6.16, −0.22] | +0.65 [−0.83, +2.06] / +1.53 [−0.85, +3.91] | +0.92 [−0.57, +2.34] / +0.46 [−1.88, +2.86] |
| `arc − arc_unit_scale` | −0.65 [−1.30, −0.07] / −0.38 [−1.38, +0.67] | −0.02 [−0.60, +0.56] / +0.10 [−0.85, +1.08] | +0.16 [−0.43, +0.73] / −0.03 [−0.98, +0.97] |
| `loki − loki_diag` | −1.91 [−2.29, −1.54] / −0.65 [−1.22, −0.10] | −0.29 [−0.65, +0.06] / **−0.97 [−1.54, −0.43]** | −0.20 [−0.55, +0.12] / −0.23 [−0.77, +0.28] |
| `loki − loki_no_aging` | −6.91 [−7.53, −6.31] / −9.06 [−10.46, −7.71] | +0.19 [−0.25, +0.63] / **+1.81 [+0.72, +2.89]** | +0.11 [−0.12, +0.33] / +0.07 [−0.22, +0.39] |
| `loki − loki_no_context` | −13.81 [−14.95, −12.71] / −12.54 [−14.42, −10.73] | −0.14 [−0.58, +0.30] / **+0.87 [+0.04, +1.66]** | −0.25 [−0.65, +0.15] / −0.18 [−0.85, +0.46] |
| `loki − arc` | +13.94 [+11.90, +16.09] / +8.91 [+5.70, +12.19] | +0.12 [−0.93, +1.09] / −1.42 [−2.99, +0.20] | +0.30 [−0.71, +1.24] / +0.17 [−1.29, +1.69] |

### 3.2 Paired Game Margin RMSE & Log Loss (Gold / Silver)

| Pair | Projected $\Delta$ RMSE | Projected $\Delta$ Log Loss | Actual $\Delta$ RMSE | Actual $\Delta$ Log Loss |
| --- | --- | --- | --- | --- |
| `arc − arc_box_reg` | −0.0323 [−0.0746, +0.0115] / −0.0345 [−0.1076, +0.0382] | −0.0011 [−0.0035, +0.0013] / −0.0024 [−0.0063, +0.0015] | **−0.0560 [−0.1083, −0.0053]** / −0.0650 [−0.1484, +0.0149] | −0.0019 / −0.0036 |
| `arc − arc_unit_scale` | −0.0052 [−0.0187, +0.0094] / +0.0053 [−0.0147, +0.0265] | +0.0001 / −0.0000 | −0.0108 [−0.0266, +0.0043] / −0.0105 [−0.0357, +0.0139] | +0.0001 / −0.0006 |
| `loki − loki_diag` | +0.0020 [−0.0045, +0.0080] / +0.0070 [−0.0026, +0.0166] | −0.0001 / +0.0003 | **+0.0108 [+0.0030, +0.0189]** / +0.0116 [−0.0007, +0.0238] | +0.0002 / +0.0005 |
| `loki − loki_no_aging` | +0.0000 [−0.0045, +0.0044] / −0.0046 [−0.0115, +0.0026] | −0.0000 / −0.0000 | **+0.0183 [+0.0126, +0.0242]** / +0.0061 [−0.0032, +0.0147] | +0.0007 / +0.0005 |
| `loki − loki_no_context` | +0.0002 [−0.0121, +0.0134] / +0.0162 [−0.0010, +0.0326] | +0.0001 / +0.0006 | +0.0093 [−0.0046, +0.0237] / **+0.0247 [+0.0045, +0.0437]** | +0.0005 / +0.0009 |
| `loki − arc` | +0.0155 [−0.0109, +0.0423] / +0.0165 [−0.0183, +0.0507] | +0.0012 / +0.0012 | **+0.0698 [+0.0369, +0.1040]** / **+0.0653 [+0.0165, +0.1143]** | **+0.0034** / **+0.0041** |

---

## 4. Rookie / Low-Minute Slices, Calibration, Next-Season RAPM & Stability

### 4.1 Rookie & Low-Minute `var_mse` (Level-Neutral)

On level-neutral `var_mse`, `arc` is **not** #1 in either cohort: `darko_dpm` (`14196.61`) and `arc_box_reg` (`14197.29`) beat `arc` (`14197.45`) on Gold rookies, and `lebron` (`14263.72`) beats `arc` (`14264.08`) on Silver rookies.

| Slice (`var_mse`) | `arc` | `arc_box_reg` | `loki` | `loki_diag` | `darko_dpm` | `ei_daily` | `lebron` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Gold — Rookie | 14197.45 | 14197.29 | 14198.21 | 14198.51 | **14196.61** | 14199.55 | 14199.08 |
| Gold — Low-minute | 14289.73 | 14288.55 | 14289.69 | 14289.97 | **14287.26** | 14288.67 | 14288.57 |
| Silver — Rookie | 14264.08 | 14264.79 | 14265.34 | 14265.37 | 14264.38 | 14267.86 | **14263.72** |
| Silver — Low-minute | 14306.68 | 14306.55 | 14306.59 | 14306.83 | 14306.26 | 14307.81 | **14303.28** |

### 4.2 Win-Probability Calibration (Projected Games)

| Model | Gold Brier | Gold Slope | Gold Intercept | Silver Brier | Silver Slope | Silver Intercept |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `arc` | 0.2096 | 1.229 | −0.089 | 0.2083 | 1.173 | −0.028 |
| `arc_box_reg` | 0.2102 | 1.214 | −0.086 | 0.2094 | 1.252 | −0.048 |
| `loki` | 0.2102 | 1.235 | −0.094 | 0.2089 | 1.208 | −0.040 |
| `loki_diag` | 0.2102 | 1.226 | −0.092 | 0.2088 | 1.202 | −0.038 |
| `darko_dpm` | 0.2102 | 1.282 | −0.100 | 0.2095 | 1.335 | −0.068 |
| `lebron` | 0.2106 | 1.132 | −0.066 | 0.2076 | 1.161 | −0.031 |

### 4.3 Next-Season Independent Zero-Prior RAPM Prediction (`openrapm/v3/descriptive`, `poss >= 500`)

Season-end as-of ratings for $s \in \{2022, 2023\}$ predicting independent next-season zero-prior `rapm_total` ($s+1 \in \{2023, 2024\}$):

| Arm | 2022→23 $r_w$ / RMSE | 2023→24 $r_w$ / RMSE | Mean $r_w$ | Mean RMSE |
| --- | --- | --- | ---: | ---: |
| **`arc_box_reg`** | **0.4841 / 2.0828** | **0.5108 / 2.0314** | **0.4975** | **2.0571** |
| `arc_unit_scale` | 0.4273 / 2.6211 | 0.4784 / 2.5820 | 0.4528 | 2.6016 |
| `arc` | 0.4065 / 3.1102 | 0.4572 / 3.0106 | 0.4318 | 3.0604 |
| `loki_no_aging` | 0.4001 / 2.9493 | 0.4626 / 2.7955 | 0.4314 | 2.8724 |
| `loki` | 0.3977 / 2.9420 | 0.4591 / 2.7835 | 0.4284 | 2.8628 |
| `loki_diag` | 0.3962 / 2.9586 | 0.4591 / 2.8044 | 0.4276 | 2.8815 |
| `loki_no_context` | 0.3887 / 2.9617 | 0.4570 / 2.7970 | 0.4229 | 2.8794 |

### 4.4 Year-to-Year Stability Diagnostic (With Overlap Caveat)

Single-season descriptive `arc` has mean year-to-year $r = 0.6568$ (2021→2025); note this is single-season and **not** like-for-like with LUMA's 2-year ARC (`r = 0.62`). Multi-season daily as-of `arc` (`0.9389`), `loki` (`0.9191`), and `loki_diag` (`0.9143`) reflect mechanical data overlap under 1.5/3.0-season decay and retained inactive players rather than independent year-to-year stability.

---

## 5. Provenance & Preregistered Deviations

1. **PR #449 freeze provenance correction:** The original `#367` benchmark (`data/processed/arc_loki/validation-v1/m11_results/benchmark.json`) ran under commit `d3dc1ea` (`sha256: 2cf1abd3...`, preserved as pushed tag `m11c-prescoring-freeze`; initial pre-scoring commit `0796efb` is preserved as `m11c-prescoring-freeze-initial`). Subsequent post-scoring edits to `validation.py` rewrote `arc-loki-freeze-v1.json` to `f6fecdde...` without re-running `m11_run.run` (model code and data manifests were byte-identical). Under `#459`, `validation.py` now enforces strict `verify_benchmark_binding` against `m11_results/manifest.json["adapter_config_hashes"]`, and this v2 rescore ran cleanly from scratch against committed freeze `e1cd64b` (`sha256: a02557a5...`). Because Gold and Silver outcomes were already seen, all v2 results are labelled **`outcome_exposed`**.
2. **Preregistered deviations:**
   - **PULSE (`#361`):** Not yet frozen/validated on the M11 daily harness; omitted with reason.
   - **U1 $\alpha_{\text{ast}} \in \{0.0, 0.40\}$ ablation:** Deferred out of `#459` because `#459` prohibits changing model code or rebuilding model artifacts; tracked with `#460`.
   - **Post-freeze LUMA agreement diagnostic:** Optional and deferred; zero published LUMA ratings were fetched.

---

## 6. Corrected M12 Recommendations (Pending `#460` Outcome-Informed v2)

1. **Hold M12 adoption decisions until `#460` completes:** Because v1's growing snapshot universe inflated `bias_sq` and unmatched ablation scales confounded `arc` vs. `arc_box_reg` and `loki` vs. its ablations, v1 does **not** establish an accuracy win for bottom-up EBV over box-regression or for LOKI's aging/context layers.
2. **Retain bottom-up EBV as an explainability candidate (`< 1e-9` 8-leaf tree):** On level-neutral possession MSE, `arc` is statistically tied with `arc_box_reg` (`+0.65 / +1.53` calibrated, `+0.92 / +0.46` demeaned, CIs span zero) with a modest directional edge on projected game RMSE (`−0.032 / −0.035`), while trailing `arc_box_reg` on next-season independent RAPM (`0.432` vs. `0.498`) and trailing `xpm` v2 on all metrics.
3. **Re-test after `#460` fixes:** Activity pruning, matched ablation arm scales/hyperparameters, and an out-of-sample LOKI covariant check (`#460`) will isolate the true level-neutral signal of EBV priors and covariant shrinkage (labelled outcome-informed).
