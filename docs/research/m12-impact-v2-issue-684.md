# M12 v2 runner and ablation ladder (#684, parent #666 core spec section 5)

- **Date:** 2026-12-15. **Branch:** `claude/issue-684-core-runner`.
- **Spec:** #666 core spec section 5 (lead-frozen). Siblings read first: #681
  panel (`m12_v2_panel`, caches v2 — see below), #682 features
  (`m12_v2_features`), #683 solver (`m12_v2_solver`), #685 grading
  (`m12_v2_grading`); scouts S07, S09, S03, S06, S08.
- **Labels:** Documented = frozen spec/repo code; Experimental = measured in
  this run (command/output cited); Original = documented convention where the
  spec left a choice (listed explicitly).

## What shipped

Additive module `src/bil/models/m12_impact_v2.py` (no existing file under
`src/` modified) + synthetic tests `tests/test_m12_impact_v2_684.py`:

- `build_feature_store`: one chronological `V2FeatureProvider` pass over all
  needed origins → per-season npz + sha256 manifest on the SSD. Folds read
  only from the store, inheriting the provider's strictly-earlier property.
- `build_season_targets`: zero-prior RAPM targets per season 2003–2022 ×
  {raw/no-context, raw+context, luck+context} via
  `fit_context_ridge` (ridges 4000/8000), `v1_centered`, cached per season.
  2017 (`training_only_partial_season`) included as a prior-training season,
  flagged in its panel stratum.
- `fit_priors_v2`: veteran (`prior_appearances > 0`) and rookie
  (`prior_appearances == 0`, draft+combine columns) off/def priors,
  standardized weighted ridge via v1 `fit_prior` (SPM ridge 0.05,
  unpenalized intercept), weights `exposure/(exposure+1000) ×
  0.5**((Y−s)/6)`, min possessions 250 (v1 `prior_min_possessions`).
  Column modes: `rate17` (A1), `full` (A2+), `full_noage` (A2_noage).
- `evaluate_fold_v2`: generalisation of v1 `evaluate_fold` (prior-offset
  accumulation per possession from daily features, cold/traded flags, weekly
  checkpoints at the first known day of each eval week, `train = known <
  checkpoint`, residual window from Y−2, v1 centering/recentring and
  intercept algebra, v1 uncertainty formula) with pluggable feature source
  (store / provider / in-memory), prior model (v1 `PriorFit` adapter or v2
  veteran+rookie), residual learner (v1 `fit_effects`; weighted context
  ridge with optional context Z and decay weights; `KalmanDiag` with the
  level from the latest weekly ridge checkpoint) and training target (raw
  or luck). Scoring is always raw `y` on identical eval keys across arms.
- Dev ladder CLI (`dev`): A0 replica → A1, A2, A2_noage, A3 decay grid
  {∞, H730, H365, H180}, A4 (luck on the A3 decay pick), A4k Kalman grid
  (q ∈ {0.25, 1, 4}·s0/365 × q_season ∈ {0, s0}) on the better of A3/A4.
  Per arm/fold: MSE, level-free MSE, calibrated (v1 `arm_metrics`),
  cold/traded/rookie slices; paired Monday-week bootstrap contrasts
  (10,000 draws, seed 535) vs the previous rung and vs A0 with Holm over
  {2021, 2022, pooled}; the frozen retention rule applied mechanically;
  frozen `m12-v2-config.json` + sha256 written before any stress fold.
- Final CLI (`final`): refuses to run unless the config file's sha256
  matches the sha recorded in the dev evidence. Runs the frozen config on
  stress 2023–2025 + history 2012–2022 → one ratings CSV with exactly v1
  `RATING_FIELDNAMES` (built through v1 `_rating_row`, so `fold_label`
  semantics match v1; 2021/2022 labelled `dev_tuned_ancestry`), a stress-only
  CSV with the same schema for grading, and a v2 sidecar CSV keyed by
  (fold, origin, player). Exclusive-create everywhere; all outputs outside
  the repo on the SSD.

### Conventions chosen where the spec left a choice (Original)

1. **A1 features are the v1 17 rates with NaN for missing** (exactly what
   v1 `feature_matrix` feeds `fit_prior`), not the league-filled v2
   rates. A2+ use the finite `V2_COLUMNS` vector. Column counts are never
   hard-coded (read from `V2_COLUMNS`/`V2_INDEX` at runtime).
2. **Season-target effects are `v1_centered` for every variant**, so the
   raw/no-context variant reproduces v1 `fit_effects` targets.
3. **Checkpoint recentering uses the learner's own exposures** (weighted
   exposures under decay), mirroring v1's algebra.
4. **Kalman level before the first eval checkpoint** is clamped to that
   first checkpoint (fit on rows strictly before it; every eval snapshot
   is on/after it, so snapshots stay strictly-earlier). Kalman `sigma2`
   for the frozen grid is the first eval-week ridge checkpoint's sigma2
   (r1 B2 fix; originally the last checkpoint's — see the amendment
   note under the retention rule).
5. **A context-trained residual's `Z.gamma` is a level term**: it is in
   walker predictions but not in the exported scoring intercept. The
   #607/#685 grader replaces the level with its own context base and keeps
   `combined − intercept` as the player signal, so ratings stay
   semantics-compatible. Gamma per checkpoint is exported in the sidecar.
6. **Retention truncates at the first failing rung** (see below), so the
   frozen config always names a configuration actually evaluated on dev.
7. **Fold panels load seasons 2003..Y** so `exposure_*_before_origin`
   carries v1's full-panel semantics; the fold design itself is built
   only over residual-window rows.
8. **A0 is computed with #641's own machinery verbatim** (dual panel,
   `PastOnlySkillProvider` with default `SkillsConfig`, walk restricted
   to origins through the 2022 season), not through the v2 walker —
   the v2 provider's fit window (2003–2020) differs from #641's
   (2019, 2020) by design, so only the literal #641 construction can
   reproduce its numbers. The walker itself is separately proven equal
   to v1 `evaluate_fold` on a synthetic fold (test below).

### Retention rule (Documented spec, Original truncation reading)

A component is retained iff its pooled-dev ΔMSE vs the previous rung is
< 0. Walked in ladder order A1 → A2 → A3(best decay) → A4 → A4k(best):
the first rung that does not improve truncates the chain (later
components reported, not included). Kalman replaces the ridge only if
its base rung is the reached rung and it wins pooled dev on that base.
The decay pick is the lowest pooled-dev MSE over {∞, H730, H365, H180};
the Kalman base is the better of A3-best/A4 by pooled dev MSE.

**Lead amendment (2026-12-15), recorded after r1 review B1.** A0 is
the #641 reproduction gate with a different fold structure (one-season
2019 prior, residuals from 2020, #641 provider config), not one of
#666's (a)–(d) rungs; A1 (expanded history 2003..Y−3 incl. 2017, era
weights, v2 provider) is therefore the v2 base rung and components
start at A2. This reading was fixed in code and test at commit
`2b07830` (2026-12-15 01:13:58 −0500), before the dev ladder ran
(01:33:46 −0500) and before any stress fold (01:40:08 −0500) — the r1
reviewer verified these timestamps — so it is a pre-registered
interpretation, since endorsed by the lead as a spec amendment. No
config change follows from it. **Negative finding, stated plainly:**
A1 is *worse* than A0 on pooled dev by +1.52 MSE (95% CI [+0.68,
+2.36], Holm p = 0.0008): the expanded-history prior does not beat
#641's one-season prior on dev, and the shipped config ancestry rests
on the amendment above, not on A1 winning its contrast. An
A0-history-base chain (stopping selection at the A0-equivalent or
re-anchoring components on it) was not evaluated and cannot now be
selected without stress contamination (Gold/Silver have been graded);
the lead will file it as a follow-up issue.

**r1 B2 fix (Kalman sigma2).** The shipped run took the Kalman grid's
`sigma2` from the *last* eval-week checkpoint, leaking eval-season
residuals into every origin's R/s0/q and hence into exported
uncertainties (point predictions are scale-invariant in exact
arithmetic; uncertainties are not). Fixed to the *first* checkpoint's
sigma2 (fit only on rows before it, strictly before every snapshot);
dev A4k pick re-verified unchanged by recomputation, and final folds
re-run under the same frozen config into `final-r1/` (point columns
unchanged to CSV rounding; only uncertainty/kalman_var columns move).
See the stress section for the new ratings sha.

## A0 reproduction gate (Experimental)

`bil.models.m12_impact_v2 a0` (dual panel 2018–2025, walk 2019 opening →
2022 season end, prior (2019,) all channels, residual from 2020, v1
training weights scored under v1 weights):

| Eval season | n | A0 MSE | #641 published | Diff | Gate (≤0.05) |
|---|---|---|---|---|---|
| 2021 | 239,501 | 14012.60492 | 14012.605 | −0.00008 | pass |
| 2022 | 240,280 | 13942.88319 | 13942.883 | +0.00019 | pass |

Walk 55.7 s, total 100.1 s, peak RSS 3.42 GiB. Evidence:
`/Volumes/Mini SSD/bil-m12v2-out/684/a0/a0-evidence.json`, predictions
`a0-preds.npz` (sha-pinned in the evidence). A0 never calls
`fit_context_ridge`, so it is unaffected by the #683 solver heap issue.

## Season targets (Experimental)

Built on panel-cache-v2 (manifest sha256 `7516c95e…5943`, pinned in code;
the loader also rejects v1 cache manifests) with ridges 4000/8000:
60 fits (20 seasons × 3 variants). **Note:** a first build run before the
#683 solver fix (scipy packed-Cholesky heap corruption, lead heads-up)
was discarded unread; the shipped cache was rebuilt after merge `07ea265`
(numpy-Cholesky path). Targets manifest:
`/Volumes/Mini SSD/bil-m12v2-out/684/season-targets-v2/manifest.json`
sha256 `d9f7aeb7…fecd511` (full value in the handoff).

## Verification (Experimental, synthetic)

`tests/test_m12_impact_v2_684.py` (7 tests, no data reads):

- **Walker ≡ v1**: on a synthetic panel configured as v1 (v1 `PriorFit`
  adapter, `fit_effects` learner, provider source), combined and
  prior-only predictions match `evaluate_fold` to ≤1e-6 and every rating
  (off/def/net/intercept/prior/residual components) matches to ≤1e-6.
- **Strictly-earlier**: mutating all features and outcomes strictly
  after a mid-eval cutoff day leaves earlier eval predictions bit-close
  (≤1e-9) and changes later ones (mutation sanity).
- **Retention rule**: truncation at first failure and full-chain +
  Kalman adoption on synthetic pooled MSEs.
- **Config-sha gate**: matching sha passes; tampered config refused.
- **CSV schema**: `_rating_row` keys equal v1 `RATING_FIELDNAMES` in
  order; `fold_label` semantics (`dev_tuned_ancestry`) preserved.
- **Prior routing**: veteran/rookie fits route by `prior_appearances`;
  `full_noage` excludes the gated age columns; Kalman and
  context+decay ridge walkers smoke-run finite on synthetic data
  (context columns obey the merged panel's range validation).

## Feature store (Experimental)

Built after the #682 fix merge (54 columns, `hustle_present` last):
one chronological pass, 1,419,336 feature calls, 23 provider refits,
659.8 s walk (672.8 s total), 1.27 GiB peak RSS. Manifest:
`/Volumes/Mini SSD/bil-m12v2-out/684/feature-store/manifest.json`
sha256 `ff9b32b1…9e3f` (inputs: panel-cache-v2 manifest pin, module
shas, provider config). Post-build audit: every prior-training season
2003–2022 opening row needed by the targets is present (0 missing),
all stored values finite, width 54.

## Dev ladder results (Experimental)

Sealed run (`dev` CLI, both folds, all phases; 310.8 s, 4.86 GiB peak
RSS; evidence `/Volumes/Mini SSD/bil-m12v2-out/684/dev/dev-evidence.json`
sha256 `1364ec18…12d9`, predictions archived beside it). Combined MSE
(raw y, identical keys per fold):

| Arm | 2021 | 2022 | Pooled |
|---|---|---|---|
| A0 v1_replica (#641) | 14012.605 | 13942.883 | 13977.66 |
| A1 history (rate17, era) | 14013.611 | 13944.912 | 13979.21 |
| A2 +v2 priors/rookie | 14013.362 | 13944.759 | 13979.01 |
| A2_noage (sensitivity) | 14013.525 | 13944.944 | 13979.18 |
| A3 context+decay ∞ | 13986.899 | 13912.935 | 13949.86 |
| A3 H730 | 13986.434 | 13912.567 | **13949.44** |
| A3 H365 | 13986.544 | 13912.768 | 13949.60 |
| A3 H180 | 13987.255 | 13913.652 | 13950.39 |
| A4 +luck (on H730) | 13993.251 | 13918.957 | 13956.04 |
| A4k q0.25 qs0 (on A3) | 13984.322 | 13911.689 | **13947.95** |
| A4k q0.25 qs1 | 13987.205 | 13915.828 | 13951.46 |
| A4k q1 qs0 | 13986.192 | 13914.633 | 13950.35 |
| A4k q1 qs1 | 13990.140 | 13919.272 | 13954.65 |
| A4k q4 qs0 | 13997.340 | 13927.594 | 13962.41 |
| A4k q4 qs1 | 14000.772 | 13931.138 | 13965.90 |

Paired Monday-week bootstrap ΔMSE vs previous rung (10,000 draws,
seed 535; Holm over {2021, 2022, pooled}):

| Contrast | Pooled Δ | 95% CI | Holm p (pooled) | Retained |
|---|---|---|---|---|
| A1 − A0 | +1.52 | [+0.68, +2.36] | 0.0008 | (base rung) |
| A2 − A1 | −0.20 | [−0.42, +0.01] | 0.176 | yes (point rule) |
| A3_best − A2 | −29.56 | [−32.37, −26.57] | 0.0006 | yes |
| A4 − A3_best | +6.60 | [+4.75, +8.33] | 0.0006 | **no** |
| A4k_best − A3_best | −1.49 | [−2.95, −0.05] | 0.131 | yes (point rule) |
| A4k_best − A0 | −29.74 | [−33.13, −26.14] | 0.0006 | — |

Decay pick H730 wins pooled by only 0.16 over H365 and 0.42 over ∞ —
the decay choice itself is near-irrelevant; essentially all of the A3
gain is the context columns (targets + residual). Luck training
*hurts* significantly (+6.6 pooled) and is excluded by the rule, not
by preference. The v2-priors/rookie gain (−0.20) and the Kalman gain
(−1.49) are retained only by the frozen point-estimate rule; their
Holm-adjusted p-values (0.176, 0.131) do not establish an effect.
A2_noage − A2 = +0.17 pooled (age columns worth ~0.17 MSE — negligible
either way). A1's expanded history prior alone is slightly *worse*
than the #641 one-season prior (+1.52 pooled, Holm p 0.0008): era
weighting does not rescue the older seasons on dev. Cold/rookie and
traded slices track the combined ordering (e.g. cold MSE 2021:
A1 13807 → A2 13800 → A3 13723 → A4k-best 13710); full slice tables
are in the evidence JSON.

**Frozen config** (`m12-v2-config.json` sha256
`fed5edd03a3d18b6fedfa142f83885204983904bee59d9ff1ad7439a565e0ed3`,
copied to `docs/research/m12-v2-config.json` before any stress fold):
full v2 veteran columns + rookie model, era half-life 6, raw+context
season targets, raw residual target, context in the residual solver,
decay pick H730 (recorded; the Kalman level checkpoints are
undecayed by construction), Kalman residual with q = 0.25·s0/365/day,
q_season = 0. Final rung reached: A3_best base with Kalman residual.

## Stress + history folds (Experimental)

Sha-gated final run (config sha verified against the dev evidence
record in-code; 402.0 s, 4.99 GiB peak RSS). Ratings cover the
origin-time universe ∪ appearing players on every eval day (cold /
fallback players included, never omitted), satisfying the fixed #685
grader's full-support requirement. Evidence:
`/Volumes/Mini SSD/bil-m12v2-out/684/final/final-evidence.json`.

| Fold | Label | Rows | Raw combined MSE |
|---|---|---|---|
| 2012 | history_2012 | 90,379 | 12478.34 |
| 2013 | history_2013 | 88,996 | 12643.82 |
| 2014 | history_2014 | 90,506 | 12658.16 |
| 2015 | history_2015 | 89,477 | 12839.95 |
| 2016 | history_2016 | 90,452 | 13235.05 |
| 2017 | history_2017 | 97,561 | 13473.16 |
| 2018 | history_2018 | 105,338 | 13633.14 |
| 2019 | history_2019 | 92,206 | 13889.18 |
| 2020 | history_2020 | 85,820 | 14014.41 |
| 2021 | dev_tuned_ancestry | 108,408 | 13984.32 |
| 2022 | dev_tuned_ancestry | 113,042 | 13911.69 |
| 2023 | gold_2023_24 | 101,259 | 14019.34 |
| 2024 | gold_2024_25 | 107,874 | 14222.80 |
| 2025 | silver_2025_26 | 106,557 | 14122.10 |

Total 1,367,875 rows; combined CSV sha256
`8a2b6156…6318`; stress-only CSV (315,690 rows, same schema) sha256
`0f8b3710…9948`; sidecar (fold, origin, player) with checkpoint gamma,
age/tracking indicators and Kalman variances beside them. The 2021/2022
final MSEs reproduce the dev A4k-best arm exactly (same config, panel
and store). Note on 2017: the history range 2012–2022 includes the
`training_only_partial_season` stratum as a warm-start fold per spec
section 5; it remains flagged training-only in the panel and must not
be read as a clean eval cohort. Gold 2023–25 and Silver 2025–26 are
post-selection stress folds (previously inspected / exposed).

## Grading (Experimental, #685 fixed CLI)

`bil.models.m12_v2_grading grade` on the stress CSV (sha-pinned above;
gate reproduced: ten-arm 14251.626 vs 14251.63 expected, v1 #548
14259.132 vs 14259.13, both gaps < 0.005). Evidence:
`/Volumes/Mini SSD/bil-m12v2-out/684/grading.json` sha256
`7fc3a407…da5`, 73.5 s. Pooled Gold (#548 gate pool, identical keys,
context-matched level-free MSE):

| Arm | LF MSE | Δ vs m12v2 (LF) | 95% CI |
|---|---|---|---|
| ten-arm ensemble | 14251.63 | −5.22 | [−7.06, −3.41] for ten-arm − m12v2 |
| xpm | 14255.01 | −1.83 | CI excludes 0 |
| current_pulse | 14255.56 | −1.28 | includes 0 |
| darko_dpm | 14255.72 | −1.12 | includes 0 |
| epm_v2 | 14255.95 | −0.89 | includes 0 |
| **m12v2_final** | **14256.85** | — | — |
| arc | 14257.38 | +0.53 | includes 0 |
| v1 #548 | 14259.13 | +2.29 | CI [0.66, 3.73] for v1 − m12v2 |

Per fold m12v2 LF: Gold 2023-24 14158.19, Gold 2024-25 14356.44,
Silver 2025-26 14283.59 (exposed). Next-season zero-prior RAPM
exposure-weighted Pearson (total; offense/defense in evidence):
m12v2 0.486 (2023→24) / 0.491 (2024→25), vs v1 0.420 / 0.461,
xpm 0.488 / 0.534, pulse 0.449 / 0.491, darko 0.480 / 0.468,
epm_v2 0.492 / 0.501 — m12v2 beats v1 on both transitions and sits
with the middle M11 pack. K0 (same-season zero-prior target vs opening
ratings) goes the other way: m12v2 total RMSE is worse than v1 by
+0.140 (2023), +0.134 (2024), +0.151 (2025), CIs excluding 0 — the
expanded-history prior is the weak point at season opening, while
in-season dynamics (context + Kalman) carry the graded improvement.

**Bottom line (Experimental):** on the fixed #548 gate pool the frozen
v2 config improves on v1 (Δ −2.29 ctx-matched LF, CI excludes 0) and
on next-season correlation, but remains behind the ten-arm ensemble
(+5.22) and xpm (+1.83). The dev ladder attributes essentially all of
the gain to pre-possession context; luck targets hurt, and the prior
and Kalman components are retained by the point-estimate rule only.

**r1 re-run (B2 fix).** With the first-checkpoint sigma2, the dev
ladder was recomputed into `dev-r1check/`: every pooled MSE is
identical to the sealed run (max diff 0.0), the A4k pick stays
(q0.25, qs0), and the scratch config sha equals the frozen
`fed5edd0…0ed3`. Final folds were re-run under that same config into
`final-r1/` (402 s): `ratings.csv` sha256
`da75732eb1d274d3a561d9d5a7e77749b391dcda20fe75c6765d8828d67e4153`
(1,367,875 rows; stress CSV sha256
`904aa6c68cba84af49652b7c426546f6d5dd7d93295dc65a9260f670db931e85`).
Column-wise diff vs the shipped `final/`: every point/intercept/
exposure column is string-identical on all rows; only
`uncertainty_*_per100` (max |Δ| 0.016) and sidecar `kalman_var_*`
(max |Δ| 0.063) changed. Re-grading `final-r1/` stress CSV into
`grading-r1.json` (sha256
`7d6d6c67c52b101546c95f7b29ca68e00f3cc630271cc9cbee08a2479becafc6`)
reproduces `grading.json` exactly (0 differing quantities outside
path/runtime metadata; gate passed). The `final-r1/` artifacts supersede
`final/` as the shipped ratings; the frozen config is unchanged.

## Risks / deviations

- Feature store: roster *inclusion* at a season opening is
  retrospective (the season's eventual regulars, mirroring v1
  `build_prior_examples`); every feature *value* is provider-computed
  from strictly-earlier data. Stated in the store manifest and here.
- Ratings coverage: final-config ratings emit the origin-time universe
  ∪ appearing players for every eval day (fallbacks/cold included,
  never omitted), matching the fixed #685 grader's full-support
  requirement on the #548 gate pool.
- BLAS threads: prep runs used 1 thread for the pre-fix solver scare
  (documented #683 anomaly); scored runs after `07ea265` use the fixed
  numpy-Cholesky path. Thread counts are recorded in run logs; results
  are thread-count invariant up to floating-point summation order.
- No independent review was performed in this run (single-agent
  implementer session); lead review still required before merge.
