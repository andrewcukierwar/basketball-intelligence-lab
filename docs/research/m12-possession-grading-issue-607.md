# #548 ratings graded against the ten-arm at shared possession keys (#607)

**December 12, 2026 · Original design · retrospective replay (development evidence) · no prospective claim**

Module: `src/bil/models/m12_possession_grading.py` (`bil.models.m12_possession_grading`, version
`m12-possession-grading-issue-607-v1`). Tests: `tests/test_m12_possession_grading.py` (16 synthetic
tests). Frozen inputs reused, never modified: #548 dated ratings (cached ratings CSV SHA-256
`7cdfb3f4…`, verified in-run; recomputed combined and prior-only MSEs match the #548 evidence to
<1e-6, fail-closed tolerance 1e-3), #536 ten-arm replay fixture
(`bil.evaluation.m12_reference.read_fixture`, digest-verified; regenerated fixture at
`/private/tmp/bil570/reference-v1` from the #570 run), and `bil.models.m12_luck.arm_metrics`/
`paired_contrast` (seed 535).

**Why this issue exists (NB3).** #570's possession-level grading reused #548's own
prior-only/on-court-only parts on #548 possession keys; there was no grading of #548 against the
ten-arm at possession keys the two share. This study closes that gap on the intersection of #548
eval keys and #536 fixture keys. It is measurement for attribution only: #571 already retained
the ten-arm reference at game level, and no adoption claim is made here.

**Repair note (Opus review of PR #620, blocker B1).** The first version's headline contrast
compared the ten-arm side (which carries the frozen shared context head) against #548 ratings
alone (scalar intercept only) — most of that gap was context, not ratings. The primary contrast
below is therefore the like-for-like **context-matched** contrast; the uncodmatched contrast is
retained as a secondary labelled confounded-by-context. Uncodmatched numbers are unchanged from
the pre-repair run.

## Derived-comparator definition (ten-arm possession arm)

`ten_arm_possession` is the #536 fixture's `ensemble_all` possession prediction, verbatim, at
shared keys `(game_id, possession_seq)`. By construction in #536 it is the frozen
possession-weight ensemble over per-arm possession signals under the shared context base
(`base + w0 + Σ w_off_a·off_a + Σ w_def_a·def_a`): each arm's signal comes from its
strictly-earlier daily rating snapshot at the possession's *realized* lineup (cold players via
that arm's own `checked_snapshot` prior semantics). **No game-level calibration heads are applied**
— those heads are fit on projected-minutes game raws, and applying them per possession would be a
category error. The issue's lead-frozen design described recomputing these per-arm possession
predictions; the #536 fixture already publishes exactly that object with pinned scores, so fixture
values are used directly (provenance: fixture digest verification) and the game-level
reconciliation gap is reported instead of asserted away. It is a possession-level comparator built
from frozen ten-arm components, not a new official ten-arm output.

## Context head and the like-for-like primary contrast

Every fixture possession prediction (`ensemble_all`, `ensemble_base`, `matched_team_daily`,
`matched_hca`) includes the frozen shared context head
`base = level + γ·context` over `offense_home, margin_clipped, period_2, period_3, period_4,
overtime, end_of_period, final_two_minutes`, **fit through 2023-04-09 on 418,731 regular
possessions before 2023-07-01** (#536 context pin) — strictly before every graded possession, so
no eval-window leakage. The #548 arms carry only a scalar scoring intercept, no context terms.
Two added arms remove the confound:

- `bil548_context_matched` = fixture `matched_hca` (the context-only arm; its own signal is zero,
  so `matched_hca = base`) **plus** the #548 player signal
  (`bil548_combined − scoring_intercept`). Same context base as the ten-arm side.
- `context_only_hca` = `matched_hca` alone (decomposition).

Arms (points per 100 possessions): `bil548_combined`, `bil548_context_matched`,
`context_only_hca`, `ten_arm_possession`, `ten_arm_base_possession` (fixture `ensemble_base`),
`prior_only_bil` (standalone #548 prior-only, exactly reproduced from the centered components;
validated vs #548 evidence), `residual_component_bil` (combined intercept + residual components —
a component, **not** #548's standalone `on_court_only` refit, which is not stored in the cached
ratings), `team_daily_possession` (fixture `matched_team_daily`, context-matched view).

Common keys = #548 regular-season eval possessions ∩ fixture regular possessions with exact y
agreement (panel control points vs fixture y; 1 mismatch per Gold fold excluded and counted, 0 in
Silver) and full bil support. Bil support rate is 1.000 on every eval possession (every
share-weighted segment player appears in that day's rating snapshot; cold players carry their
prior-based ratings). Ten-arm coverage of bil eval keys is 0.875 / 0.872 / 0.864 — the fixture
pool is a subset (~87%) of #548's full pool, and grading is on that subset for both sides alike.
Reproducing the fixture-pinned pooled-Gold ten-arm level-free MSE (14251.63 here vs the #536 pin
14251.658; the residual is the two excluded y-mismatch possessions) cross-checks the join.

## Headline paired results (shared possession keys, retrospective replay)

**Primary (context-matched like-for-like):** level-free MSE (MSE − bias²) via `arm_metrics`;
Δ = arm − ten-arm (positive favours the ten-arm). Intervals: Monday-week paired bootstrap,
10,000 draws, seed 535.

| Fold (common n) | bil_ctx LF MSE | ctx-only LF MSE | ten_arm LF MSE | ΔLF bil_ctx−ten [95%] | ΔLF bil(no ctx)−ten [95%] (secondary, confounded) |
| --- | --- | --- | --- | --- | --- |
| Gold 2023–24 (210,323) | 14159.24 | 14188.50 | **14151.19** | +8.06 [+5.29, +10.84] | +43.46 [+38.36, +48.28] |
| Gold 2024–25 (208,154) | 14359.97 | 14393.15 | **14352.78** | +7.18 [+4.00, +10.35] | +37.89 [+32.80, +43.07] |
| Silver 2025–26* (210,318) | 14286.47 | 14318.17 | **14277.48** | +8.99 [+5.49, +12.74] | +44.96 [+39.90, +49.90] |
| Gold pooled (418,477) | 14259.13 | 14290.48 | **14251.63** | +7.51 [+5.14, +9.81] | +40.62 [+37.01, +44.22] |

\* Silver is development-exposed and decides nothing (reported alongside).

**Decomposition (Gold pooled):** of the uncodmatched level-free gap (+40.62 MSE), the context
head accounts for ≈33 points: the context-only arm alone (LF 14290.48) already beats
`bil548_combined` alone (14292.24) level-free, and putting #548's player signal on the same
context base (`bil548_context_matched`, 14259.13) leaves a residual ten-arm advantage of only
**+7.51 [+5.14, +9.81]** pooled (+8.06 / +7.18 per Gold fold). The direction survives the repair
— the ten-arm possession ensemble still beats the context-matched #548 rating in both Gold
folds — but the rating-attributable margin is ≈8 MSE points, not ≈40. Raw-MSE context-matched
deltas: +9.02 / +9.60 / +13.22 (Gold 23–24 / 24–25 / Silver). Walk-forward calibrated MSEs
(possession-level `a + b·pred` fit only on strictly-earlier same-fold possessions; identity for
the first week only in each fold) barely move either side and are in the evidence JSON.

Like-for-like team-daily contrast (both sides carry `base`): `bil548_context_matched` −
`team_daily_possession` ΔLF = **−15.86 / −14.53 / −13.94** per fold (bil context-matched *beats*
the team-daily possession arm like-for-like; the pre-repair +17.77 pooled figure was the same
context confound and is retired). Secondary context-matched: bil_ctx − ten-arm-base ΔLF and
bil − prior_only ΔLF (≈ −19 pooled, no context on either side — the #548 on-court residual still
beats its own prior at shared keys, consistent with #548/#570) are in the evidence JSON.

**Verdict (descriptive, falsification).**
`ten_arm_level_free_advantage_over_bil548_context_matched_on_shared_keys_both_gold_folds_retrospective`:
the ten-arm possession ensemble beats the context-matched #548 rating level-free in both Gold
folds by ≈7–8 MSE with week intervals wholly above zero. This corroborates the game-level
outcome of #570/#571 at possession resolution and supports **retaining the ten-arm reference**;
it establishes nothing prospective and no player-attribution superiority claim for any arm.

## Pool selection (~13% dropped possessions)

The graded common pool excludes 29,987 / 30,502 / 33,096 eval possessions per fold (12.4% /
12.8% / 13.6%) that are absent from the m11 fixture pool (plus 1 y-mismatch per Gold fold).
Exact panel-y means: full eval pool 115.16 / 114.44 / 115.44 pp100; graded common pool
112.27 / 111.42 / 111.95; **dropped possessions 135.48 / 135.00 / 137.63** — the dropped
possessions score ≈24 pp100 higher on average (exact, computed from panel y; consistent with
the bil level-bias shift from −0.43 on full keys to +2.47 on common keys in Gold 2023–24). This
characterizes *what* is dropped, not *why*: the m11 pool-selection mechanism is not characterized
here, and generalization of these grades beyond the graded common pool is uncharacterised. The
level-free primary view is used precisely because levels are pool-dependent.

## Game-level reconciliation (reported gap, decomposed)

Aggregating possession predictions to games (`Σ sign·pred/100` over graded common possessions,
sign from the pilot game table's home team) does **not** reproduce the fixture's projected game
ensemble, and is not expected to: the projected view uses projected minutes, game weights, and
the full game pool, while possession aggregation here uses realized lineups, possession weights,
and the ~87% fixture possession pool. The gap is decomposed at identical possessions/signs:

| Fold | ten-arm agg vs ens. projected (pre-head) | actual common-pool agg vs fixture margin (pool exclusion) | ten-arm agg vs actual common agg (same pool) | actual full-pool agg vs fixture margin |
| --- | --- | --- | --- | --- |
| Gold 2023–24 | MAE 4.71, RMSE-gap 5.93, corr 0.678 (n=1218) | MAE 6.53, RMSE-gap 8.18, corr 0.872 | MAE 11.60, RMSE-gap 14.82, corr 0.442 | MAE 0.79, RMSE-gap 1.20, corr 0.997 |
| Gold 2024–25 | MAE 4.84, RMSE-gap 6.04, corr 0.719 (n=1200) | MAE 6.66, RMSE-gap 8.28, corr 0.873 | MAE 11.67, RMSE-gap 14.84, corr 0.472 | MAE 0.66, RMSE-gap 1.12, corr 0.998 |
| Silver* | MAE 5.27, RMSE-gap 6.66, corr 0.650 (n=1216) | MAE 7.16, RMSE-gap 8.96, corr 0.858 | MAE 11.90, RMSE-gap 15.08, corr 0.466 | MAE 0.75, RMSE-gap 1.21, corr 0.997 |

Games aggregated but absent from the reference: `aggregated_missing_games` 0 / 5 / 5; reference
games with no graded common possessions excluded: 12 / 25 / 9. Reading: pool exclusion alone
moves the aggregated actual margin by MAE ≈6.5–7.2 points from the official margin; at the same
(common) possessions the ten-arm aggregate tracks the actual aggregate with MAE ≈11.6–11.9
points (the accumulated per-possession rating error over a game, consistent with game-level
ten-arm RMSE ≈14); and the two *predictions* (aggregated vs projected) disagree by RMSE ≈6
because their errors are correlated. These components do not add linearly and are reported
separately rather than summed. The full-pool actual identity is near-exact but not exact
(MAE ≈0.7–0.8, max 5–7 points): the split-ledger pool excludes a small set of possessions
relative to official scores, which bounds how exact any possession-to-game identity can be.

## Limitations

- Retrospective replay throughout (Gold previously inspected, Silver development-exposed); no
  prospective claim for any arm.
- The ten-arm possession arm is the fixture's published possession ensemble used verbatim, not a
  recomputation from per-arm snapshots in this runner (see definition above). Cold-player
  handling is each adapter's frozen `checked_snapshot` semantics inside #536 — support is
  therefore fixture coverage, not a per-possession fallback flag.
- Grading pool is the intersection (~87% of #548 eval possessions, and the dropped possessions
  score ~24 pp100 higher — see Pool selection); levels are pool-dependent, the level-free
  context-matched contrast is the primary view.
- The context-matched bil arm places #548's player signal on the fixture context base; it is a
  constructed comparator for like-for-like measurement, not a #548 model output. The uncodmatched
  bil arm remains the pure #548 rating.
- `residual_component_bil` is not #548's `on_court_only` refit (not stored in the cached ratings
  CSV); exact prior-only and combined arms are reproduced and validated, the residual is graded
  as the component it is.
- Walk-forward recalibration is a labelled diagnostic fit on strictly-earlier same-fold
  possessions per fold; the **pooled-Gold** walk-forward pool crosses seasons (strictly-earlier
  known days across both Gold folds combined) and is descriptive only, not "same-fold". The
  in-slice calibrated view in `arm_metrics` is likewise never used to decide.
- Prediction-interval coverage is n/a: the fixture publishes no possession predictive SD and
  #548 rating uncertainties are rating uncertainties, not outcome SDs.
- Rest/travel beyond the frozen context head's eight columns (offense_home, margin_clipped,
  period indicators, overtime, end-of-period, final-two-minutes) are not joined on either side;
  the ten-arm side *does* use that frozen context head (fit through 2023-04-09, pre-eval).

## Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src
# frozen #536 fixture (official replay; ~1 min, refuses overwrite) - see
# docs/research/m12-direct-margin-issue-570.md step 1 if regeneration is needed;
# this run used the existing /private/tmp/bil570/reference-v1 fixture.
# (CLI is cwd-independent: it anchors to the repo root holding the cohort
# registration; run from anywhere with absolute paths.)
python -m bil.models.m12_possession_grading \
  --data-root "$ROOT/data" \
  --split-root "$ROOT/data/processed/stint-split-v1-reviewed" \
  --ratings-csv /private/var/folders/3v/1hxvmw1s3_sdqzk17lv2bmgc0000gn/T/opencode/m12548/ratings.csv \
  --evidence-548 /private/var/folders/3v/1hxvmw1s3_sdqzk17lv2bmgc0000gn/T/opencode/m12548/evidence.json \
  --reference-fixture /private/tmp/bil570/reference-v1 \
  --output /tmp/bil607/evidence-repair.json
```

Evidence JSON SHA-256 `1a6dcae2…53a8eb` (runtime/memory telemetry inside is non-byte-reproducible),
runner wall time 27.7 s, peak RSS ≈ 2.51 GiB. Output refuses overwrite and must stay outside the
repo; the data tree and archived #349 files are read only.
