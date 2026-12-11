# M11 final supplement v1 (#520)

[Issue #520](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/520) · Corrects and extends the [M11 final study](m11-final-comparative-study.md) (#349, freeze [`m11-final-freeze.json`](m11-final-freeze.json) at `132aed6`) · Results [`m11-final-supplement-v1.json`](m11-final-supplement-v1.json) · Runner `bil.evaluation.m11_final_supplement` · ADR-0073

**Evidence class: Experimental and post hoc.**
- **Exposure.** Every analysis here was specified after the frozen study and its adversarial review had been read. The cohorts are the same inspected cohorts: Gold 2023–25 (previously inspected) and Silver 2025–26 (development-exposed).
- **Nothing refit.** No model, ensemble weight, game head or registered verdict was refit or changed. The supplement reads the fixed pre-2023 game weights and regular-season heads from the frozen outputs and applies them unchanged.
- **Historical record preserved.** The frozen study's freeze, benchmark, analysis and report are unchanged. That includes the historical `signal_correlation` field and the superseded ARC number in the freeze's `mechanisms`.

## Binding and reproduction

The runner refuses to run in any of these cases:
- the source tree is dirty;
- the M11 final freeze manifest, the published report, any model binding in the manifest, the private `benchmark.json`, or the analysis' development weights differ from the frozen study.

It records its own code commit and the hash of every input in `binding`.

**Binding hardened in #522.** The runner at `240aac0`, which produced this JSON, checked the published report only against the freeze digest. It also accepted a private `analysis.json` with a stale benchmark digest or with historical regime blocks removed or altered. From #522 on, the runner refuses to write any output unless all of the following hold:
- the published report and the ARC v3 results match their pinned digests (`e2c3b383…` and `5d48a701…`);
- the analysis' `benchmark_sha256` matches the verified `benchmark.json`;
- the analysis' development, cohort and reproduction records equal the published report's;
- every historical comparison is present, finite and within 1e-9. That is 22 regime blocks × 3 roles × 2 references × 9 arms, or 1,188 pairs.

The #522 replay against the genuine #349 outputs reproduced this supplement's scientific content; see the #522 handoff.

**PULSE rebind (#525).** After `pulse-freeze-v2` (ADR-0074), the live `m11_final.record` validates PULSE against v2. The archived #349 PULSE exports remain bound to v1. The replay therefore calls `m11_final.record(data, historical=True)`. That checks the pinned `pulse-freeze-v1.json` (`9498f663…`), the archived `native.json` receipt and the `current_pulse.parquet` artifact against the committed #349 binding. Live callers keep the v2 `check_freeze` path.

| Check | Result |
| --- | --- |
| Matched possession MSE, every arm, regular season and playoffs | 40 checks against the frozen benchmark |
| Playoff projected- and actual-minutes margin RMSE, every arm | 40 checks |
| Historical per-arm year-to-year correlations and pool sizes | 20 checks |
| **All score checks** | **100 checks, max gap 3.6e-12** |
| Historical `regimes.*.*.versus.*.signal_correlation` recomputed as `prediction_correlation` (every regime, role, reference and arm, regular season and playoffs) | 22 regime blocks, max gap 8.9e-16 |
| Game heads | equal to the published report's `m11.heads` |
| Runtime (from `/usr/bin/time`, not in the JSON) | 46 s, 1.7 GiB peak RSS |

Every number the #520 review reported reproduces exactly:
- OpenRAPM vs DARKO (Gold, `all`): 0.909 / 0.826 / 0.99961;
- the 507- and 517-player panels, with LEBRON 0.777 / 0.738 and EPM v2 0.822 / 0.807;
- the playoff ensemble gains: −0.39 [−6.21, +5.84] and −5.79 [−15.20, +4.59];
- the component swaps: EPM v2 Gold −0.64 [−1.48, +0.17] and PULSE Silver −1.38 [−2.73, +0.05].

## 1. Possession residual correlations and rating disagreement (P1)

The frozen `regimes.*.*.versus.*.signal_correlation` field correlates **full predictions**. Those include the shared level and context offset, so the field overstates how alike two models' ratings are. The supplement reports three correlations and the disagreement separately for every pair of arms, every role (`total`, `offense_only`, `defense_only`), every registered regime, and the playoffs (`cohorts.<cohort>.regimes.<regime>.<role>.<a>__<b>`):

- `rating_signal_correlation`: the correlation of the arms' on-court rating signals, without the shared head.
- `prediction_correlation`: the historical field, kept for continuity.
- `residual_correlation`: the correlation of errors. An error is **actual minus predicted**.
- `mean_disagreement`, `sd_disagreement` and `rms_disagreement`: the first arm's signal minus the second's, in points per 100 possessions.

**Reading.**
- Residual correlations are at least 0.998 for every pair, role and regime (0.999 or more on `all`), because possession outcome noise dominates. So residual correlation is not a useful measure of model diversity at possession level. Diversity has to be read from rating correlation and disagreement, and from the meta-ensemble tests in the frozen study.
- On rating signals, the frozen study's "two paradigms" reading holds, at lower levels than the historical field implied. Against DARKO, the box-prior cluster (`epm_v2`, `ei_daily`, `current_pulse`, `arc`) correlates at 0.93–0.96 in Gold and 0.92–0.95 in Silver. `lebron`, `openrapm`, `pipm_classic` and `bpm_bpm2` correlate at 0.80–0.84 in Gold and 0.81–0.84 in Silver.
- Defensive rating correlations with DARKO are lower than offensive ones for every arm in Gold, and for every arm except `arc` in Silver (0.933 vs 0.929).
- RMS disagreement with DARKO is *larger* on offense than on defense, in points per 100 possessions:
  - Gold: 7 of 9 arms (`lebron` ties at 2.88, and `pipm_classic` is 3.46 on defense against 3.21 on offense);
  - Silver: all 9.

  So the frozen study's "defense is where models disagree most" holds for correlation, not for disagreement in points. Defensive ratings vary less, and they also correlate less with DARKO (Inferred).

**outer_gold_2023_25, regime `all`, versus `darko_dpm`** (rating = rating-signal correlation; pred = historical full-prediction field; resid = residual correlation; RMS = RMS rating disagreement, points per 100)

| Arm | Total rating / pred / resid / RMS | Offense rating / RMS | Defense rating / RMS |
| --- | --- | --- | --- |
| `epm_v2` | 0.949 / 0.975 / 0.99991 / 2.39 | 0.956 / 3.20 | 0.924 / 1.61 |
| `ei_daily` | 0.933 / 0.968 / 0.99988 / 2.94 | 0.939 / 3.62 | 0.912 / 1.45 |
| `lebron` | 0.795 / 0.885 / 0.99951 / 3.97 | 0.846 / 2.88 | 0.749 / 2.88 |
| `openrapm` | 0.826 / 0.909 / 0.99961 / 3.37 | 0.879 / 2.67 | 0.746 / 1.94 |
| `pipm_classic` | 0.820 / 0.875 / 0.99924 / 4.73 | 0.884 / 3.21 | 0.718 / 3.46 |
| `bpm_bpm2` | 0.844 / 0.892 / 0.99934 / 4.75 | 0.876 / 3.80 | 0.776 / 2.41 |
| `xpm` | 0.892 / 0.949 / 0.99981 / 3.45 | 0.945 / 4.06 | 0.787 / 2.08 |
| `current_pulse` | 0.955 / 0.975 / 0.99989 / 2.60 | 0.965 / 2.76 | 0.930 / 1.35 |
| `arc` | 0.937 / 0.958 / 0.99979 / 3.42 | 0.950 / 3.75 | 0.918 / 2.09 |

**silver_2025_26, regime `all`, versus `darko_dpm`** (rating = rating-signal correlation; pred = historical full-prediction field; resid = residual correlation; RMS = RMS rating disagreement, points per 100)

| Arm | Total rating / pred / resid / RMS | Offense rating / RMS | Defense rating / RMS |
| --- | --- | --- | --- |
| `epm_v2` | 0.937 / 0.969 / 0.99989 / 2.58 | 0.943 / 3.41 | 0.930 / 1.73 |
| `ei_daily` | 0.922 / 0.964 / 0.99988 / 2.81 | 0.922 / 3.77 | 0.918 / 1.76 |
| `lebron` | 0.809 / 0.891 / 0.99955 / 3.73 | 0.854 / 2.85 | 0.778 / 2.64 |
| `openrapm` | 0.828 / 0.895 / 0.99947 / 3.93 | 0.890 / 2.94 | 0.746 / 2.82 |
| `pipm_classic` | 0.826 / 0.876 / 0.99929 / 4.51 | 0.884 / 3.34 | 0.746 / 3.31 |
| `bpm_bpm2` | 0.840 / 0.885 / 0.99931 / 4.56 | 0.882 / 3.76 | 0.795 / 2.40 |
| `xpm` | 0.884 / 0.947 / 0.99982 / 3.53 | 0.920 / 4.20 | 0.852 / 1.95 |
| `current_pulse` | 0.954 / 0.973 / 0.99989 / 2.81 | 0.961 / 3.16 | 0.940 / 1.54 |
| `arc` | 0.918 / 0.944 / 0.99974 / 3.95 | 0.929 / 4.08 | 0.933 / 2.27 |

**outer_gold_2023_25_playoffs, regime `all`, versus `darko_dpm`** (rating = rating-signal correlation; pred = historical full-prediction field; resid = residual correlation; RMS = RMS rating disagreement, points per 100)

| Arm | Total rating / pred / resid / RMS | Offense rating / RMS | Defense rating / RMS |
| --- | --- | --- | --- |
| `epm_v2` | 0.962 / 0.985 / 0.99995 / 2.37 | 0.974 / 3.46 | 0.939 / 1.55 |
| `ei_daily` | 0.940 / 0.977 / 0.99993 / 3.15 | 0.949 / 4.42 | 0.925 / 1.69 |
| `lebron` | 0.809 / 0.897 / 0.99956 / 4.26 | 0.880 / 2.66 | 0.777 / 3.50 |
| `openrapm` | 0.849 / 0.933 / 0.99974 / 2.70 | 0.910 / 2.12 | 0.749 / 2.01 |
| `pipm_classic` | 0.861 / 0.916 / 0.99957 / 3.79 | 0.925 / 3.01 | 0.768 / 2.64 |
| `bpm_bpm2` | 0.852 / 0.917 / 0.99959 / 4.14 | 0.883 / 3.35 | 0.819 / 1.91 |
| `xpm` | 0.875 / 0.953 / 0.99985 / 3.90 | 0.948 / 5.08 | 0.748 / 2.31 |
| `current_pulse` | 0.960 / 0.981 / 0.99992 / 2.33 | 0.972 / 2.54 | 0.942 / 1.11 |
| `arc` | 0.931 / 0.962 / 0.99984 / 3.44 | 0.952 / 3.44 | 0.922 / 1.63 |

**silver_2025_26_playoffs, regime `all`, versus `darko_dpm`** (rating = rating-signal correlation; pred = historical full-prediction field; resid = residual correlation; RMS = RMS rating disagreement, points per 100)

| Arm | Total rating / pred / resid / RMS | Offense rating / RMS | Defense rating / RMS |
| --- | --- | --- | --- |
| `epm_v2` | 0.950 / 0.978 / 0.99992 / 3.03 | 0.971 / 3.69 | 0.935 / 1.55 |
| `ei_daily` | 0.939 / 0.974 / 0.99991 / 2.95 | 0.939 / 4.42 | 0.933 / 2.08 |
| `lebron` | 0.848 / 0.905 / 0.99953 / 3.80 | 0.895 / 2.83 | 0.801 / 2.86 |
| `openrapm` | 0.857 / 0.915 / 0.99958 / 3.44 | 0.914 / 2.35 | 0.821 / 2.51 |
| `pipm_classic` | 0.871 / 0.907 / 0.99945 / 4.08 | 0.937 / 2.65 | 0.784 / 2.89 |
| `bpm_bpm2` | 0.840 / 0.901 / 0.99946 / 4.40 | 0.890 / 3.36 | 0.751 / 2.41 |
| `xpm` | 0.911 / 0.967 / 0.99989 / 3.67 | 0.930 / 4.84 | 0.855 / 1.99 |
| `current_pulse` | 0.955 / 0.977 / 0.99990 / 2.67 | 0.968 / 2.79 | 0.943 / 1.30 |
| `arc` | 0.907 / 0.940 / 0.99972 / 4.75 | 0.947 / 3.86 | 0.925 / 2.29 |

**Total rating disagreement by regime** (RMS, against DARKO). Disagreement is stable across regimes. In Gold, it is widest for `pipm_classic` and `bpm_bpm2` in `starter_heavy`, `established` and `clutch` lineups, and narrowest for `epm_v2` and `current_pulse`. Every pair, role and reference is in the JSON.

**outer_gold_2023_25: total RMS rating disagreement with `darko_dpm` by regime** (points per 100)

| Regime | Poss. | `epm_v2` | `ei_daily` | `lebron` | `openrapm` | `pipm_classic` | `bpm_bpm2` | `xpm` | `current_pulse` | `arc` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| all | 418,479 | 2.39 | 2.94 | 3.97 | 3.37 | 4.73 | 4.75 | 3.45 | 2.60 | 3.42 |
| bench_heavy | 139,673 | 2.51 | 2.87 | 3.96 | 3.60 | 4.51 | 4.21 | 3.42 | 2.70 | 3.39 |
| blowout | 43,730 | 2.69 | 3.06 | 4.02 | 4.11 | 4.74 | 4.83 | 3.28 | 2.62 | 3.36 |
| clutch | 5,400 | 2.34 | 3.01 | 3.92 | 3.44 | 5.04 | 5.17 | 3.57 | 2.60 | 3.48 |
| def_specialist | 134,288 | 2.33 | 2.87 | 4.13 | 3.27 | 4.74 | 4.95 | 3.48 | 2.69 | 3.93 |
| established | 184,442 | 2.23 | 2.87 | 4.04 | 3.31 | 4.99 | 5.02 | 3.54 | 2.65 | 3.41 |
| low_minute | 256,961 | 2.43 | 2.93 | 3.93 | 3.36 | 4.43 | 4.51 | 3.43 | 2.66 | 3.41 |
| rookie | 234,037 | 2.50 | 2.99 | 3.92 | 3.42 | 4.52 | 4.54 | 3.38 | 2.56 | 3.43 |
| starter_heavy | 31,323 | 2.29 | 3.08 | 4.06 | 3.83 | 5.35 | 5.68 | 3.31 | 2.23 | 3.29 |
| traded | 130,703 | 2.40 | 3.02 | 3.85 | 3.12 | 3.61 | 4.42 | 3.48 | 2.76 | 3.45 |

**silver_2025_26: total RMS rating disagreement with `darko_dpm` by regime** (points per 100)

| Regime | Poss. | `epm_v2` | `ei_daily` | `lebron` | `openrapm` | `pipm_classic` | `bpm_bpm2` | `xpm` | `current_pulse` | `arc` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| all | 210,318 | 2.58 | 2.81 | 3.73 | 3.93 | 4.51 | 4.56 | 3.53 | 2.81 | 3.95 |
| bench_heavy | 106,751 | 2.66 | 2.84 | 3.84 | 4.02 | 4.34 | 4.37 | 3.53 | 2.95 | 3.88 |
| blowout | 24,345 | 2.71 | 2.87 | 3.82 | 4.59 | 4.60 | 4.99 | 3.42 | 2.81 | 3.81 |
| clutch | 2,701 | 2.58 | 2.86 | 3.64 | 3.95 | 5.03 | 4.67 | 3.69 | 2.89 | 4.15 |
| def_specialist | 66,607 | 2.62 | 2.80 | 3.93 | 3.80 | 4.96 | 4.73 | 3.53 | 3.08 | 4.91 |
| established | 83,167 | 2.55 | 2.78 | 3.86 | 3.91 | 4.69 | 4.71 | 3.57 | 2.91 | 4.21 |
| low_minute | 157,805 | 2.59 | 2.82 | 3.72 | 3.96 | 4.26 | 4.50 | 3.53 | 2.87 | 3.91 |
| rookie | 127,151 | 2.60 | 2.83 | 3.65 | 3.95 | 4.39 | 4.47 | 3.50 | 2.75 | 3.77 |
| starter_heavy | 3,819 | 2.33 | 2.41 | 3.48 | 4.16 | 5.03 | 5.94 | 3.42 | 1.96 | 3.76 |
| traded | 51,482 | 2.61 | 2.81 | 3.73 | 3.57 | 3.41 | 4.42 | 3.64 | 2.88 | 3.90 |

## 2. Year-to-year stability on a common player panel (P2)

The frozen study took each arm's year-to-year correlation on that arm's own intersection of consecutive end-of-regular-season snapshots. Pool sizes therefore ranged from 507 (`arc`) to 2,154 (`lebron`), so the arms were not compared on the same players. The common panel is the set of players that all ten arms rate at both endpoints. It equals ARC's own pool (507 and 517 players), because ARC's 365-day activity rule is the strictest. So the panel is set by ARC's coverage, and ARC's values are unchanged by construction. A larger pool does not always flatter an arm: `epm_v2` and, in 2024→25, `ei_daily` are *more* stable on the common panel. The per-arm values are kept as a coverage diagnostic, and they reproduce the frozen ones exactly.

**2023→2024: common panel of 507 players**

| Rank | Arm | Common-panel total r | O r | D r | Per-arm r (historical) | Per-arm players |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | `current_pulse` | 0.919 | 0.919 | 0.911 | 0.925 | 664 |
| 2 | `arc` | 0.910 | 0.857 | 0.925 | 0.910 | 507 |
| 3 | `darko_dpm` | 0.900 | 0.902 | 0.886 | 0.927 | 1,071 |
| 4 | `xpm` | 0.841 | 0.895 | 0.778 | 0.845 | 926 |
| 5 | `pipm_classic` | 0.826 | 0.846 | 0.766 | 0.835 | 583 |
| 6 | `epm_v2` | 0.822 | 0.808 | 0.767 | 0.791 | 926 |
| 7 | `ei_daily` | 0.807 | 0.801 | 0.746 | 0.818 | 600 |
| 8 | `bpm_bpm2` | 0.802 | 0.818 | 0.763 | 0.820 | 583 |
| 9 | `lebron` | 0.777 | 0.784 | 0.788 | 0.889 | 2,051 |
| 10 | `openrapm` | 0.714 | 0.738 | 0.638 | 0.718 | 583 |

**2024→2025: common panel of 517 players**

| Rank | Arm | Common-panel total r | O r | D r | Per-arm r (historical) | Per-arm players |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | `current_pulse` | 0.924 | 0.922 | 0.909 | 0.932 | 695 |
| 2 | `arc` | 0.917 | 0.862 | 0.916 | 0.917 | 517 |
| 3 | `darko_dpm` | 0.869 | 0.864 | 0.877 | 0.911 | 1,174 |
| 4 | `xpm` | 0.856 | 0.895 | 0.779 | 0.857 | 971 |
| 5 | `epm_v2` | 0.807 | 0.806 | 0.772 | 0.690 | 970 |
| 6 | `pipm_classic` | 0.806 | 0.835 | 0.738 | 0.816 | 577 |
| 7 | `bpm_bpm2` | 0.794 | 0.800 | 0.734 | 0.811 | 577 |
| 8 | `ei_daily` | 0.793 | 0.790 | 0.749 | 0.768 | 636 |
| 9 | `lebron` | 0.738 | 0.760 | 0.751 | 0.881 | 2,154 |
| 10 | `openrapm` | 0.679 | 0.714 | 0.578 | 0.676 | 577 |

**Revised stability takeaway.**
- On the same players, the daily box-prior models are the most stable in both transitions: `current_pulse` (0.919, 0.924), `arc` (0.910, 0.917) and `darko_dpm` (0.900, 0.869). `xpm` is next (0.841, 0.856).
- **LEBRON falls from 0.889 / 0.881 to 0.777 / 0.738**, second-last ahead of only `openrapm`. Its historical figure came from a pool about four times larger, mostly of players outside the panel (Inferred).
- **EPM v2 rises from 0.791 / 0.690 to 0.822 / 0.807**, overtaking LEBRON in both transitions.
- `openrapm` is the least stable on either panel.
- Stability is not accuracy. The more stable models are not the ones with the best next-season RAPM correlation: `xpm` and `pipm_classic` lead there, on a common panel in the frozen study.

## 3. Playoff game ensemble tests and game-error correlations (P2)

Plan §5 lists playoffs for the meta-ensemble tests. The frozen study ran them on playoff possessions only. Here, the fixed pre-2023 projected-game weights (`analysis.development.game_weights`) and the regular-season heads are applied unchanged to held-checkpoint playoff inputs, exactly as `m11_run` builds them. Every arm's playoff margin RMSE reproduces the frozen benchmark.

**outer_gold_2023_25 playoffs: 166 games, 20 ISO weeks** (projected margin MSE; game-clustered intervals; week-clustered intervals for `all − base` only, all in the JSON)

| X | Increment `base+X − base` | Unique `all − all−X` |
| --- | ---: | ---: |
| `epm_v2` | — (base) | +0.46 [-0.51, +1.45] |
| `ei_daily` | **+1.06 [+0.28, +1.87]** | **-0.38 [-0.68, -0.09]** |
| `darko_dpm` | — (base) | **+0.94 [+0.39, +1.53]** |
| `lebron` | +1.28 [-3.79, +6.76] | +0.42 [-0.08, +0.95] |
| `openrapm` | +0.72 [-4.80, +6.23] | -0.44 [-3.11, +2.34] |
| `pipm_classic` | +0.06 [-0.13, +0.23] | +0.35 [-0.21, +0.95] |
| `bpm_bpm2` | +0.15 [-1.90, +2.39] | -0.16 [-0.50, +0.20] |
| `xpm` | -1.83 [-6.20, +2.44] | -1.43 [-3.14, +0.15] |
| `current_pulse` | +0.40 [-0.04, +0.88] | +0.11 [-0.05, +0.27] |
| `arc` | +0.13 [-0.20, +0.47] | +0.30 [-0.99, +1.69] |

`all − base`: -0.39 [-6.21, +5.84]; week-clustered -0.39 [-4.27, +4.27].

**silver_2025_26 playoffs: 85 games, 9 ISO weeks** (projected margin MSE; game-clustered intervals; week-clustered intervals for `all − base` only, all in the JSON)

| X | Increment `base+X − base` | Unique `all − all−X` |
| --- | ---: | ---: |
| `epm_v2` | — (base) | -1.55 [-3.59, +0.50] |
| `ei_daily` | -1.45 [-3.70, +0.69] | +0.59 [-0.21, +1.41] |
| `darko_dpm` | — (base) | +0.25 [-0.63, +1.15] |
| `lebron` | +1.37 [-3.96, +6.96] | **+0.99 [+0.44, +1.58]** |
| `openrapm` | -2.67 [-11.73, +6.91] | +1.52 [-3.52, +7.01] |
| `pipm_classic` | -0.12 [-0.42, +0.20] | -0.75 [-1.93, +0.26] |
| `bpm_bpm2` | **-4.94 [-9.64, -0.85]** | **-0.88 [-1.53, -0.33]** |
| `xpm` | -4.69 [-9.95, +0.20] | **-4.40 [-7.85, -1.12]** |
| `current_pulse` | **+0.63 [+0.13, +1.21]** | **+0.22 [+0.04, +0.42]** |
| `arc` | -0.29 [-0.58, +0.00] | **-1.73 [-3.08, -0.37]** |

`all − base`: -5.79 [-15.20, +4.59]; week-clustered **-5.79 [-14.23, -0.30]**.

- outer_gold_2023_25 playoffs, projected-minutes game-error correlation: min 0.976, max 1.000 (full 10×10 matrix in the JSON).

- outer_gold_2023_25 playoffs, actual-minutes game-error correlation: min 0.977, max 0.999 (full 10×10 matrix in the JSON).

- silver_2025_26 playoffs, projected-minutes game-error correlation: min 0.977, max 0.999 (full 10×10 matrix in the JSON).

- silver_2025_26 playoffs, actual-minutes game-error correlation: min 0.961, max 0.999 (full 10×10 matrix in the JSON).

**Reading.**
- **No gain shown.** The full ensemble's playoff gain over DARKO+EPM v2 is inconclusive in both cohorts on the registered game-clustered interval.
- **The Silver week interval should not be used.** It excludes 0, but Silver has only 9 playoff weeks (Gold has 20), so it is not reliable.
- **Signs of fit, too few games.** A few increments and unique contributions are significant, for example `bpm_bpm2` in Silver and `xpm` unique in Silver. But 166 and 85 games cannot support a playoff-specific verdict, and the playoff tests decide nothing under plan §6.
- **Game errors.** Playoff game-error correlations are at least 0.96 for every pair. As in the regular season, shared game noise dominates.

## 4. ARC mechanism evidence (P2)

The frozen freeze, `MECHANISMS` constant and report attach the superseded ARC v1 rescore, `arc − arc_box_reg` calibrated +0.65 [−0.83, +2.06], to the ARC v2 arm. The supplement's `arc_mechanism_correction` replaces it with the v2 result from `arc-loki-validation-v3.json`:

| Cohort | Calibrated | Demeaned (`var_mse`) | Matched |
| --- | --- | --- | --- |
| Gold | -0.95 [-2.44, +0.58] | +0.32 [-1.21, +1.80] | **-2.71 [-4.47, -1.02]** |
| Silver | -1.89 [-4.08, +0.31] | +0.94 [-1.14, +3.14] | +0.34 [-2.05, +2.75] |

Under plan §6 the decisive metric is the Gold calibrated interval. It spans 0, so the ablation is not a gain (`ablation_gain: false`). Because `arc` is orthogonal, the verdict stays **`test_in_m12`**.

The v2 point estimate favours EBV on the calibrated view, but not on the demeaned view. The bold matched-view gain (Gold) carries the per-arm level offset (#403) and is not the decisive metric. The frozen study's sentence that EBV "shows no significant gain" over the box-regression prior still holds.

## 5. Defense: role-only views vs. component swaps

The frozen study's defense finding came from M11's **role-only** view, which zeroes every arm's offense. That shows which defensive ratings fit defensive outcomes best in isolation. It does not show that swapping a defensive component into a working model helps. A **component swap** keeps the reference's offense and replaces only its defense, or the reverse. Deltas below are swapped minus DARKO, so negative favours the swapped component. The level-free `var_mse` column is the reading, because the matched ΔMSE carries each arm's level offset (#403). Swaps by regime are in the JSON.

**outer_gold_2023_25: swap one component into `darko_dpm`** (swapped minus DARKO; negative favours the swapped component; game-clustered)

| Arm | Defense swap Δvar_mse | Defense swap ΔMSE | Offense swap Δvar_mse | Offense swap ΔMSE |
| --- | ---: | ---: | ---: | ---: |
| `epm_v2` | -0.64 [-1.48, +0.17] | **+8.67 [+7.47, +9.79]** | **+1.31 [+0.30, +2.24]** | **-10.15 [-12.40, -7.90]** |
| `ei_daily` | +0.57 [-0.20, +1.36] | **+7.87 [+6.84, +8.90]** | **+2.18 [+1.00, +3.32]** | **-9.52 [-12.12, -7.00]** |
| `lebron` | -0.09 [-1.92, +1.63] | **-7.57 [-9.76, -5.57]** | **+4.08 [+2.09, +6.17]** | **+4.02 [+2.00, +6.14]** |
| `openrapm` | +0.46 [-0.91, +1.85] | **+3.94 [+2.50, +5.41]** | **+3.45 [+1.52, +5.30]** | **+2.56 [+0.65, +4.47]** |
| `pipm_classic` | **+3.29 [+0.74, +5.94]** | **+10.26 [+7.44, +13.12]** | **+6.14 [+3.85, +8.41]** | **+5.52 [+3.13, +8.02]** |
| `bpm_bpm2` | +0.98 [-0.68, +2.55] | **+6.49 [+4.64, +8.21]** | **+7.13 [+4.49, +9.47]** | **+16.73 [+13.82, +19.53]** |
| `xpm` | **-2.32 [-3.56, -1.12]** | **+6.49 [+4.98, +7.98]** | **+2.35 [+1.08, +3.56]** | **-9.33 [-12.29, -6.42]** |
| `current_pulse` | **-1.56 [-2.43, -0.64]** | **+2.12 [+1.14, +3.10]** | **+1.65 [+0.74, +2.56]** | **-9.10 [-11.10, -7.24]** |
| `arc` | **-1.75 [-3.12, -0.49]** | **+5.74 [+4.25, +7.13]** | **+3.69 [+2.49, +4.86]** | **-8.05 [-10.93, -5.48]** |

**silver_2025_26: swap one component into `darko_dpm`** (swapped minus DARKO; negative favours the swapped component; game-clustered)

| Arm | Defense swap Δvar_mse | Defense swap ΔMSE | Offense swap Δvar_mse | Offense swap ΔMSE |
| --- | ---: | ---: | ---: | ---: |
| `epm_v2` | **-1.49 [-2.71, -0.18]** | **+6.49 [+4.72, +8.33]** | +1.33 [-0.07, +2.78] | **-5.83 [-9.29, -2.29]** |
| `ei_daily` | +0.19 [-1.07, +1.53] | **+8.86 [+7.01, +10.76]** | **+2.24 [+0.62, +3.94]** | **-4.62 [-8.54, -0.70]** |
| `lebron` | -1.23 [-3.82, +1.28] | **-6.03 [-8.77, -3.40]** | +2.16 [-0.84, +5.16] | +2.73 [-0.24, +5.79] |
| `openrapm` | **-2.81 [-5.65, -0.06]** | **+4.56 [+1.47, +7.75]** | +2.58 [-0.39, +5.59] | -0.53 [-3.58, +2.61] |
| `pipm_classic` | +1.41 [-2.05, +4.87] | **+7.08 [+3.41, +10.80]** | **+7.20 [+3.99, +10.51]** | **+3.48 [+0.09, +6.99]** |
| `bpm_bpm2` | +0.37 [-1.83, +2.61] | **+5.78 [+3.22, +8.40]** | **+8.37 [+4.39, +12.51]** | **+9.45 [+5.46, +13.68]** |
| `xpm` | **-2.21 [-3.77, -0.71]** | **+4.94 [+2.90, +6.94]** | **+2.68 [+0.82, +4.57]** | -3.43 [-7.61, +1.10] |
| `current_pulse` | -1.38 [-2.73, +0.05] | **+3.01 [+1.41, +4.71]** | +0.05 [-1.19, +1.38] | **-7.23 [-10.52, -4.01]** |
| `arc` | **-2.98 [-5.11, -0.77]** | +2.05 [-0.36, +4.51] | **+3.33 [+1.52, +5.15]** | -3.06 [-7.42, +1.12] |

**Reading.**
- **Defense swaps that help on `var_mse` in both cohorts:** `xpm` (−2.32 Gold, −2.21 Silver) and `arc` (−1.75, −2.98). Their game-clustered intervals lie below 0 in both cohorts.
- **Defense swaps that help in one cohort only:**
  - `current_pulse` is significant in Gold (−1.56) and inconclusive in Silver (−1.38 [−2.73, +0.05]);
  - `epm_v2` is inconclusive in Gold (−0.64 [−1.48, +0.17]) and significant in Silver (−1.49);
  - `openrapm` is significant only in Silver (−2.81).
- **`pipm_classic`'s defense swap is worse in Gold** (+3.29).
- **The reference matters.** With `epm_v2` as the reference, the defensive swaps replicate much less:
  - `xpm` is significant in Gold (−1.78 [−2.87, −0.65]) and inconclusive in Silver (−0.80 [−2.34, +0.64]);
  - `arc` is inconclusive in both (−0.97 [−2.10, +0.09] and −1.17 [−2.97, +0.62]);
  - `current_pulse` and `openrapm` are inconclusive in both;
  - DARKO's own defense swapped into EPM v2 is significantly *worse* in both cohorts (+1.08, +1.95).

  So the evidence is that DARKO's defensive component is the weak one, not that `xpm` or `arc` defense is better than every alternative (Inferred).
- **Playoffs.** No `xpm`, `arc`, `current_pulse` or `epm_v2` defensive swap into DARKO is significant in either playoff cohort. Only `lebron` (−8.90 [−18.75, −0.36]), `openrapm` (−9.73 [−18.31, −1.76]) and `bpm_bpm2` (−9.68 [−19.14, −0.14]) are significant, all in the Silver playoffs (85 games).
- **Offense swaps.** No arm's offense improves DARKO's on `var_mse` in either cohort, and most are significantly worse. This agrees with the role-only offense reading.
- **Matched ΔMSE.** Every defensive swap except `lebron`'s *raises* matched ΔMSE, by +2 to +10. That is the per-arm level mismatch between DARKO's offense and another arm's defense (#403), not variance. A real component swap in M12 would need its own level re-centring.

## 6. Updated M12 interpretation

This section supersedes the frozen study's defense reading (Summary item 5 and the defense bullet in "Not mechanisms, but findings for M12") and its stability reading. The registered verdicts in Summary item 6 are unchanged.

- **Defense.**
  - The defense-only role view overstated how far the arms beat DARKO's defense.
  - With DARKO as the reference, `xpm` and `arc` defense improve level-free error in both cohorts, and `epm_v2`, `current_pulse` and `openrapm` do so in one cohort each.
  - With EPM v2 as the reference, only `xpm` in Gold is significantly better.
  - The robust reading is that **DARKO's defensive component is the weak one**; no single alternative defense is better in both references and both cohorts.
  - M12 should test defensive components (`xpm`, `arc` and `epm_v2`-style) as **component swaps with level re-centring** against more than one reference, not infer them from role-only views.
- **Stability.** On a common panel, the daily box-prior models (`current_pulse`, `arc`, `darko_dpm`) are the most stable. LEBRON is the second-least stable, and EPM v2 sits mid-table. M12 stability claims must use a common panel.
- **Playoffs.** Neither the possession nor the game meta-ensemble shows a playoff gain. M12 should not claim playoff improvement from regular-season ensembles.
- **Diversity.** Possession-level residual correlation cannot measure model diversity (≥ 0.998). Use rating-signal correlation, disagreement and the pre-2023 ensemble tests. Defense has lower rating correlation, but offense has larger disagreement in points.
- **ARC EBV.** The verdict is unchanged (*test in M12*), now on the correct v2 evidence.
- **xPM candidates.** The #520 reviewer reported a post hoc check that substituted the frozen xPM ablations into DARKO+EPM v2+xPM and refit on the registered development set. In that check:
  - raw targets worsened possession MSE by +2.72 Gold and +2.36 Silver;
  - possession-tuned weights worsened projected-game margin MSE by +0.64 and +1.28.

  If confirmed, that would support the two xPM *promote* verdicts as M12 candidates: luck-adjusted targets for possessions and future-margin tuning for projected games. **This supplement did not reproduce that check.** It is recorded as reported.

## Limitations

- Every analysis is post hoc on inspected cohorts. None is a confirmatory test.
- The regime masks are the frozen study's.
- Component swaps add two components from different models without re-centring. They show which component fits better; they are not a deployable model.
- The playoff game tests use 166 and 85 games and 20 and 9 ISO weeks. The week-clustered intervals are not reliable.

## Reproduce

Run from a clean checkout of this supplement's code commit (`binding.code_commit` in the JSON), with the frozen #349 private outputs in place:

```sh
python -m bil.evaluation.m11_final_supplement --data data \
  --benchmark data/processed/m11/issue-349-m11-final/m11 \
  --analysis data/processed/m11/issue-349-m11-final/analysis.json \
  --output docs/research/m11-final-supplement-v1.json
```
