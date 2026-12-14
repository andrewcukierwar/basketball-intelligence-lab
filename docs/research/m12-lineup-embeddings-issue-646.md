# Player embeddings, Deep Sets and multi-task lineup residuals (#646)

**December 14, 2026 · Original design · retrospective development replay on pinned historical artifacts · no prospective claim**

Module: `src/bil/models/m12_lineup_embeddings.py`
(`bil.models.m12_lineup_embeddings`, version `m12-lineup-embeddings-issue-646-v1`).
Tests: `tests/test_m12_lineup_embeddings.py` (17 synthetic tests).
Sealed evidence: JSON written by the module CLI (exclusive-create, outside
the repo), SHA-256
`ec4589e097e73475b65cdcbdddc1f7708d9c65806ef2c36fa972007a4a290b11`;
module SHA-256 `1e663635402745b5697b41fc05678175d2519ea5cfa16b7e325c0f95b4013eec`
(matching the committed module). Runtime 404.4 s, peak RSS 3.44 GB
(2 threads; telemetry labelled non-reproducible in the evidence).

**Verdict: no supported interaction; retain the additive and shrunk-linear
controls.** Several corrections beat the additive reference on fresh
lineups (below), but every candidate fails the frozen gate's shuffle
criterion: destroying the defense side (edge shuffle) leaves most of the
gain intact, so the gain is not attributable to with/against interaction —
it is predominantly offense-side trait main-effect / shrinkage recovery
(the #565 caveat). No candidate beats the informed #641-export additive
either. Per the stop rule, Set Transformer is not eligible, GNN is skipped
(no dated informative edges), and interaction credit stays outside the
individual rating.

## Question

Can role-conditioned interactions predict future points on NEW lineups
beyond an additive player rating and a shrunk linear interaction? With
~98% of opposing lineup pairs seen in one game (#565), exact-combination
memorization is a weak bet, so the primary slice is **fresh offense
lineups**: the dominant-segment offense five never appears with positive
weight in the training window.

## STEP 0 — designated baselines reproduced before building

All reruns on the pinned artifacts in this worktree, before the #646
module was run:

| Baseline | Published | Reproduced | Tolerance / diff |
| --- | --- | --- | --- |
| #565 additive MSE 2023-24 / 2024-25 / 2025-26 | 14063.0 / 14263.2 / 14168.9 (doc rounded) | 14062.980 / 14263.201 / 14168.917 | ≤0.02 (rounding) |
| #565 Gold-pooled trait ΔMSE (creation×usage, spacing, usage×pressure) | −2.34 / −0.48 / −1.06 | −2.337 / −0.478 / −1.063, CIs matching | ≤0.005 |
| #565 2025-26 single-game pair share | 0.9803 | 0.980350 | 5e-5 |
| #566 Gold-pooled Δ log-loss rim / TOV / OREB | −9.0e-6 / +3.7e-6 / −1.04e-4 | −8.98e-6 / +3.74e-6 / −9.53e-5 | rim/TOV at rounding; OREB within 1e-5 (doc table) |
| #641 FT-aware dev MSE 2021-22 / 2022-23 (export reconstruction in-run) | 14012.584 / 13942.868 | 14012.584296 / 13942.868104 | ≤3e-4 (fail-closed gate 0.25) |

#640 context consumed as recorded: winner `logistic_roles`, downstream
pooled margin-RMSE delta −0.196 with RMS-movement bound 1.660
(`docs/research/m12-turnover-issue-640.md`). That channel is a team-game
midnight forecast — a different estimand from realized-lineup possessions
— so it is cited in the evidence, never used as a possession feature
(deviation recorded below). #641 verdict (retain v1 weights; FT-aware
delta −0.018 pooled, nil) and the #223-NOT-built disclosure are carried
forward unchanged. Roadmap decision rules (`post-m12-roadmap.md`):
advance only with lower primary loss in both dev seasons vs the strongest
prespecified matched control, pooled paired 95% upper < 0, ≥95% paired
coverage, ≥20 weeks per required slice, ≤2% supported-slice harm, Holm
over the searched family — implemented as `interaction_gate` in code.

## Library availability (checked, nothing installed)

| Library | Status | Consequence |
| --- | --- | --- |
| numpy / scipy / sklearn / duckdb | available (2.5.5 / 1.18.1 / 1.9.1 / 2.0.1) | panel, solver, sparse pooling run |
| torch | **missing** | Deep Sets is a small numpy implementation at fixed capacity (no torch claims); architecture/seeds/iterations frozen in code |
| lightgbm / xgboost / catboost | available | not used (no tree family in the #646 question; importing the #640 module only for its VERSION string is lazy) |
| pygam / pymc / statsmodels / tabpfn | missing | no GAM-equivalent/posterior/TabPFN claims; TabPFN family **skipped with reason** (not importable; no download) |

## Protocol (frozen in the module docstring before the scored run)

- **Folds.** Earlier-only dev 2021-22 / 2022-23 (eval seasons 2021, 2022),
  regular-season possessions. Skill-parameter fits (2019-20/2020-21
  targets, #546 frozen grid) and all tuning/calibration information are
  strictly before each outer origin and before 2023-07-01 (fail-closed
  date checks in code and tests). Inner selection uses the season before
  the eval season with its own 730-day window and fresh-slice delta-MSE;
  grids are matched (3 points per searched family).
- **Baselines (identical keys, fallbacks included).**
  `additive` = #547 solver (ridges 4000/8000) on the 730-day window before
  the eval season (the #565 reference shifted to dev folds);
  `team_only` = shrunk team offence/defence effects (4000/8000) on the
  regular training window; `informed_export` = additive prediction from
  the SHA-pinned #641 export ratings (past-only weekly checkpoints;
  0 missing player slots on either dev fold).
- **Candidates** (bounded corrections ±2.0 pp100 on the same additive,
  same regular-season training residuals):
  `fixed_traits` (three #565 interactions jointly ridge-shrunk — the
  shrunk-linear control), `lowrank_trait` (bilinear with/against form on
  mean-pooled core traits, cross-matrix SVD-truncated to rank 3),
  `lowrank_id` (per-player off/def embeddings dim 4, full-batch Adam;
  zero embedding = cold-role fallback), `deepsets_idfree` (ID-free
  per-player encoder on 17 past-only skill channels + log appearances +
  fallback rate; separate offensive/defensive mean-pooled groups),
  and `deepsets_multitask_<event>` adding one masked event head at a time
  (`fg3_attempt_present`; `scoreless_possession`) vs capacity-matched
  event-only single-task baselines (same encoder, wd reused from the
  single-task selection — no extra search).
- **Stats.** Primary: future possession MSE on the fresh-offense slice.
  10,000 Mon–Sun ET week resamples (seed 535) primary, whole-game
  sensitivity. Holm per scope {2021, 2022, pooled} over the six
  candidate-vs-additive fresh contrasts (two-sided week-bootstrap p;
  the gate additionally requires negative deltas, so a significantly
  *harmful* arm's small two-sided p cannot pass). Gold/Silver are not
  scored (exposed; a later cycle owns stress).
- **Placebos (diagnostics, excluded from Holm).** Edge shuffle (defense
  pooled representation permuted across eval possessions), actor shuffle
  (player features permuted within date / embedding rows permuted),
  label-shuffle retrain (Deep Sets representative).
- **Decomposition.** Every candidate prediction reconstructs exactly as
  `intercept_context + neutral_player_sum + interaction_correction`
  (max abs error 0.0 in-run); team-only is separate. No context head at
  dev origins (#607 head inadmissible per #641) and no #223 offset
  (not built; no score-state columns). Scored lineups are future
  *realized* lineups; projected lineups never enter.

## Results

Panel (regular possessions): 2019-20 209,182; 2020-21 212,852; 2021-22
239,501 (fresh 215,495); 2022-23 240,280 (fresh 208,474). Trait
availability ≥99.98%. Fresh-pair diagnostic slice is 99.9% of eval
possessions (239,291 / 240,191), as expected from the #565 audit.

### Baselines (all-regular MSE; fresh in parentheses)

| Fold | additive | team_only | informed_export |
| --- | ---: | ---: | ---: |
| 2021-22 | 14022.53 (14025.12) | 14034.95 (14037.16) | **14012.58 (14015.39)** |
| 2022-23 | 13957.72 (13946.52) | 13972.50 (13959.81) | **13942.87 (13930.89)** |
| pooled fresh | 13986.47 | — | **13973.84** |

### Headline: candidates vs additive (fresh slice, primary)

Pooled fresh additive MSE = 13986.47. ΔMSE negative = candidate better.
Week CI is the 10,000-draw primary; game CI is sensitivity (agreeing).

| Candidate | 2021 Δ | 2022 Δ | pooled Δ [week 95%] | level-free | vs fixed (pooled Δ) | vs informed (pooled Δ) | Holm pooled p |
| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| fixed_traits | −1.22 | −2.56 | −1.88 [−2.64, −1.10] | −1.70 | — (control) | +10.75 | 0.0012 |
| lowrank_trait | −2.66 | −6.46 | −4.53 [−5.83, −3.23] | −3.37 | −2.65 [−3.70, −1.62] | +8.10 | 0.0012 |
| lowrank_id | +4.24 | +3.83 | **+4.04** [+2.91, +5.24] | +4.08 | +5.91 | +16.66 | 0.0012* |
| deepsets_idfree | −0.23 | −6.24 | −3.18 [−4.41, −2.05] | −2.46 | −1.31 [−2.46, −0.20] | +9.45 | 0.0012 |
| multitask fg3 | −0.04 | −0.56 | −0.29 [−0.46, −0.14] | −0.13 | +1.58 | +12.33 | 0.0012 |
| multitask scoreless | −0.07 | −8.12 | −4.03 [−5.60, −2.54] | −2.86 | −2.15 [−3.61, −0.76] | +8.60 | 0.0012 |

\* Two-sided Holm rejection in the *harmful* direction; the gate's
negative-delta requirements block it. All-regular pooled deltas agree in
sign (fixed −1.99; lowrank_trait −4.44; deepsets −3.25; scoreless −4.10;
fg3 −0.31; lowrank_id +3.84). Transfer (export + correction vs export,
fresh): fixed +0.73 [week CI wholly positive — harmful], lowrank_trait
−0.39 [−1.44, +0.71], deepsets −0.64 [−1.34, +0.02], scoreless −0.85
[−1.69, −0.04], fg3 −0.09, lowrank_id +4.07 — no candidate beats the
informed prior by a gate-clearing margin, and every candidate remains
8–17 MSE points *worse* than the informed export on its own additive base.

Inner-selected configurations: fixed_traits λ=1000 (2021) / 100000 (2022);
lowrank_trait λ=10000 both folds; lowrank_id wd=0.01 both folds (inner
deltas positive — least-bad harmful); deepsets wd=1.0 both folds (grid
edge; heavier decay untested — recorded limitation).

### Why the gate fails: shuffles (pooled fresh ΔMSE vs additive)

| Candidate | edge shuffle | actor shuffle | label-shuffle retrain |
| --- | ---: | ---: | ---: |
| fixed_traits | −0.71 (retains gain) | n/a (see docstring) | — |
| lowrank_trait | −3.37 (retains 74%) | +0.82 (collapses) | — |
| lowrank_id | +4.06 | +2.51 | — |
| deepsets_idfree | −2.62 (retains 82%) | +0.26 (collapses) | −0.22 (collapses vs −3.18) |
| multitask fg3 | −0.27 | −0.24 | — |
| multitask scoreless | −3.30 (retains 82%) | +0.35 (collapses) | — |

Reading: destroying *who the defenders are* (edge) barely dents the
gains, while destroying *which player carries which skills* (actor)
removes them. The learned signal is therefore offense-side player-trait
main effects (plausibly shrinkage recovery of the additive solver, the
#565 caveat), not with/against interaction. The label-shuffle retrain
collapsing shows the association is in the training residuals — it does
not rescue interaction attribution. Per the frozen gate and the issue
stop rule ("performance survives destroying identities"), no candidate
is supported as an interaction model. Fold instability compounds this
for the neural families: deepsets correction SD 0.13 (2021) vs 1.14
(2022) with clip rates 0% vs 18%; multitask-scoreless SD 0.01 vs 1.35
(clip 0% vs 50%); lowrank_id saturates the ±2 clip on ~90% of rows in
both folds and is harmful everywhere.

### Event heads (secondary, Brier lower better)

| Event | Fold | multitask | event-only single-task |
| --- | --- | ---: | ---: |
| fg3_attempt_present | 2021-22 | 0.2189 | **0.2175** |
| fg3_attempt_present | 2022-23 | 0.2142 | **0.2133** |
| scoreless_possession | 2021-22 | 0.2500 | **0.2494** |
| scoreless_possession | 2022-23 | 0.2493 | 0.2493 |

Multitask heads do not beat their capacity-matched single-task
counterparts on either event (fg3 slightly worse in both folds;
scoreless at prevalence level). Main-task multitask deltas above are
likewise not supported (gate).

### Invariance and safety audits

- Player-order permutation: max abs prediction diff **0.0 exactly** for
  all pooling families on both folds (in-run audit + synthetic test via
  the pooling builder; sparse CSR canonical order makes this bitwise).
- Side-swap: additive swap algebra exact in tests
  (`pred_swap = 2·intercept − pred`); in-run mean |Δ| under off/def swap
  is reported as a diagnostic (deepsets 0.02/1.37, lowrank_trait
  1.32/1.37 across folds) — no antisymmetry is claimed, because the
  reversed possession is a different estimand.
- Safety slices (pooled, supported = n≥200 and ≥20 weeks): no candidate
  harms a supported slice by >2% relative MSE (largest rel. harm
  +0.11% for lowrank_id on cold_role). Season-opening (first 28d) has
  <20 weeks pooled and is reported inconclusive-descriptive, as in #640.
  Slice sizes pooled: low_history 67,147; cold_role 6,580; traded 21,277;
  mixed 26,085.

### Gates for larger families

- **Set Transformer: not eligible, not tested.** Gate
  (`set_transformer_eligible`): requires a gate-supported candidate; none
  passed. Recorded in evidence `gates.set_transformer`.
- **GNN: skipped with reason.** `gnn_eligible(n_dated_edges=0,
  edges_informative=False)` → False: no dated informative edge list is
  built in #646; co-play/matchup aggregates are not dated edges. No
  spatial-graph claim is made anywhere in this study.

## Limitations and deviations

- Corrections train on in-sample training-window additive residuals (as
  in #565); trait gains can partly be shrinkage recovery — bounded here
  by level-free deltas, the vs-fixed contrasts, and the shuffle audits,
  all of which point away from interaction attribution.
- Torch absent → numpy Deep Sets at fixed capacity (H1=24, H2=8, head 8,
  200 full-batch Adam steps). Selected wd sits at the grid edge (1.0) in
  both folds; the grid was not extended after seeing outcomes.
- The #641 export consumed is the FT-aware arm (the only exported arm);
  #641 retained v1 weights after a nil delta (−0.018 pooled). The
  informed-prior arm is therefore labelled with that provenance; it
  never decides interaction credit.
- #640's `logistic_roles` winner is consumed as recorded context only
  (team-game midnight estimand ≠ realized-lineup possessions).
- Event heads are possession-derived auxiliaries (segment fg3 presence,
  scoreless possessions), not the #640 turnover channel; no possession
  turnover label exists in the split ledgers used here.
- No context head at dev origins; #223 rolling offset NOT built (no
  score-state columns; not fabricated), exactly as in #641.
- Historical clocks are retrospective date proxies; dev folds were
  previously inspected (#546/#547/#641 lineages) — development evidence,
  not prospective support. Gold/Silver stress not scored here.

## Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_lineup_embeddings.py -q
PYTHONPATH=src OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 \
"$ROOT/.venv/bin/python" -m bil.models.m12_lineup_embeddings \
  --data-root "$ROOT/data" \
  --split-root "$ROOT/data/processed/stint-split-v1-reviewed" \
  --export /private/tmp/bil641/run3/impact-ftaware-export-2026-12-13.csv \
  --output /private/tmp/bil646/final/evidence.json   # refuses to overwrite; outside repo
"$ROOT/.venv/bin/ruff" check src/bil/models/m12_lineup_embeddings.py tests/test_m12_lineup_embeddings.py
"$ROOT/.venv/bin/ruff" format --check src/bil/models/m12_lineup_embeddings.py tests/test_m12_lineup_embeddings.py
PYTHONPATH=src "$ROOT/.venv/bin/mypy" src/bil/models/m12_lineup_embeddings.py
```

Step-0 reruns (same pins): `python -m bil.models.m12_complementarity`
(#565, SHA `141cd07e…`) and `python -m bil.models.m12_style_interactions`
(#566, SHA `72c3ecf4…`), outputs under `/private/tmp/bil646/step0/`.
