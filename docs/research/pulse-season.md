# Season PULSE build (#359, v2 fixes #476)

**Status:** `pulse-season-v4` (#476) supersedes `pulse-season-v3` (#359). It is built and checked, and not yet scored. M11 scoring, the freeze and the ablation verdicts belong to #361.

**Specification:** [pulse-methodology.md](pulse-methodology.md) §3.1–§3.4 and §3.9, as amended at #475 ([ADR-0064](../DECISIONS.md#adr-0064--pulse-amendments-after-the-360-gate-failure-exact-block-filter-mle-and-season-pulse-v2)).

**Aggregates.** No file holds player-level values.
- v4: [pulse-season-v2.json](pulse-season-v2.json), from `scripts/gen_pulse_season_summary.py`, plus the v3/v4 comparison from `scripts/pulse_season_r_season_compare.py`.
- v3: [pulse-season-v1.json](pulse-season-v1.json).

**Build:** `data/processed/pulse-season-v4`, commit `be8280d`, clean tree. The build is private and gitignored.

Every number below comes from BIL's own data. Nothing was fit, tuned or selected against EPM, any published PULSE output, or any 2023+ outcome.

## v4 (#476): what changed and what it did

**Fixes.** Each one follows a #475 amendment:

| Defect in v3 | Fix in v4 |
| --- | --- |
| Target decay counted calendar years, so the missing canonical seasons (2011, 2013 and 2017) removed weight. For example, parent 2014's target had 1.81 effective seasons. | Decay counts canonical seasons (`target_parts`). |
| Every training row carried min(E_i, 10,000): veterans got one unit per season, and heavily shrunk retired targets were included. | Rows need E_i ≥ 1,000. Each player has one budget, min(E_i, 10,000), split over his rows by two-season-half-life recency (`training`). |
| Raw box and context rates carried era drift. | All rate, share and context columns are centered on the season's possession-weighted league mean (`features.season_centered`). |
| Ridge defense α hit the grid ceiling of 1,000. | The grid runs to 100,000. In v4, no fold selects the upper edge. One fold (parent 2019) selects the lower edge, 0.1. The widened range is never used: the largest α chosen is 1,000, once (parent 2018). Otherwise α ≤ 100. |
| The low-exposure blend mixed an uncentered stack with an uncentered rookie mean, putting a 0-minute player at −1.15 O but −0.17 D. | The stack is centered on box possessions, and the rookie mean comes from centered plain fits, before the blend. |
| `season_ratings.parquet` exposed an uncentered prior. | `o_prior_centered` and `d_prior_centered` are exposed. Over all rows, \|o − (o_prior_centered + o_update)\| is at most 8.9e-16, and the d analogue at most 4.4e-16. A unit test covers `decompose`. |

**Falsification (#476): v4 against v3 on the independent target R_season(t).** This is the binding pre-2023 check.
- R_season(t) is season t's plain one-season RAPM (λ 3,000 / 4,500, zero prior, centered on canonical exposure). It shares no stints with any parent's target.
- The prior variants are centered on box possessions.
- Scope: rated seasons 2008–2022 (12 canonical seasons), players with ≥ 100 minutes, weights min(exposure, 10,000).

| Prior (pooled RMSE, O / D) | v3 | v4 |
| --- | --- | --- |
| stack (0.4/0.2/0.2/0.2) | 1.054 / 0.836 | **1.040 / 0.835** |
| ridge + LightGBM | 1.040 / 0.830 | **1.025 / 0.829** |
| ridge | 1.044 / 0.834 | **1.026 / 0.829** |
| LightGBM | 1.111 / 0.872 | 1.101 / 0.876 |
| XGBoost | 1.108 / 0.870 | 1.096 / 0.872 |
| CatBoost | 1.104 / 0.857 | 1.092 / 0.858 |

**Result: the falsification did not fire (Experimental).**
- **Offense.** The v4 stack improves pooled offense RMSE by 0.014 and is better in 11 of 12 seasons.
- **Defense.** It is level: 0.0005 better, and better in 7 of 12 seasons.
- **GBDT defense.** The three GBDT components alone are slightly worse on defense, by 0.001 to 0.004.
- No interval is computed, so the defense change is within noise.
- **Ordering.** The two-model ridge + LightGBM prior still beats the four-model stack on both sides, as it did in v3. The `prior-ridge-lgbm` ablation therefore stays registered for #361.

**The R⁽ᵗ⁺¹⁾ table is not comparable across builds.**
- The #359 continuity table is in the JSON (`falsification`). Its v4 values are higher (stack 1.140 / 0.972 against 1.107 / 0.927).
- v4 changed the target itself for parents 2012 onward: canonical-season decay gives older seasons more weight. So that table compares v3 and v4 priors against different truths.
- **Same-truth check (independent review, read-only).** Scored against the same targets, v4 is better than v3 either way:
  - against v3's calendar-decay targets, v3 1.107 / 0.927 and v4 1.087 / 0.924;
  - against v4's canonical-decay targets, v3 1.158 / 0.974 and v4 1.140 / 0.972.
- On rated seasons 2008–2010, whose R⁽ᵗ⁺¹⁾ is identical in both builds, v4 is slightly worse: 1.067 / 0.972 against 1.063 / 0.962.
- R⁽ᵗ⁺¹⁾ also shares 50–70% of its stints with the parent's own target. That is why #475 added R_season(t) as the binding diagnostic.

**Prior spread.** sd of the ridge prior for players with ≥ 250 minutes, v3 → v4:

| Season | 2005 | 2010 | 2014 | 2018 | 2021 | 2025 |
| --- | --- | --- | --- | --- | --- | --- |
| Offense | 1.24 → 1.16 | 0.99 → 1.00 | **0.66 → 0.78** | 0.72 → 0.83 | 0.80 → 0.87 | 0.85 → 0.96 |
| Defense | 0.65 → 0.59 | 0.54 → 0.52 | 0.48 → 0.51 | 0.42 → 0.48 | **0.38 → 0.45** | **0.36 → 0.45** |

- The 2014 offense collapse and the monotone defense collapse are gone.
- Defense spread runs from 0.45 to 0.54 from 2008 on, apart from the box-only season 2011 (0.62).
- The early in-sample parents (2004–06) narrowed slightly.
- The blended primary prior has sd 0.75 to 1.16 (O) and 0.40 to 0.60 (D) across 2004–2025 (`prior_spread_blended_ge_250_min`).

**Training weights.**
- The retired-player share of training weight is the share on players with no minutes in the parent's last season. For walk-forward parents it is now 6% to 35%; for parent 2023 it is 24%. The figure means nothing for the in-sample parents 2004–06 (0.67 to 0.77), whose "last season" is 2003 and which train on later seasons.
- Parent 2023 has 5,702 rows. The E_i floor removed v3's low-exposure rows (8,628 rows in v3).
- **Rookie means** (centered, parent 2023): −0.62 O and −0.17 D. v3's −0.28 and −0.19 were on an uncentered baseline.
  - A 0-minute player now sits at about −0.66 O and −0.14 D after final centering. The O/D gap remains, but it is now principled. A plain fit's unweighted player mean is 0, while its exposure-weighted mean is positive, so centering on exposure places rookies below average, more so on offense.
  - This is not v1's accident of mismatched baselines.

**REML penalties (primary arm).**
- All 14 windows converged.
- λ_O ranges from 6,159 to 10,694 and λ_D from 5,626 to 9,481.
- 2023+ use window 2020–22: 8,551 / 9,481. v3 had 7,274 / 8,890.

**Stability.** Year-to-year net correlation for the primary arm is 0.639 (v3 0.629), over the same 2,978 pairs. Every arm's figure is in the JSON.

**Checks.**

| Check | Result |
| --- | --- |
| Build `pulse-season-v4` | 1,122 s and peak RSS 3.39 GB. These ran concurrently with the #360 synthetic gate. Commit `be8280d`, clean tree. |
| Determinism | Parent 2022 was refit from scratch. Every ridge, LightGBM, XGBoost and CatBoost component prediction for season 2022 is bit-identical to `priors.parquet` (max \|Δ\| = 0). |
| Full rebuild | `pulse-season-v4-rebuild` was built at commit `635873d`, after the review refactor (`decompose`) and with a clean tree. Every parquet output and `parameters.json` is byte-identical to `pulse-season-v4` (same SHA-256). |
| M11 adapter | `canonical_parquet` and `checked_snapshot` pass for all six model IDs on 2005-11-02, 2021-10-19, 2024-04-14 and 2026-04-12. |
| REML | All windows converged for every arm. |
| Unit tests | `tests/test_pulse_season.py` has 23 tests. The six new ones cover canonical-season decay, one weight budget per player, centering before the blend, feature season-centering, the α grid, and the decomposition identity together with centered plain fits. |

**Unchanged from v3.**
- The ridge's missingness indicator covers the zone group only.
- The in-sample information in early development-period outputs is disclosed below. #475 now excludes dates from 2004-05 to 2010-11 from pre-2023 daily diagnostics.

---

The sections below describe the v3 build (#359). They are kept for provenance, and v4 supersedes their numbers.

## What was built

| Module | Role |
| --- | --- |
| `bil.models.pulse.ridge` | Lineup design, Gram blocks, multi-season Gram sums, the prior-informed two-penalty ridge, and REML (σ² profiled, Nelder–Mead on log λ). |
| `bil.models.pulse.features` | The 50 box and shot-zone features per player-season (§3.3, amended). |
| `bil.models.pulse.prior` | Player-grouped 5-fold cross-fitting of Ridge, LightGBM, XGBoost and CatBoost. Also produces the no-cross-fit models and the stack combination. |
| `bil.models.pulse.season` | Parents, long-run targets R⁽ᵗ⁾, training sets, rookie means, the low-exposure blend, REML windows, the arms, centering, the falsification table and the outputs. CLI: `python -m bil.models.pulse.season <data_root> <out>`. |

**Outputs** (one build directory):
- `season_ratings.parquet`: the descriptive player-season table for every arm. It includes the prior, the rating, the on-court update (rating − prior), λ, centering and parent provenance. This is the prior-versus-on-court decomposition.
- `priors.parquet`: every component prior, cross-fitted and no-cross-fit, per player-season.
- Six daily M11 parquets, one per arm, on the strict `season_pulse_ahead` clock (§5). Season t's centered rating is held on every date of season t+1. Each has 1,833,924 rows.
- `parameters.json` and `manifest.json`: input, code and output digests, library versions, runtime and peak RSS.

**Arms**

| Arm | M11 model ID | Prior |
| --- | --- | --- |
| `pulse` | `season_pulse_ahead` | Ridge 0.4, LightGBM 0.2, XGBoost 0.2, CatBoost 0.2, cross-fitted (primary) |
| `prior-ridge` | `season_pulse_ahead_prior_ridge` | Ridge only |
| `prior-lgbm` | `season_pulse_ahead_prior_lgbm` | LightGBM only |
| `prior-ridge-lgbm` | `season_pulse_ahead_prior_ridge_lgbm` | Ridge 0.4 and LightGBM 0.2, renormalized (registered after the falsification below) |
| `prior-nocf` | `season_pulse_ahead_prior_nocf` | The stack, without cross-fitting |
| `prior-zero` | `season_pulse_ahead_prior_zero` | None: plain one-season RAPM, λ = 3,000 / 4,500 |

## Falsification: the four-model stack (#359)

**Protocol (the comparison is Documented in #359; the metric is Original and was fixed in code at `cd54451`, before the first build).** For each rated season t from 2008 to 2022, each raw prior variant from parent t is scored against the independent long-run target R⁽ᵗ⁺¹⁾. That target uses only seasons ≤ t, so it is walk-forward. Players need ≥ 100 minutes and target exposure. Weights are exposure, capped at 10,000. RMSE is pooled over the seasons.

| Prior | Offense RMSE | Defense RMSE |
| --- | --- | --- |
| **stack (0.4/0.2/0.2/0.2)** | **1.107** | **0.927** |
| ridge + LightGBM (0.4/0.2) | 1.100 | 0.925 |
| ridge | 1.113 | 0.934 |
| CatBoost | 1.149 | 0.944 |
| XGBoost | 1.154 | 0.950 |
| LightGBM | 1.155 | 0.952 |

**Result: the falsification fired (Experimental).** The four-model stack beats ridge-only on both sides. It is worse than the two-model ridge + LightGBM stack on both sides: by 0.007 on offense, worse in 11 of 15 seasons, and by 0.002 on defense, worse in 8 of 15. The margins are small, and no interval is computed here. As #359 prescribes:
- the documented 0.4/0.2/0.2/0.2 weights remain the primary `season_pulse_ahead`;
- the leaner stack is registered as the `prior-ridge-lgbm` ablation in spec §7 for #361 to score in Gold.

Per-season RMSEs are in the JSON.

**Disclosure.** The discarded `pulse-season-v1` build (see Known issues) showed the opposite ordering: stack O 1.250 / D 0.976 against ridge + LightGBM 1.268 / 0.981. Only the solver changed between v1 and v2. v1's damaged targets collapsed the prior spread in six seasons, so its table is not evidence. The correction went against the primary arm.

## REML penalties

Each season's penalty is the REML estimate over its window of three earlier canonical seasons. Those seasons share (λ_O, λ_D), and each keeps its own prior. 2004–06 are pooled. 2023 and later use 2020–22, so no penalty sees an evaluation-period season. All 14 windows converged for every arm.

| Arm | λ_O range | λ_D range | Window 2020–22 (used for 2023+) |
| --- | --- | --- | --- |
| `pulse` | 5,265–10,447 | 5,666–8,890 | 7,274 / 8,890 |
| `prior-ridge` | 5,362–18,223 | 5,559–8,950 | |
| `prior-lgbm` | 4,957–9,309 | 5,775–8,764 | |
| `prior-ridge-lgbm` | 5,386–13,772 | 5,744–8,961 | 7,367 / 8,961 |
| `prior-nocf` | 5,975–14,250 | 6,106–9,746 | |

**Inferred:** these penalties sit above the plain 3,000 / 4,500 of C2 and C1. A larger λ is what REML selects when the prior already explains much of the between-player variance, so the season data pulls less.

## Parents and priors

- 20 parents. 2004–06 are in-sample parents (k ≠ t, ≤ 2022), as the spec allows. 2007–2023 are walk-forward. Training rows grow from 1,615 (parent 2007) to 8,628 (parent 2023).
- The home coefficient of the long-run target falls from about 1.6 per 100 (parents 2007–2010) to about 1.0 (parents 2021–2023). This is consistent with the documented league-wide decline in home advantage (Inferred).
- The rookie mean r_s for parent 2023 is −0.28 (O) / −0.19 (D) per 100.
- For players with ≥ 250 minutes, the sd of the ridge offense prior across seasons runs from 0.66 to 1.24. Cross-fitted and no-cross-fit ridge priors correlate at ≥ 0.98 in every season.

**Prior versus on-court update** (players with ≥ 250 minutes in rated canonical seasons):

| Arm | corr(rating, prior), net | sd of on-court update O / D |
| --- | --- | --- |
| `pulse` | 0.848 | 0.571 / 0.599 |
| `prior-ridge` | 0.858 | 0.516 / 0.593 |
| `prior-lgbm` | 0.835 | 0.633 / 0.604 |
| `prior-ridge-lgbm` | 0.858 | 0.530 / 0.587 |
| `prior-nocf` | 0.875 | 0.493 / 0.562 |
| `prior-zero` | n/a | 1.253 / 0.873 |

**Year-to-year stability** (net rating, both seasons ≥ 1,000 minutes and canonical, 2,978 pairs; secondary metric, Experimental):

| Arm | Net | O | D |
| --- | --- | --- | --- |
| `pulse` | 0.629 | 0.688 | 0.549 |
| `prior-ridge` | 0.622 | 0.689 | 0.542 |
| `prior-lgbm` | 0.622 | 0.668 | 0.548 |
| `prior-ridge-lgbm` | 0.631 | 0.693 | 0.550 |
| `prior-nocf` | 0.681 | 0.736 | 0.596 |
| `prior-zero` | 0.392 | 0.374 | 0.354 |

`prior-nocf` is the most stable. Its models see every training row, including the rated player's own earlier seasons, so its prior carries more player identity forward. Higher stability is therefore not evidence that it predicts better. #361's Gold scoring decides that.

## Build and checks

| Check | Result |
| --- | --- |
| Build `pulse-season-v3` | 564 s, peak RSS 3.78 GB (16 GB Apple Silicon), commit `8231a40`, clean tree |
| Determinism | v2 (commit `931ef9b`) and v3 outputs are byte-identical for the primary arm, `prior-ridge` and `priors.parquet`. v3 only adds an arm. |
| M11 adapter | `canonical_parquet` and `checked_snapshot` pass for all six model IDs on 2005-11-02, 2021-10-19, 2024-04-14 and 2026-04-12 |
| Unit tests | `tests/test_pulse_season.py`, 12 tests: solver against a direct solve, Gram sums, REML recovery, groups, cross-fit isolation, GBDT determinism, missing zones, walk-forward parents, REML windows, the shrink blend and the daily writer |
| Libraries | catboost 1.2.10, lightgbm 4.7.0, xgboost 3.4.1, scipy 1.18.1, numpy 2.5.5, Python 3.14.3 (macOS arm64). CI installs the `pulse` extra on Python 3.12 Linux. |

## Known issues and discoveries

- **scipy `cho_factor(lower=True)` crash (observed, not isolated).** With scipy 1.18.1 on the Accelerate backend, the old solver path segfaulted twice in diagnostic runs, inside `cho_factor` on the multi-season target matrices. A loop of `cho_factor(lower=True)` calls on random SPD matrices of increasing size, up to n = 6,000, also crashed in a later garbage collection. The independent reviewer did not reproduce that crash in isolated runs at n = 6,500, so the root cause is not pinned down. Treat it as a defect observed in this environment.
  - The first build, `pulse-season-v1`, was hit. Some multi-season targets were silently damaged, and the prior spread collapsed in 2004, 2007, 2009, 2015, 2016 and 2019. That build is invalid and was never published.
  - `ridge.solve` now calls LAPACK `dpotrf` and `dpotrs` directly.
  - `bil.models.lebron.rapm` still calls `cho_factor` with the default `lower=False`, which did not reproduce the crash. It is flagged in the handoff.
- **In-sample information in early development-period outputs (disclosed).**
  - The REML windows for 2007, 2008 and 2009 contain 2004–06. They therefore use priors from the in-sample parents, which were trained on data up to 2022, so those seasons' λ depend on post-t data.
  - The daily parquets carry no in-sample flag. Two date ranges are affected:
    - dates in 2005-06 to 2007-08 hold the in-sample 2004–06 ratings;
    - dates in 2008-09 to 2010-11 hold ratings with those λ.
  - `prior-zero` rows for 2004–06 carry `in_sample_parent = True` although that arm uses no parent.
  - Nothing reaches 2023 or later. #361 should exclude those dates from any pre-2023 diagnostic.
- **Ridge missingness.** The ridge component adds a missingness indicator for the zone group only. Missing rate and context values, which are rare, are mean-filled without an indicator. Spec §3.3 asks for one indicator per group. This is a small deviation, recorded here.
- **Issue text versus spec.** #359 names `season_pulse.py`, `data/processed/pulse/season/` and "descriptive and strict daily" clocks. The spec (#358), which governs, uses the `bil.models.pulse` package, one new build directory per build (the repository rule), the descriptive `season_ratings.parquet` and the strict `season_pulse_ahead` daily clock.

## Evidence labels

- The stack weights, the λ for plain RAPM and the target form are **Documented** or **Inferred** from C1 and C2 (spec §2).
- These choices are **Original**: the feature amendments (spec §3.3), the falsification metric, `prior-ridge-lgbm` and the summary statistics.
- All results here are **Experimental**: one build, development-period checks, and no Gold scoring yet.
