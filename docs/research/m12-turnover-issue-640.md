# Nonlinear interactions on turnover risk (#640)

**December 14, 2026 · Original design · retrospective replay (development evidence) · no prospective claim**

Module: `src/bil/evaluation/m12_turnover_benchmark.py`
(`bil.evaluation.m12_turnover_benchmark`, version `m12-turnover-issue-640-v1`).
Tests: `tests/test_m12_turnover_benchmark.py` (15 synthetic tests).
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
  excluded from Holm by declaration (null diagnostics, not candidates).
  Gate: lower MAE in both folds, pooled week-CI upper < 0, pooled Holm
  rejection, ≥95% paired coverage, ≥20 weeks per fold, and ≤2% relative
  harm on supported prespecified safety slices (opening weeks,
  low support, high churn, high exposure; calibration also reported by
  predicted-risk bins and trade/churn share).
- **Placebos.** LightGBM at its selected configuration with (a) features
  time-shifted by 10 admitted team-games, (b) within-pool label shuffle,
  (c) 30% random feature missingness — train and evaluation both
  transformed; a genuine signal should collapse under all three.
- **Downstream.** For the gate winner (and, diagnostically, the best
  challenger when there is none) only the turnover channel changes in
  the #556 count core (`regulation_game`): fixed pre-dev pace, trailing
  prior-only shooting, #555-control other-event rates identical across
  arms. Transfer is measured on team points, totals and margin RMSE;
  the maximum standalone RMSE gain is bounded by the RMS movement of
  the matched margin predictions (reverse triangle inequality). Any
  winner is recorded for a later cycle only.
- **Stress.** Gold 2023–24/2024–25 and Silver 2025–26 are exposed
  post-selection stress only: the 2022-fold configuration frozen, no
  tuning, excluded from Holm and gates (MLP stress single-seed under the
  cost cap).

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

Reading: **nonlinearity is not the active ingredient.** Every tree
family beats the #555 candidate in both folds, but the regularized
linear logit on the same features is equal or better pooled
(logistic_roles Δ −0.001117 vs best tree catboost −0.000997), the ridge
stack beats the nonlinear stacker, and inner selection chose the most
regularized configuration in every family in both folds (logistic
λ=1000; LightGBM 150 trees/7 leaves/λ=10; XGBoost depth 2/150/λ=10;
CatBoost 200 iterations/depth 6/L2=10; GAM 4 knots/λ=1000). The gain
over #555 comes from the richer trailing feature set (multiple horizons
for offence/defence, opponent pressure, pace, support, rest) under
weekly binomial refits — not from flexible interactions. Player roles
add a small pooled gain for logistic (−0.000062 beyond base; negligible
in 2021–22, −0.000130 in 2022–23) and for LightGBM in 2022–23, are
neutral for GAM, and hurt the MLP. Hierarchical Bayes with
empirical-Bayes SDs (offence 0.060, defence 0.073 on the logit scale)
shrinks almost to the #555 candidate and ties it; its Laplace
posterior predictive check on the pre-2022 pool gives 90.6% coverage
for nominal 90% training-row intervals (labelled approximation, not
full posterior sampling). GAM splines are fold-unstable (worst arm in
2021–22, near-best in 2022–23 and in stress), which the gate correctly
rejects. Winner calibration (pooled): trial-weighted gap −0.00017
overall; opening weeks (n=537) −0.00395 with MAE −3.1% vs control;
low support −3.2%; high churn −3.7%; high exposure −3.5% — no safety
slice is harmed.

**Placebos (LightGBM, selected configuration).** Label shuffle destroys
the gain in both folds (Δ MAE +0.00036 in 2021–22, +0.00118 in 2022–23
vs the strongest control) and the 10-game time shift removes it
(+0.00015 in 2021–22), consistent with genuine earlier-information
signal. The 30%-missingness placebo does **not** collapse
(−0.00047 / −0.00078): with redundant trailing horizons the model
retains most of the signal under random feature dropout, which we read
as feature redundancy, not leakage (the shuffle/shift placebos bind).

**Downstream transfer (#556 count core, winner channel only).** Pooled
over 2,212 paired dev games at fixed pre-dev pace (99.262/48) and
matched shooting/other-event rates: margin RMSE 14.392 (winner) vs
14.589 (strongest control), Δ −0.196 points (−0.215 in 2021–22, −0.176
in 2022–23); margin MAE 11.364 vs 11.511; total MAE 15.9071 vs 15.9075
(unchanged pooled; −0.048 in 2021–22, +0.047 in 2022–23). The RMS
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
attributed to the shared trailing-feature/logit machinery, not to
nonlinear interactions, which do not improve on the linear model at
fixed information. The winner (`logistic_roles`) is recorded for a
later cycle; this comparison remains independent of #648.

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
  --data-root "$ROOT/data" --output /tmp/bil640/turnover-evidence.json
"$ROOT/.venv/bin/ruff" check src/bil/evaluation/m12_turnover_benchmark.py tests/test_m12_turnover_benchmark.py
"$ROOT/.venv/bin/ruff" format --check src/bil/evaluation/m12_turnover_benchmark.py tests/test_m12_turnover_benchmark.py
PYTHONPATH=src "$ROOT/.venv/bin/mypy" src/bil/evaluation/m12_turnover_benchmark.py
```

Output refuses overwrite and must stay outside the repository; the data
tree is read-only; the evidence JSON carries input and module SHA-256
pins, the library-availability table, every recorded failure, and the
STEP-0 checks.
