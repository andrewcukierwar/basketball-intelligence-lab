# #548 ratings graded against the ten-arm at shared possession keys (#607)

**December 12, 2026 · Original design · retrospective replay (development evidence) · no prospective claim**

Module: `src/bil/models/m12_possession_grading.py` (`bil.models.m12_possession_grading`, version
`m12-possession-grading-issue-607-v1`). Tests: `tests/test_m12_possession_grading.py` (10 synthetic
tests). Frozen inputs reused, never modified: #548 dated ratings (cached ratings CSV SHA-256
`7cdfb3f4…`, verified in-run; recomputed combined and prior-only MSEs match the #548 evidence to
<1e-6), #536 ten-arm replay fixture (`bil.evaluation.m12_reference.read_fixture`, digest-verified;
the regenerated fixture at `/private/tmp/bil570/reference-v1` from the #570 run), and
`bil.models.m12_luck.arm_metrics`/`paired_contrast` (seed 535).

**Why this issue exists (NB3).** #570's possession-level grading reused #548's own
prior-only/on-court-only parts on #548 possession keys; there was no grading of #548 against the
ten-arm at possession keys the two share. This study closes that gap on the intersection of #548
eval keys and #536 fixture keys. It is measurement for attribution only: #571 already retained
the ten-arm reference at game level, and no adoption claim is made here.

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

Arms (points per 100 possessions): `bil548_combined` (cached #548 ratings, hash-verified;
`scoring_intercept + Σ_seg share·(Σ_off off − Σ_def def)` on realized split-ledger segments),
`prior_only_bil` (standalone #548 prior-only prediction, exactly reproduced from the centered
components; validated vs #548 evidence), `residual_component_bil` (combined intercept + residual
components — a component, **not** #548's standalone `on_court_only` refit, which is not stored in
the cached ratings), `ten_arm_possession` (above), `ten_arm_base_possession` (fixture
`ensemble_base`), `team_daily_possession` (fixture `matched_team_daily`, context-matched view —
the clean team-daily possession analogue exists in the fixture, so it is graded rather than
skipped).

Common keys = #548 regular-season eval possessions ∩ fixture regular possessions with exact y
agreement (panel control points vs fixture y; 1 mismatch per Gold fold excluded and counted, 0 in
Silver) and full bil support. Bil support rate is 1.000 on every eval possession (every
share-weighted segment player appears in that day's rating snapshot; cold players carry their
prior-based ratings). Ten-arm coverage of bil eval keys is 0.875 / 0.872 / 0.864 — the fixture
pool is a subset (~87%) of #548's full pool, and grading is on that subset for both sides alike.
Reproducing the fixture-pinned pooled-Gold ten-arm level-free MSE (14251.63 here vs the #536 pin
14251.658; the residual is the two excluded y-mismatch possessions) cross-checks the join.

## Headline paired results (shared possession keys, retrospective replay)

Primary metric: level-free MSE (MSE − bias²) via `arm_metrics`; Δ = bil − ten-arm (positive
favours the ten-arm). Intervals: Monday-week paired bootstrap, 10,000 draws, seed 535.

| Fold (common n) | bil548_combined LF MSE | ten_arm LF MSE | ΔLF bil−ten [95%] | ΔMSE bil−ten [95%] |
| --- | --- | --- | --- | --- |
| Gold 2023–24 (210,323) | 14194.64 | **14151.19** | +43.46 [+38.36, +48.28] | +49.21 [+42.80, +55.54] |
| Gold 2024–25 (208,154) | 14390.67 | **14352.78** | +37.89 [+32.80, +43.07] | +47.26 [+41.41, +54.06] |
| Silver 2025–26* (210,318) | 14322.45 | **14277.48** | +44.96 [+39.90, +49.90] | +51.98 [+46.37, +57.51] |
| Gold pooled (418,477) | 14292.24 | **14251.63** | +40.62 [+37.01, +44.22] | +48.24 |

\* Silver is development-exposed and decides nothing (reported alongside).

Raw MSEs (same keys): bil 14200.73 / 14400.10 / 14329.65 vs ten-arm 14151.52 / 14352.84 /
14277.67. Bil level bias on the common subset is +2.47 / +3.07 / +2.68 pp100 (vs −0.43 / +0.06 /
−0.80 on #548's full eval keys — the fixture pool subset shifts the level, which is why the
level-free view is primary). Walk-forward calibrated MSEs (possession-level `a + b·pred` fit only
on strictly-earlier same-fold possessions; identity for the first week only in each fold) barely
move either side — bil 14197.11 / 14392.46 / 14323.89, ten-arm 14151.79 / 14353.47 / 14277.55 —
so the ordering is not a calibration artefact.

Secondary contrasts (ΔLF, Gold pooled): bil − ten-arm-base = +37.57 [+34.13, +40.98];
bil − team_daily_possession = +17.77 [+13.79, +21.83]; bil − prior_only = −19.32
[−21.62, −17.01] (the #548 on-court residual still beats its own prior at shared keys, consistent
with #548/#570). Per-fold bil−prior ΔLF: −17.25 / −20.78 / −20.40. The residual component alone
(LF 14198.67 / 14395.07 / 14326.36) sits within ~4–5 MSE of the combined rating, as in #548.

**Verdict (descriptive, falsification).** `ten_arm_level_free_advantage_on_shared_keys_both_gold_folds_retrospective`:
the ten-arm possession ensemble beats the #548 combined rating level-free in both Gold folds with
week intervals wholly above zero. This corroborates the game-level outcome of #570/#571 at
possession resolution and supports **retaining the ten-arm reference**; it establishes nothing
prospective and no player-attribution superiority claim for any arm.

## Game-level reconciliation (reported gap, not asserted identity)

Aggregating possession predictions to games (`Σ sign·pred/100` over graded common possessions,
sign from the pilot game table's home team) does **not** reproduce the fixture's projected game
ensemble, and is not expected to: the projected view uses projected minutes, game weights, and
the full game pool, while possession aggregation here uses realized lineups, possession weights,
and the ~87% fixture possession pool. Gaps vs `ensemble_all_projected` (the pre-head
game-weighted raw ensemble; per-arm fixture projections additionally carry calibrated heads):

| Fold | ten-arm agg vs ens. projected | bil agg vs ens. projected | actual full-pool agg vs fixture margin |
| --- | --- | --- | --- |
| Gold 2023–24 | MAE 4.71, RMSE-gap 5.93, corr 0.678 (n=1218) | MAE 5.09, RMSE-gap 6.36, corr 0.622 | MAE 0.79, RMSE-gap 1.20, corr 0.997 |
| Gold 2024–25 | MAE 4.84, RMSE-gap 6.04, corr 0.719 (n=1200) | MAE 5.03, RMSE-gap 6.29, corr 0.693 | MAE 0.66, RMSE-gap 1.12, corr 0.998 |
| Silver* | MAE 5.27, RMSE-gap 6.66, corr 0.650 (n=1216) | MAE 5.65, RMSE-gap 7.09, corr 0.606 | MAE 0.75, RMSE-gap 1.21, corr 0.997 |

Mean gaps ≈ 0 (−0.12…+0.10 for ten-arm), so the possession aggregates are on-scale but carry
~6 points RMSE of game-level disagreement with the projected ensemble — the minutes/weights/pool
difference, quantified. The actual-margin identity check (panel control points aggregated over
the full regular pool vs fixture margin) is near-exact but not exact (MAE ≈ 0.7–0.8, max 5–7
points): the split-ledger pool excludes a small set of possessions relative to official scores,
which bounds how exact any possession-to-game identity can be in either direction. 12 / 25 / 9
fixture games per season have no graded common possessions and are excluded from the ten-arm
aggregation (reference-missing games in the evidence).

## Limitations

- Retrospective replay throughout (Gold previously inspected, Silver development-exposed); no
  prospective claim for any arm.
- The ten-arm possession arm is the fixture's published possession ensemble used verbatim, not a
  recomputation from per-arm snapshots in this runner (see definition above). Cold-player
  handling is each adapter's frozen `checked_snapshot` semantics inside #536 — support is
  therefore fixture coverage, not a per-possession fallback flag.
- Grading pool is the intersection (~87% of #548 eval possessions); the excluded possessions are
  disproportionately whatever the m11 pool drops, so levels (not the level-free contrast) are
  pool-dependent — bil bias shifts by ~3 pp100 between pools.
- `residual_component_bil` is not #548's `on_court_only` refit (not stored in the cached ratings
  CSV); exact prior-only and combined arms are reproduced and validated, the residual is graded
  as the component it is.
- Walk-forward recalibration is a labelled diagnostic fit on strictly-earlier same-fold
  possessions; the in-slice calibrated view in `arm_metrics` is likewise never used to decide.
- Prediction-interval coverage is n/a: the fixture publishes no possession predictive SD and
  #548 rating uncertainties are rating uncertainties, not outcome SDs.
- Rest/travel are not joined on either side.

## Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src
# frozen #536 fixture (official replay; ~1 min, refuses overwrite) - see
# docs/research/m12-direct-margin-issue-570.md step 1 if regeneration is needed;
# this run used the existing /private/tmp/bil570/reference-v1 fixture.
python -m bil.models.m12_possession_grading \
  --data-root "$ROOT/data" \
  --split-root "$ROOT/data/processed/stint-split-v1-reviewed" \
  --ratings-csv /private/var/folders/3v/1hxvmw1s3_sdqzk17lv2bmgc0000gn/T/opencode/m12548/ratings.csv \
  --evidence-548 /private/var/folders/3v/1hxvmw1s3_sdqzk17lv2bmgc0000gn/T/opencode/m12548/evidence.json \
  --reference-fixture /private/tmp/bil570/reference-v1 \
  --output /tmp/bil607/evidence-final.json
```

Evidence JSON SHA-256 `87bdf9b5…39139` (runtime/memory telemetry inside is non-byte-reproducible),
runner wall time 24.3 s, peak RSS ≈ 2.5 GiB. Output refuses overwrite and must stay outside the
repo; the data tree and archived #349 files are read only.
