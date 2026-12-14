# Nonlinear interactions on turnover risk (#640)

**December 14, 2026 · Original design · retrospective replay (development evidence) · no prospective claim**

Module: `src/bil/evaluation/m12_turnover_benchmark.py`
(`bil.evaluation.m12_turnover_benchmark`, version `m12-turnover-issue-640-v1`).
Tests: `tests/test_m12_turnover_benchmark.py` (21 synthetic tests).
Evidence: sealed JSON written by the module CLI (exclusive-create, outside
the repo; input/module SHA-256 pins inside). Frozen modules (#552, #555,
#556 count core, #637 panels) imported, never modified.

## Question

At Eastern midnight, do nonlinear interactions between earlier
ballhandling, role concentration and opponent pressure improve team
turnover-rate forecasts beyond the #555 shrunk offence/defence control and
short-history controls? #476 tested tree libraries on player-season
priors; this study changes the target to team-game turnover rate, holds
the information set fixed across learners, and quantifies downstream
transfer through the #556 count core. This methods comparison is
independent of the first integrated selection (#648).

## STEP-0 reproduction (verified before benchmarking)

Re-running the #555 evidence path (`scripts/m12_events_evidence.py`
semantics via `bil.models.m12_events.score_forecasts`) on the same pins
(history from 2019–20) reproduces the published dev-fold turnover
baselines **exactly** (tolerance 2e-6 enforced fail-closed in the
evidence CLI):

| Fold | n scored | candidate MAE | control MAE | Δ MAE (cand − ctrl) | week 95% CI |
|---|---:|---:|---:|---:|---|
| 2021–22 | 2,292 | 0.028900 | 0.029295 | −0.000395 | [−0.000831, +0.000064] |
| 2022–23 | 2,276 | 0.029923 | 0.030621 | −0.000698 | [−0.001026, −0.000350] |

Coverage funnel vs the 2,460 team-game schedule (regular season, 1,230
games): paired box rows 2,460 in both seasons (100%); pilot-present
2,438 (2021–22) / 2,416 (2022–23); both-sided core-admitted
(**2292/2460 = 93.2%**, **2276/2460 = 92.5%**) — the rate question is
graded on the core-admitted keys, and the funnel to the whole schedule
is reported separately in the evidence. Box-vs-pilot turnover audit
(pilot live+dead+other-status minus box TOV): 2021–22 zero mismatches
over 2,438 team-games; 2022–23 three mismatched team-games, net −3,
over 2,416. These pins are asserted in-run; drift fails closed.

## Library availability (checked, nothing installed)

| Library | Status | Consequence |
|---|---|---|
| numpy / scipy / scikit-learn | available (2.5.5 / 1.18.1 / 1.9.1) | logistic, GAM-splines, HB, MLP run |
| LightGBM / XGBoost / CatBoost | available (4.7.0 / 3.4.1 / 1.2.10) | all three tree families run |
| pygam | **missing** | GAM family is the stated GAM-equivalent: sklearn `SplineTransformer` additive splines + the same penalized binomial solver |
| torch / pymc / statsmodels | missing | no deep/full-posterior claims; HB is MAP + Laplace reference |
| tabpfn | missing | **skipped with recorded reason**: not importable, no checkpoint/terms/privacy/provenance/resource review, no download |

## Protocol (frozen in the module docstring)

- **Target/keys.** Box TOV / accepted true possessions (rounded, #555
  convention) on both-sided #552 regular-season keys. Forecasts at the
  Eastern-midnight origin from strictly earlier dates only (whole-date
  batches). Future counts/possessions are labels only.
- **Folds.** Earlier-only dev folds 2021–22 and 2022–23. Configuration
  selection uses expanding season-block inner validation on seasons
  strictly before each fold (2020 as the inner target for the 2021 fold;
  2020+2021 for the 2022 fold; 2019 is training history only, matching
  the #555 pin start). All tuning/calibration information is therefore
  strictly before every outer origin and before 2023-07-01
  (fail-closed checks in code). Outer evaluation refits weekly at Monday
  checkpoints with the frozen configuration — a rolling state update,
  never a retune. #637 eligibility semantics are reused by import
  (`DEV_CUTOFF`, `monday_ord`, `holm_family`); no dev-tuned publisher arm
  is used (they would be `diagnostic_only`), and the #555 arms are frozen
  controls.
- **Features (information ladder).** Base block (31 columns): home,
  rest/back-to-back, season week, expanding league logit and prior-season
  league drift, trailing team-offence and opponent-defence logit offsets
  (shrunk, pseudo-count 250 as in #555) at expanding / last-10 / last-5 /
  season-to-date horizons, support counts, opponent steal and live-ball
  pressure, trailing pace, missingness indicators. Separate player-role
  block (17 columns): trailing-minute-weighted minute/touch/assist/
  turnover concentration (HHI, top shares, effective rotation size),
  top-ballhandler turnover rate, and new-player minute share — from
  earlier player box logs only, tested as an ablation at fixed learner
  and fixed selected configuration.
- **Families (≤6 configurations each, all failures recorded).**
  Regularized binomial logistic (4, own L-BFGS solver); additive splines
  GAM-equivalent (6); hierarchical offence/defence partial pooling with
  empirical-Bayes method-of-moments control plus five fixed-SD grid
  points, MAP fit with Laplace predictive adjustment (6; posterior
  predictive checks reported, labelled approximate); LightGBM, XGBoost
  and CatBoost logit-rate regressors with exposure (possession) weights
  (6 each); small sklearn MLP on the logit rate, exposure-weighted
  (6; outer seeds 535/536/537 averaged in logit space, inner seed 535).
  Ensembles on inner out-of-fold predictions: logit average, ridge
  binomial stacking, and a shallow LightGBM nonlinear stacker — each
  frozen before the outer fold.
- **Stats.** Primary: equal team-game rate MAE. Secondary: exposure-
  weighted binomial log loss per trial and calibration (quintile bins,
  trial-weighted gap). Paired contrasts vs the strongest prespecified
  control (min MAE among league / #555-control / #555-candidate /
  trailing-last10 per scope): 10,000 Monday–Sunday ET week resamples,
  seed 535, plus whole-game sensitivity. Holm families declared per
  scope (2021, 2022, pooled) over every challenger arm; placebos are
  excluded from Holm by declaration (diagnostics, not candidates).
  Gate: lower MAE in both folds, pooled week-CI upper < 0, pooled Holm
  rejection, ≥95% paired coverage, ≥20 weeks per fold, and ≤2% relative
  harm on supported safety slices (opening weeks, low support,
  prior-season roster novelty, high exposure). A slice is supported
  only with ≥200 rows **and ≥20 ET weeks**; otherwise it is reported
  inconclusive (the opening-weeks slice, 6 weeks pooled, is therefore
  inconclusive — gate outcome unchanged, see Results). Exposure slices
  group by *realized* possessions (post-hoc scoring-side grouping, not
  a forecast-time feature); the novelty slice is the share of trailing
  minutes by players not on the team's prior-season roster (an
  offseason-churn proxy, not observed trades). Calibration is also
  reported by predicted-risk bins.
- **Head-to-head (repair).** Direct paired contrasts (10,000 week
  resamples, seed 535, same bootstrap machinery) from the in-memory
  outer predictions: each base tree vs base logistic, and
  `lightgbm_roles` vs `logistic_roles`, per fold and pooled — one
  declared Holm family per scope over these 4 pairs. Positive
  delta = favours the logit.
- **Cost (explicit deviation).** No equal-compute cap exists or is
  enforced in this benchmark (repair B2): per-family/fold/stage wall
  time and model-fit counts (inner selection, outer weekly, roles,
  stacking, placebos, stress) are recorded in the evidence `cost`
  ledger. The comparison is equal-information and
  equal-configuration-count (≤6 per family), **not** equal-compute.
  Seed repeats: MLP outer averaged over 535/536/537 (inner single
  535, stress single 535); LightGBM/XGBoost single-seed and
  deterministic at the configured settings (subsample defaults 1.0);
  CatBoost single-seed stochastic — recorded as a limitation.
- **Placebos.** LightGBM at its selected configuration with (a)
  within-pool label shuffle, (b) features time-shifted by 10 admitted
  team-games, (c) 30% random feature missingness — train and evaluation
  both transformed. **Historical protocol (original):** at commit
  576ff85 collapse (Δ ≥ 0 vs the strongest control, i.e. the gain
  erased) was required under **all three** placebos. Against that
  protocol the results are: label-shuffle collapses in both folds;
  time-shift erases the gain point-wise in both folds but is
  CI-clear only in 2022–23; missingness **fails** in both folds (the
  gain persists under 30% dropout). The split expectation used in the
  repair round — shuffle as a null check, time-shift/missingness as
  degradation checks only — is a **post-hoc revision made after seeing
  the results**, labelled as such here per the §2 labelling rule; it
  was not predeclared, and the redundancy/stale-identity readings of
  the two non-collapses are post-hoc interpretations.
- **Downstream.** The gate winner supplies the changed channel when
  the gate passes (fallback to the best pooled challenger, labelled as
  such, only when no arm passes). Only the turnover channel changes in
  the #556 count core (`regulation_game`): fixed pre-dev pace, trailing
  prior-only shooting, #555-control other-event rates identical across
  arms. Computed transfer metrics are exactly: margin RMSE/MAE, total
  MAE, per-team points MAE/RMSE and turnover-count MAE/RMSE from the
  core `TeamLine` outputs, plus a week-bootstrap CI for the
  margin-RMSE delta (diagnostic). The maximum standalone RMSE gain is
  bounded by the RMS movement of matched margin predictions (reverse
  triangle inequality). Any winner is recorded for a later cycle only.
- **Stress.** Gold 2023–24/2024–25 and Silver 2025–26 are exposed
  post-selection stress only: the 2022-fold configuration frozen, no
  tuning, excluded from Holm and gates (MLP stress single-seed; cost
  asymmetry recorded in the cost ledger, no cap implied).

## Results

All families were feasible and ran (zero fit failures recorded across
every family/configuration/fold/week); TabPFN is the only recorded skip.
The strongest prespecified control in every scope is the #555 candidate
(pooled MAE 0.029409, log loss 0.406224/trial). Gate passers (both folds
negative, pooled week-CI upper < 0, pooled Holm rejection, ≥95%
coverage, ≥20 weeks, safety slices within 2%): `logistic`,
`logistic_roles`, `lightgbm`, `lightgbm_roles`, `xgboost`, `catboost`,
`ensemble_average`, `stack_ridge`. The winner by pooled MAE is
**`logistic_roles`** (regularized binomial logistic on base + player-role
features). GAM splines fail the 2021 fold, the MLP and nonlinear
ensemble fail the pooled gate, and hierarchical Bayes ties the #555
candidate.

| Arm | 2021–22 MAE | Δ vs strongest [week 95%] | 2022–23 MAE | Δ vs strongest [week 95%] | Pooled MAE | Δ pooled [week 95%], Holm p |
|---|---:|---|---:|---|---:|---|
| ctrl_555_candidate (strongest) | 0.028900 | — | 0.029923 | — | 0.029409 | — |
| logistic_roles | 0.028106 | −0.000794 [−0.001162, −0.000412] | 0.028481 | −0.001442 [−0.001775, −0.001125] | 0.028292 | −0.001117 [−0.001377, −0.000853], <0.001 |
| logistic | 0.028099 | −0.000801 [−0.001140, −0.000448] | 0.028611 | −0.001312 [−0.001610, −0.001021] | 0.028354 | −0.001056 [−0.001292, −0.000815], <0.001 |
| lightgbm | 0.028139 | −0.000760 [−0.001147, −0.000381] | 0.028712 | −0.001211 [−0.001615, −0.000846] | 0.028425 | −0.000985 [−0.001276, −0.000712], <0.001 |
| xgboost | 0.028191 | −0.000709 [−0.001040, −0.000379] | 0.028769 | −0.001154 [−0.001531, −0.000808] | 0.028479 | −0.000931 [−0.001184, −0.000687], <0.001 |
| catboost | 0.028066 | −0.000833 [−0.001173, −0.000506] | 0.028762 | −0.001161 [−0.001530, −0.000817] | 0.028413 | −0.000997 [−0.001250, −0.000743], <0.001 |
| gam_splines | 0.029357 | +0.000458 [−0.000997, +0.003049] | 0.028766 | −0.001157 [−0.001541, −0.000762] | 0.029063 | −0.000347 [−0.001147, +0.001031], 1.0 |
| hier_bayes (EB-MAP) | 0.028873 | −0.000027 [−0.000092, +0.000033] | 0.029935 | +0.000012 [−0.000030, +0.000055] | 0.029402 | −0.000008 [−0.000047, +0.000030], 1.0 |
| mlp | 0.029797 | +0.000898 [−0.000190, +0.002460] | 0.029364 | −0.000559 [−0.001042, −0.000080] | 0.029581 | +0.000172 [−0.000460, +0.001027], 1.0 |
| ensemble_average | 0.028114 | −0.000786 [−0.001156, −0.000328] | 0.028648 | −0.001275 [−0.001576, −0.000999] | 0.028380 | −0.001030 [−0.001281, −0.000753], <0.001 |
| stack_ridge | 0.028243 | −0.000656 [−0.000984, −0.000319] | 0.028641 | −0.001282 [−0.001634, −0.000953] | 0.028442 | −0.000968 [−0.001226, −0.000711], <0.001 |
| ensemble_nonlinear | 0.029117 | +0.000218 [−0.000279, +0.000732] | 0.029554 | −0.000369 [−0.000762, +0.000023] | 0.029335 | −0.000075 [−0.000412, +0.000258], 1.0 |

Reading (repair B1 — direct head-to-head added): **there is no evidence
that tree nonlinearities beat the linear logit at fixed information.**
Every tree family beats the #555 candidate in both folds, but paired
tree-minus-logit contrasts (positive favours the logit; one Holm family
of 4 pairs per scope) are never significant:

| Contrast | 2021–22 Δ [week 95%] | 2022–23 Δ [week 95%] | Pooled Δ [week 95%], Holm p |
|---|---|---|---|
| lightgbm − logistic | +0.000041 [−0.000218, +0.000316] | +0.000102 [−0.000126, +0.000328] | +0.000071 [−0.000102, +0.000250], 0.84 |
| xgboost − logistic | +0.000092 [−0.000204, +0.000383] | +0.000159 [−0.000058, +0.000376] | +0.000125 [−0.000062, +0.000309], 0.74 |
| catboost − logistic | −0.000032 [−0.000282, +0.000210] | +0.000151 [−0.000012, +0.000314] | +0.000059 [−0.000093, +0.000205], 0.84 |
| lightgbm_roles − logistic_roles | +0.000129 [−0.000131, +0.000394] | +0.000105 [−0.000159, +0.000384] | +0.000117 [−0.000068, +0.000305], 0.74 |

CatBoost is marginally better point-wise in 2021–22 only (−0.000032,
CI spans zero); pooled, every tree point estimate is worse than its
matched logit. The ridge stack also beats the nonlinear stacker. The
gain over #555 is therefore attributed to the richer trailing feature
set (multiple horizons for offence/defence, opponent pressure, pace,
support, rest) under weekly binomial refits, not to demonstrated
nonlinear interactions. Player roles add a small pooled gain for
logistic (−0.000062 beyond base; negligible in 2021–22, −0.000130 in
2022–23) and for LightGBM in 2022–23, are neutral for GAM, and hurt
the MLP. Hierarchical Bayes with empirical-Bayes SDs (offence 0.060,
defence 0.073 on the logit scale) shrinks almost to the #555 candidate
and ties it; its Laplace posterior predictive check on the pre-2022
pool gives 90.6% coverage for nominal 90% training-row intervals
(labelled approximation, not full posterior sampling). GAM splines are
fold-unstable (worst arm in 2021–22, near-best in 2022–23 and in
stress), which the gate correctly rejects. Winner calibration
(pooled): trial-weighted gap −0.00017 overall; opening weeks (n=537,
6 weeks — **inconclusive** under the ≥20-week support rule) gap
−0.00395; low support (n=480, 8 weeks — also **inconclusive**) −3.2%
relative MAE descriptively; roster-novelty slice (48 weeks, supported)
−3.7%; high exposure (50 weeks, supported) −3.5%. No *supported*
safety slice is harmed; the two inconclusive slices are reported
descriptively only and the gate outcome is unchanged by their
reclassification.

**Selected configurations (identical in both folds; repair B1).**
Logistic λ=1000 (grid edge); GAM k4/λ=1000 (λ edge); HB empirical-Bayes
`eb_mom`; LightGBM `lgb_f` (150 trees, 7 leaves, λ=10,
min-child=100); XGBoost `xgb_f` (depth 2, 150 trees, λ=10); CatBoost
`cat_f` (200 iterations, depth 6, L2=10 — depth/L2 edge, not the
smallest model); MLP `mlp_32x16_a01` (α=0.1, i.e. the *less*
regularized of its pair). Several selections sit at grid edges, so
grids may be too narrow; any heavy-regularization reading is bounded
to the linear/GAM families where the edge is actually hit, and is not
claimed for CatBoost or the MLP.

**Cost (repair B2).** No equal-compute cap exists in this benchmark —
recorded deviation, not a cap. Timed wall time in the sealed run
(423 s total; 416 s in timed stages): MLP 161.7 s base + 128.4 s roles
(393 fits), CatBoost 55.4 s (143 fits), LightGBM 14.5 s + roles 4.8 s +
placebos 17.1 s, GAM 12.3 s + roles 4.3 s, XGBoost 10.6 s, logistic
3.9 s + roles 1.4 s, HB 1.6 s. The comparison is
equal-information/equal-configuration-count, not equal-compute.

**Placebos (LightGBM, selected configuration) — scored against the
original all-three-collapse protocol.** At 576ff85 the protocol
required collapse (Δ ≥ 0 vs the strongest control) under **all three**
placebos, and the module's emitted expectation text then demanded it
of every placebo. Results against that protocol, precisely:

- *Label shuffle* — collapses both folds: Δ +0.00036
  [−0.00028, +0.00097] in 2021–22 and +0.00118 [+0.00072, +0.00164]
  in 2022–23 (point-wise both folds; CI-clear in 2022–23 only).
- *10-game time shift* — Δ +0.00015 [−0.00044, +0.00072] in 2021–22
  and +0.00039 [+0.000007, +0.00079] in 2022–23: the gain is erased
  point-wise in both folds, but the 2021–22 interval spans zero, so
  CI-clear collapse holds in 2022–23 only; a residual 2021–22 gain
  cannot be excluded.
- *30% missingness* — Δ −0.00047 [−0.00091, −0.00001] in 2021–22 and
  −0.00078 [−0.00118, −0.00038] in 2022–23: **fails** the original
  collapse check in both folds — the gain persists under dropout.

Post-hoc revision (repair round, after seeing these results — not
predeclared): treating only the shuffle as a null check and
time-shift/missingness as degradation checks. The accompanying
readings — feature redundancy across trailing horizons for the
missingness retention, stale-feature team identity for the soft
time-shift — are post-hoc interpretations of those two outcomes, not
protocol expectations. The evidence-emitted `expectations_by_placebo`
field carries this post-hoc split text (generated at repair time);
the historical all-three-collapse protocol above governs.

**Downstream transfer (#556 count core, gate-winner channel only).**
Pooled over 2,212 paired dev games at fixed pre-dev pace (99.262/48)
and matched shooting/other-event rates (arm source: gate winner
`logistic_roles`): margin RMSE 14.392 vs 14.589, Δ −0.196
[week-bootstrap diagnostic 95% CI −0.259, −0.130]; margin MAE 11.364
vs 11.511; total MAE 15.9071 vs 15.9075 (unchanged pooled); per-team
points MAE 9.777 vs 9.845 (RMSE 12.285 vs 12.363); turnover-count MAE
2.910 vs 3.020 per team-game (RMSE 3.629 vs 3.775). Per fold, margin
RMSE deltas are −0.215 (2021–22) and −0.176 (2022–23). The RMS
movement of matched margin predictions is 1.660 points, so the maximum
standalone RMSE gain is bounded by 1.660 — the realized −0.196 sits
well inside the bound and above the 1%-of-control-RMSE floor (0.146)
on the point estimate, but this is a fixed-pace single-channel
diagnostic on inspected dev seasons, not a game-model claim. The
winner is recorded for a later cycle only.

**Post-selection stress (exposed, no inference).** With the 2022-fold
configurations frozen, Gold pooled MAE: GAM 0.029182, logistic
0.029306, trees 0.02938–0.02940, #555 candidate 0.030917, MLP 0.030723,
HB 0.030903. Silver 2025–26: GAM 0.029572, logistic 0.029612, trees
0.02968–0.02978, candidate 0.030654. The direction of the dev result
persists on exposed seasons; no gate or Holm claim attaches.

**Verdict.** A valid gain over the strongest matched control exists and
passes the frozen gate, so expansion is not stopped; but the gain is
attributed to the shared trailing-feature/logit machinery. Direct
paired head-to-head contrasts give no evidence that trees beat the
linear logit at fixed information in either fold or pooled (all Holm
p ≥ 0.29; CatBoost marginally better point-wise in 2021–22 only). The
winner (`logistic_roles`) is recorded for a later cycle; this
comparison remains independent of #648.

## Limitations

- Inner selection is season-block validation (one inner target season
  for the 2021 fold), so configuration choice is noisier than the outer
  weekly protocol; both are strictly earlier-only.
- Trees/MLP fit the logit rate with exposure weights (grouped-rate
  regression), not a native grouped-binomial tree objective; the
  logistic/GAM/HB families use the exact binomial likelihood.
- `gam_splines` is a GAM-equivalent (additive penalized splines), not
  pygam; `hier_bayes` is MAP + Laplace reference, not full posterior
  sampling. Posterior predictive checks are reported for the selected
  configuration on the pre-2022 pool.
- Player-role features are trailing-minute-weighted aggregates of
  earlier box logs, not a projected-minutes model.
- No equal-compute cap: recorded per-family wall times differ by two
  orders of magnitude (MLP ≈290 s vs logistic ≈5 s all-in); the
  comparison is equal-information/equal-configuration-count. CatBoost
  is single-seed stochastic (no repeats); LightGBM/XGBoost are
  deterministic at the configured settings.
- The downstream test holds pace/shooting/other events at matched
  values by construction; pilot-only event channels (separate trips,
  and-ones, continuations) enter at their #555 control forecasts, which
  are identical across arms, so the transfer delta isolates the
  turnover channel.
- Historical clocks are retrospective date proxies; Gold/Silver are
  exposed. No enrollment/deployment claim follows.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_turnover_benchmark.py -q
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.evaluation.m12_turnover_benchmark \
  --data-root "$ROOT/data" --output /private/tmp/bil640-repair/turnover-evidence.json
"$ROOT/.venv/bin/ruff" check src/bil/evaluation/m12_turnover_benchmark.py tests/test_m12_turnover_benchmark.py
"$ROOT/.venv/bin/ruff" format --check src/bil/evaluation/m12_turnover_benchmark.py tests/test_m12_turnover_benchmark.py
PYTHONPATH=src "$ROOT/.venv/bin/mypy" src/bil/evaluation/m12_turnover_benchmark.py
```

Output refuses overwrite and must stay outside the repository; the data
tree is read-only; the evidence JSON carries input and module SHA-256
pins, the library-availability table, every recorded failure, and the
STEP-0 checks.
