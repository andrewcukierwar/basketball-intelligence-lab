# ARC and LOKI M11 Benchmark Validation & Mechanism Ablations (#367 / #459 / #460 / #468)

- **Tracking issue:** [#362](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/362)
- **Validation & correction issues:** [#367](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/367), [#459](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/459) (v1 rescore, `outcome_exposed`), [#460](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/460) (v2 model fixes, **`outcome_informed`** — see **§8 below**), [#468](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/468) (v2 provenance repair, clean-worktree replay verification, and verdict completion)
- **Specification & ADR:** [arc-loki-methodology.md](arc-loki-methodology.md) (`#363` / `#460` / `#468`), `ADR-0060` in [DECISIONS.md](../DECISIONS.md)
- **v2 Freeze record (`#460`, `outcome_informed`):** [arc-loki-freeze-v2.json](arc-loki-freeze-v2.json) (standalone freeze commit `25eed2c`, `git_head_at_freeze: 142d3e46ad1c3d8460f65012a4c850cea04456c7`, `sha256: 33abced2cab176cd5a8c5357e59fb197fa336ff8303399de1c333a5c4bdd2df6`; replays at commit `25eed2c` — subsequent `#468` edits to `arc.py`, `loki.py`, `validation.py`, and `arc-loki-methodology.md` mean `arc-loki-freeze-v2.json` verifies at `25eed2c`, not at post-`#468` `main` HEAD)
- **v2 Machine-readable results (`#460`, `outcome_informed`):** [arc-loki-validation-v3.json](arc-loki-validation-v3.json)
- **v1 Rescore freeze (`#459`, `outcome_exposed`):** [arc-loki-freeze-v1-rescore.json](arc-loki-freeze-v1-rescore.json) (commit `e1cd64b`, whose parent on `main` is `91e8cd2`; `git_head_at_freeze: b9b5b6ffa3333e737fade246bfeb17ad9856125c` is a pre-amend version of `e1cd64b`, preserved on `origin` as pushed tag `m11c-v1-rescore-freeze-head`; `sha256: a02557a5d89a6c55c35c8eaec41e6289504a384270463368930a023547669bb4`; benchmark manifest is bound to `e1cd64b`; results in [arc-loki-validation-v2.json](arc-loki-validation-v2.json); replays only at commit `e1cd64b`, not at `main` HEAD)
- **Pre-scoring historical freeze tags:** `m11c-prescoring-freeze` (`d3dc1ea9cd33fe61bab4a2d475615c3f5bbfa765`, `sha256: 2cf1abd3...`, under which PR #449's original `benchmark.json` ran) and `m11c-prescoring-freeze-initial` (`0796efb8d3f0b66aa7f39378a6927a82e96b409f`, `sha256: f4565a2e...`). Both tags are pushed to `origin`. (`arc-loki-freeze-v1.json` replays only at those historical tags, not at `main` HEAD.)
- **Erratum (`#468`, 2026-12-09):** `docs/research/arc-loki-freeze-v2.json` (`prescoring_tags`, lines 104–105) recorded incorrect hand-typed 40-character suffixes for the two historical tags (`d3dc1ea72b5be8a686843fc4284e6f715d91828e` and `0796efb47775f18b7e8aa668c4483a71856c0d39`; only the 7-character prefixes matched). The true `git rev-parse` SHAs are `d3dc1ea9cd33fe61bab4a2d475615c3f5bbfa765` and `0796efb8d3f0b66aa7f39378a6927a82e96b409f`. `arc-loki-freeze-v2.json` is left unedited because it is hashed by `arc-loki-validation-v3.json`; `write_freeze` in `validation.py` now resolves tag SHAs via `git rev-parse`.
- **Zero-label compliance:** Zero published `lumahoops.org` ARC or LOKI ratings were read, downloaded, or used in any stage of `#363`–`#367`, `#459`, `#460`, or `#468`.

---

## 1. Executive Summary & Corrected Verdicts

This report supersedes the initial `#367` validation report (PR #449) following the 2026-12-09 adversarial review (`#459`). For the `#459` v1 rescore (Sections 1–6 below), model code (`action_ev.py`, `arc.py`, `loki.py`) and model ratings are **unchanged** from PR #449; `#459` corrects the validation runner's freeze-to-benchmark binding, adds level-neutral (`context_calibrated` and demeaned/`var_mse`) paired CIs, adds paired game-level CIs, adds calibration, next-season independent RAPM, and xPM v2 comparators, and corrects the verdicts below. Subsequent v2 model code fixes (`#460`) and provenance repairs (`#468`) are documented separately in **§8**.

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
   - **U1 $\alpha_{\text{ast}} \in \{0.0, 0.40\}$ ablation (formal deviation, recorded in `ADR-0060` under `#468`):** Waived rather than run because it requires two full 19-season `action_ev` rebuilds plus two 5-season ARC daily replays (~40 minutes compute) and is not expected to affect the primary M11c verdicts (ARC matches `arc_box_reg` on accuracy while adding 8-leaf explainability; LOKI does not advance).
   - **Post-freeze LUMA agreement diagnostic:** Optional and deferred; zero published LUMA ratings were fetched.

---

## 6. Corrected M12 Recommendations (Pending `#460` Outcome-Informed v2)

1. **Hold M12 adoption decisions until `#460` completes:** Because v1's growing snapshot universe inflated `bias_sq` and unmatched ablation scales confounded `arc` vs. `arc_box_reg` and `loki` vs. its ablations, v1 does **not** establish an accuracy win for bottom-up EBV over box-regression or for LOKI's aging/context layers.
2. **Retain bottom-up EBV as an explainability candidate (`< 1e-9` 8-leaf tree):** On level-neutral possession MSE, `arc` is statistically tied with `arc_box_reg` (`+0.65 / +1.53` calibrated, `+0.92 / +0.46` demeaned, CIs span zero) with a modest directional edge on projected game RMSE (`−0.032 / −0.035`), while trailing `arc_box_reg` on next-season independent RAPM (`0.432` vs. `0.498`) and trailing `xpm` v2 on all metrics.
3. **Re-test after `#460` fixes:** Completed below in **§8** (explicitly labelled **`outcome_informed`**).

---

## 8. Outcome-Informed v2 Model Validation (`#460`)

> **Outcome status: `outcome_informed` (non-confirmatory).** All `#460` model changes were designed and frozen (`arc-loki-freeze-v2.json`, commit `25eed2c`) *after* Gold and Silver outcomes from v1 had been inspected. Every parameter refit and hyperparameter selection in v2 still uses strictly pre-`2023-07-01` data with zero published LUMA labels, and results are reported strictly as **outcome-informed**.

### 8.1 Summary of `#460` Methodology Fixes

1. **Causal activity pruning (`ACTIVITY_WINDOW_DAYS = 365`, Original, outcome-informed):** Both `arc.py` and `loki.py` emit a player on `as_of_date` iff `last_played_day < as_of_date` and `last_played_day >= as_of_date - 365`. Daily snapshot size stabilized from v1's growing `863 → 1,256` players to a flat `605–648` active players across 2021–2025, collapsing `bias_sq` across every arm (Gold `loki`: `15.91 → 5.49`; Gold `loki_no_context`: `29.47 → 6.91`; Gold `arc`: `2.27 → 1.05`; Silver `arc`: `0.024`).
   - **Cold-start side effect (`#468`):** Players returning after >365 days away temporarily fall back to the cold-start prior on their return game before re-entering the active universe on their next game. For `arc`, `actual_established_cold_minute_share` rises from `0.0` (v1 rescore) to `0.00049` (Gold) and `0.00072` (Silver), and `possessions_with_fallback` rises from `4,795` to `6,208` (Gold) and from `3,558` to `4,670` (Silver). This small trade-off is recorded in `arc-loki-methodology.md` §6 (U7).
2. **Strictly out-of-sample pre-2023 LOKI covariant vs. diagonal check:** For each pre-cutoff target season $s_t$, `pop_mean`, `within_var`, $\Sigma_{\text{cov}}$, $\Sigma_{\text{diag}}$, and `half_lives` are fit strictly on seasons $< s_t$. Out-of-sample standardized next-season subskill MSE is **`0.8449` (covariant) vs. `0.9220` (diagonal)** (`−8.36%`, `cov_beats_diag_pre2023 = true`), honestly higher than v1's in-sample `0.7057` vs. `0.7580` while confirming the subskill-level advantage.
3. **Matched ablation arms:**
   - All 4 LOKI arms (`loki`, `loki_diag`, `loki_no_aging`, `loki_no_context`) fit their own pre-cutoff prior scales $(s_O, s_D)$ identically (`loki`: `0.792 / 1.113`, `loki_diag`: `0.816 / 1.108`, `loki_no_aging`: `0.760 / 1.147`, `loki_no_context`: `0.794 / 1.173`).
   - `arc_box_reg` regresses on zero-prior RAPM at dev-selected $(\lambda_O^*, \lambda_D^*) = (2000, 8000)$, selects its own pre-2023 `(h_box=6.0, k_box=500.0)` on identical dev checkpoints (`dev_mse = 14075.12` vs. `arc`'s `14076.88`), and jointly fits its own prior scales (`s_O = 1.749, s_D = 3.548` vs. `arc`'s `1.463 / 2.329`).
4. **LOKI spec alignment & derived constants:** Implemented `team_pace` as the 3rd context feature (`[teammate_fga_100, teammate_3pa_100, team_pace]`), derived `league_opp_fga_100 = 89.68` and `foul_ft_share = 0.644` empirically from pre-cutoff counts (replacing hardcoded `88.0` and `0.25`), and registered all remaining empirical Bayes constants (`MIN_EXPOSURE_100 = 4.0`, `NOISE_DEBIAS_FRAC = 0.5`, `NOISE_DIAG_FLOOR = 0.15`, `AGING_RIDGE = 50.0`, `CONTEXT_RIDGE = 500.0`, `CONTEXT_WINDOW_DAYS = 180`, aging on prior mean only) in `arc-loki-methodology.md` §5–§6.
5. **Extended pre-2023 ARC grids:** `h_lineup = 1.5` is now interior (`{0.75, 1.0, 1.5, 2.0, 3.0}`), while `h_box = 1.5` and `k_ebv = 4000` remain at the extended grid boundary (recorded limitation).
6. **Carry-forward metadata & tests:** Fixed `fit_through` on carried-forward rows to `src_d - 1 day` and expanded ARC/LOKI unit tests from 12 to 18 passing tests.

### 8.2 Outcome-Informed v2 Shared M11 Leaderboards

#### `outer_gold_2023_25` (*outcome-informed*, 2023–25)

| Model | Poss MSE (`matched`) | `var_mse` | `bias_sq` | Poss MSE (`calibrated`) | Proj RMSE | Proj LL | Actual RMSE |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `darko_dpm` | 14267.50 | **14255.76** | 11.743 | **14256.41** | 14.0610 | 0.6075 | **13.8946** |
| **`arc` (v2)** | **14258.46** | 14257.41 | **1.048** | 14258.16 | 14.0310 | **0.6060** | 13.9422 |
| `arc_unit_scale` (v2) | 14258.92 | 14257.66 | 1.258 | 14258.88 | 14.0467 | 0.6063 | 13.9664 |
| `arc_box_reg` (v2) | 14261.17 | 14257.10 | 4.074 | 14259.11 | 14.0558 | 0.6077 | 13.9502 |
| `loki_no_aging` (v2) | 14263.26 | 14258.61 | 4.644 | 14259.65 | 14.0723 | 0.6090 | 14.0069 |
| **`loki` (v2)** | 14264.28 | 14258.79 | 5.491 | 14259.78 | 14.0720 | 0.6090 | 14.0232 |
| `loki_no_context` (v2) | 14265.72 | 14258.80 | 6.912 | 14260.25 | 14.0448 | 0.6073 | 13.9843 |
| `loki_diag` (v2) | 14266.49 | 14259.10 | 7.392 | 14260.25 | 14.0686 | 0.6089 | 14.0085 |
| `openrapm` | 14274.46 | 14260.25 | 14.211 | 14260.40 | **14.0096** | 0.6065 | 13.9753 |
| `lebron` | 14263.13 | 14258.89 | 4.236 | 14261.68 | 14.0552 | 0.6086 | 14.0646 |
| `ei_daily` | 14259.29 | 14258.02 | 1.274 | 14262.74 | 14.0862 | 0.6078 | 14.0056 |

#### `silver_2025_26` (*outcome-informed*, 2025–26)

| Model | Poss MSE (`matched`) | `var_mse` | `bias_sq` | Poss MSE (`calibrated`) | Proj RMSE | Proj LL | Actual RMSE |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `openrapm` | 14293.43 | 14283.32 | 10.105 | **14284.26** | **14.4334** | **0.5870** | **14.2618** |
| `darko_dpm` | 14290.49 | 14283.17 | 7.318 | 14285.51 | 14.7287 | 0.6073 | 14.4502 |
| `lebron` | 14286.07 | 14283.21 | 2.859 | 14287.36 | 14.6739 | 0.6032 | 14.5358 |
| **`arc` (v2)** | 14283.27 | 14283.24 | 0.024 | 14287.42 | 14.6844 | 0.6046 | 14.4803 |
| `arc_unit_scale` (v2) | 14283.83 | 14283.82 | **0.008** | 14288.39 | 14.6881 | 0.6052 | 14.5049 |
| `arc_box_reg` (v2) | **14282.93** | **14282.30** | 0.627 | 14289.31 | 14.7231 | 0.6078 | 14.4493 |
| `loki_no_aging` (v2) | 14285.08 | 14284.45 | 0.625 | 14290.13 | 14.7499 | 0.6084 | 14.5597 |
| **`loki` (v2)** | 14285.38 | 14284.52 | 0.859 | 14290.34 | 14.7418 | 0.6082 | 14.5609 |
| `loki_diag` (v2) | 14286.63 | 14284.87 | 1.752 | 14290.98 | 14.7312 | 0.6077 | 14.5450 |
| `loki_no_context` (v2) | 14285.77 | 14284.35 | 1.421 | 14291.31 | 14.6818 | 0.6053 | 14.4835 |
| `ei_daily` | 14285.35 | 14284.97 | 0.380 | 14292.18 | 14.7528 | 0.6111 | 14.5789 |

### 8.3 Outcome-Informed v2 Mechanism Ablations (Paired 95% Game-Clustered CIs)

| Pair | Gold Calibrated Poss | Silver Calibrated Poss | Gold Demeaned Poss | Silver Demeaned Poss | Gold Proj RMSE | Silver Proj RMSE |
| --- | --- | --- | --- | --- | --- | --- |
| `arc − arc_box_reg` | `−0.95 [−2.44, +0.58]` | `−1.89 [−4.08, +0.31]` | `+0.32 [−1.21, +1.80]` | `+0.94 [−1.14, +3.14]` | `−0.0248 [−0.0722, +0.0247]` | `−0.0388 [−0.1074, +0.0332]` |
| `arc_unit_scale − arc_box_reg` | `−0.23 [−1.56, +1.07]` | `−0.92 [−2.79, +1.02]` | `+0.57 [−0.76, +1.83]` | `+1.52 [−0.34, +3.43]` | `−0.0091 [−0.0468, +0.0303]` | `−0.0350 [−0.0865, +0.0170]` |
| `arc − arc_unit_scale` | `−0.72 [−1.57, +0.11]` | `−0.97 [−2.34, +0.47]` | `−0.25 [−1.10, +0.56]` | `−0.58 [−1.91, +0.81]` | `−0.0157 [−0.0360, +0.0045]` | `−0.0037 [−0.0350, +0.0297]` |
| `loki − loki_diag` | **`−0.48 [−0.84, −0.14]`** | **`−0.65 [−1.16, −0.15]`** | `−0.31 [−0.66, +0.02]` | `−0.35 [−0.87, +0.15]` | `+0.0034 [−0.0031, +0.0095]` | `+0.0106 [+0.0010, +0.0196]` |
| `loki − loki_no_aging` | `+0.13 [−0.08, +0.33]` | `+0.21 [−0.11, +0.54]` | `+0.17 [−0.03, +0.37]` | `+0.07 [−0.24, +0.39]` | `−0.0003 [−0.0048, +0.0039]` | `−0.0081 [−0.0145, −0.0012]` |
| `loki − loki_no_context` | `−0.47 [−1.04, +0.10]` | `−0.97 [−1.85, −0.04]` | `−0.02 [−0.55, +0.52]` | `+0.17 [−0.69, +1.10]` | `+0.0272 [−0.0010, +0.0563]` | `+0.0600 [+0.0155, +0.1051]` |
| `loki − arc` | `+1.61 [+0.44, +2.80]` | `+2.92 [+1.13, +4.82]` | `+1.37 [+0.17, +2.57]` | `+1.28 [−0.45, +3.06]` | `+0.0410 [+0.0006, +0.0845]` | `+0.0574 [−0.0029, +0.1197]` |

- **Next-season independent zero-prior RAPM (2022→2023, 2023→2024):** `arc_box_reg` (`mean_r = 0.5013`, `RMSE = 2.714`) > `arc_unit_scale` (`0.4902`, `2.172`) > `arc` (`0.4556`, `2.902`) > `loki_no_aging` (`0.4384`) > `loki` (`0.4364`) > `loki_diag` (`0.4352`) > `loki_no_context` (`0.4319`). *Caveat:* this test favours `arc_box_reg` by construction because `arc_box_reg`'s prior is regressed directly on zero-prior RAPM targets, whereas `arc`'s EBV prior is bottom-up play-by-play valuation.
- **Rookie / low-minute slices (point `var_mse`, no paired slice CIs in M11):** On Gold, `arc_box_reg` (`14196.56` rookie, `14288.39` low-minute) and `arc` (`14197.01` / `14289.05`) both outperform `loki` (`14198.79` / `14290.23`) and `loki_diag` (`14199.19` / `14290.61`); same pattern on Silver (`arc` `14263.60` rookie vs. `loki` `14266.13`).

### 8.4 Outcome-Informed v2 Verdicts & M12 Recommendation

1. **Bottom-up EBV prior (`arc` v2 vs. matched `arc_box_reg`) — PARITY ON ACCURACY, SUPERIOR EXPLAINABILITY:** Achieves statistical parity with matched `arc_box_reg` on possessions (calibrated `−0.95 [−2.44, +0.58]` Gold / `−1.89 [−4.08, +0.31]` Silver; demeaned `+0.32` / `+0.94`, all CIs span zero) and games (projected `−0.0248` / `−0.0388`, CIs span zero), strong Gold projected-game accuracy (`RMSE = 14.0310`, `LL = 0.6060`), and exact `< 1e-9` 8-leaf additive explainability. **Eligible for M12 ensemble consideration** on an **outcome-informed** basis (not confirmatory).
2. **Covariant cross-skill shrinkage (`loki` vs. `loki_diag`) — MIXED (HELPS SUBSKILLS & CALIBRATED POSSESSIONS, HURTS SILVER GAMES):** Beats diagonal on strictly out-of-sample pre-2023 subskills (`0.8449` vs. `0.9220`) and calibrated possessions (`−0.48 [−0.84, −0.14]` Gold / `−0.65 [−1.16, −0.15]` Silver; demeaned CIs span zero), but significantly **hurts** Silver projected game RMSE (`+0.0106 [+0.0010, +0.0196]`) and actual-minutes game RMSE on both cohorts (`+0.0147` Gold / `+0.0159` Silver).
3. **LOKI aging (`loki` vs. `loki_no_aging`) — NULL TO SLIGHTLY HARMFUL:** Every calibrated and demeaned possession interval and the Gold projected-game intervals span zero (Gold calibrated `+0.13 [−0.08, +0.33]`, Silver calibrated `+0.21 [−0.11, +0.54]`, Gold projected RMSE `−0.0003 [−0.0048, +0.0039]`); Silver projected RMSE slightly favours aging (`−0.0081 [−0.0145, −0.0012]`), while Gold actual-minutes RMSE (`+0.0163 [+0.0107, +0.0219]`), Gold actual-minutes log loss (`+0.0006 [+0.0003, +0.0009]`), and Gold matched possessions (`+1.02 [+0.77, +1.26]`) are slightly worse with it. Consistent with aging shifting only the prior mean.
4. **LOKI team context (`loki` vs. `loki_no_context`) — MIXED / HURTS GAMES:** Helps Silver calibrated possessions (`−0.97 [−1.85, −0.04]`; Gold `−0.47 [−1.04, +0.10]`; demeaned CIs span zero on both cohorts), but **significantly hurts** Silver projected game RMSE (`+0.0600 [+0.0155, +0.1051]`), is borderline harmful on Gold projected game RMSE (`+0.0272 [−0.0010, +0.0563]`), and significantly hurts actual-minutes game RMSE on both cohorts (`+0.0389` Gold, `+0.0774` Silver).
5. **LOKI vs. ARC (`loki` vs. `arc`) — FALSIFIED (DOES NOT ADVANCE TO M12):** `loki` has worse point estimates than `arc` on every M11 metric, with 95% CIs excluding zero on Gold calibrated possessions (`+1.61 [+0.44, +2.80]`), Silver calibrated possessions (`+2.92 [+1.13, +4.82]`), Gold demeaned possessions (`+1.37 [+0.17, +2.57]`), Gold projected game RMSE (`+0.0410 [+0.0006, +0.0845]`), and actual-minutes game RMSE (`+0.0810` Gold / `+0.0806` Silver). On Silver demeaned possessions (`+1.28 [−0.45, +3.06]`) and Silver projected game RMSE (`+0.0574 [−0.0029, +0.1197]`), point estimates favour `arc` while 95% CIs span zero. **LOKI does not advance to M12.**

### 8.5 Clean-Worktree Replay Verification (`#468`, 2026-12-09)

Because the original `#460` `arc_v2` and `loki_v2` builds ran from uncommitted working-tree edits prior to commit `25eed2c`, both builds were replayed cleanly from a detached git worktree checked out at `25eed2c` (`PYTHONPATH=/tmp/bil-468-replay-25eed2c/src`, writing to separate directories `data/processed/arc_loki/arc_v2_replay_25eed2c` and `data/processed/arc_loki/loki_v2_replay_25eed2c` without overwriting `arc_v2/` or `loki_v2/`):

- **`arc_v2` replay (`506.1 s`, `peak_rss = 3165.2 MiB`):** **39 / 39** artifact SHA-256 digests match `data/processed/arc_loki/arc_v2/manifest.json` identically (`0` diffs; `dev_selection.json` `2711c386...`, all 8 descriptive Parquets, and all 30 as-of ratings/heads Parquets).
- **`loki_v2` replay (`834.4 s`, `peak_rss = 3427.2 MiB`):** **41 / 41** artifact SHA-256 digests match `data/processed/arc_loki/loki_v2/manifest.json` identically (`0` diffs; `loki_fit.json` `316a3e6a...`, and all 40 as-of ratings/heads Parquets).
- **Conclusion:** All **80 / 80** frozen v2 artifacts are byte-for-byte reproduced by the committed code at `25eed2c`; no v3 rescore is required. Going forward, `arc.py` and `loki.py` record `code_sha256` and `git_head` directly in their build manifests, and `validation.py`'s `write_freeze` refuses to freeze if any build manifest is missing or disagrees with the code hashes on disk.
