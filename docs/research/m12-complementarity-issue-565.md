# M12.7.1 lineup complementarity with transferable traits (#565)

**December 12, 2026 · Original design · retrospective development replay on pinned historical artifacts · no prospective claim**

Module: `src/bil/models/m12_complementarity.py` (`bil.models.m12_complementarity`).
Tests: `tests/test_m12_complementarity.py` (synthetic only).
Evidence JSON (local `/tmp`, refuse-overwrite): audit + evaluation, SHA-256
`a6b55b56ed1ecf75454c08f70d18a37f8278938e2c5956e37babb856662fafc2`
(`evidence-v2.json`, regenerated for the PR #601 repair; numeric deltas/CIs
identical to the `82dff27` evidence except the 12 single-cluster CI fields
that NB4 now reports as null — see handoff); module SHA-256
`84d45ce6bfc488503d93cf12a51ae84bc0dd3946bee8ac552a26114403ff294a`
(matching the committed module). Runtime 83.4 s, peak memory ~1.74 GiB.

**Claim boundary.** Every number below is an observed-lineup diagnostic on later
possessions. Nothing here is a pregame projection: pregame use would require
projected lineups, which are out of scope for #565. The downstream contract is
the bounded `trait_correction(state, model)` function (Section 5).

## STEP 0 — possession/lineup keys actually available

| Source | Keys / fields used |
| --- | --- |
| `possession_segment.parquet` (stint-split-v1-reviewed) | `game_id, stream_revision, possession_seq, stint_seq` session grain; `game_date, observed_date, season_type`; `offense_team_id, defense_team_id`; `home_lineup_id, away_lineup_id` (each is `team:splayer1-splayer2-...` with player ids sorted); `exposure_ms, possession_weight, control_points` |
| `stint_ledger.parquet` | `(game_id, stream_revision, stint_seq)` → `home_players, away_players` (5 ids per side, stint order) |
| #547 `_load_season` panel (reused verbatim) | One row per possession keyed by `(game_id, stream_revision, possession_seq)` **in `(game_date, game_id, possession_seq, stint_seq)` order**, with `known_day = max(game_date, observed_date)`, `season_type`, offense/defense team, `control_points` summed over segments; per-segment arrays `seg_offense`/`seg_defense` (5 player ints per segment) and `seg_share` (`possession_weight`, validated to sum to 1 per possession). There is **no stored lineup-id column** on this panel: a lineup key is derived per segment as the sorted 5-tuple of that side's players; an opposing pair key is the unordered (sorted) pair of the two side keys. This is equivalent to the `home/away_lineup_id` strings (team prefix + sorted ids) up to the team prefix. |
| #546 `WalkEngine.snapshot(player_id:str, origin, season, params)` | `PlayerDailyState` with 17 channels; the `candidate_decay_shrunk` arm rate + `fallback` flag per channel is the skill input. Origin = possession `known_day`; the engine admits only games with both dates strictly before the origin. Possession player ints are converted to the skills string ids. |
| Clusters | Whole game = `int(game_id)`; week = Monday ordinal of `known_day` (Eastern, as in #547). |

## 1. Sparsity audit (AC1, first half)

Frozen definition (declared in code before scoring): regular-season segments
only; pair = unordered `{home_lineup_id, away_lineup_id}`; a pair is
single-game when its segments span exactly one distinct `game_id` in the
season — **zero-weight segments still register an appearance** (they add zero
exposure); exposure = `sum(possession_weight)`. Manifest lineage and the
`possession_segment` parquet hash are verified before reading.

| Season (start year) | Weighted exposure | Pairs | Single-game pairs | Single-game share |
| --- | ---: | ---: | ---: | ---: |
| 2018-19 | 241,195 | 55,664 | 55,360 | 96.48% |
| 2019-20 | 209,182 | 50,739 | 50,557 | 97.59% |
| 2020-21 | 212,852 | 49,143 | 48,839 | 96.32% |
| 2021-22 | 239,501 | 56,794 | 56,593 | 98.03% |
| 2022-23 | 240,280 | 56,214 | 55,961 | 97.04% |
| 2023-24 | 240,310 | 57,079 | 56,741 | 96.26% |
| 2024-25 | 238,656 | 58,616 | 58,375 | 97.56% |
| **2025-26** | **243,414** | **64,728** | **64,517** | **98.0350%** |

**Reproduction of the claimed 98.03% (2025-26): exact within rounding**
(0.98034977…). The zero-weight-appearance rule is load-bearing: counting
distinct games using only positive-weight segments gives 98.24% for 2025-26,
and single-segment ("stable-like") possessions give 98.19%. Pair-repeat
possessions are correspondingly rare in the evaluation slices (Section 3):
exact opposing-pair repeats contribute only 45–293 scored possessions per fold.

## 2. Frozen traits and interactions

Skill inputs are strictly-earlier #546 candidate rates at the possession
`known_day` (params fitted on the #546 fit cohorts — `fit_seasons=(2019, 2020)`,
i.e. 2019-20 and 2020-21 targets, strictly pre-2021-22, on the frozen #546
grid; `fg3_pct`'s fitted candidate is the no-decay career sum, coinciding with
the #546 selected arm). A fallback arm (no supported exposure) is missing,
never a measured zero.

Per player: spacing `= fg3_share × fg3_pct`; creation `= ast_per_36`; usage
`= fga_per_36`; rim protection `= dreb_per_36 + 2.0 × blk_per_36` (declared
weight, never tuned); pressure `= stl_per_36`.

Per five-player lineup (symmetric aggregates; permutation invariant, tested
over all 120 permutations): `spacing` = mean spacing; `creation_mean` = mean
creation; `usage_hhi` = Herfindahl `Σ sᵢ²` of usage shares
over known players; `usage_sum_fga` = Σ usage; `rim_protection` = mean
protection; `pressure` = mean pressure. A component needs ≥3 known players,
else it is unavailable, with known counts carried on the trait object. A
possession trait is the `possession_weight`-weighted mean over segments
(zero-weight segments contribute nothing), available when available weight
≥0.5. Empirical availability on the loaded panel is 99.98–99.99% per component.

Frozen interactions (one at a time; standardisation from the training fold
only):

- `spacing_vs_rim_protection`: `z(spacing_own) − z(rim_protection_opp)`
- `creation_x_usage_concentration`: `creation_mean_own × usage_hhi_own`
- `usage_x_pressure`: `usage_hhi_own × pressure_opp`

Additive reference (fixed, identical keys): raw control points ×100 modelled
by the #547 solver (`fit_effects`/`predict_effects`, ridges 4000/8000) on the
730-day window strictly before each eval season's first `known_day`. Traits
fit only on that window's regular-season additive residuals, ridge
λ=10,000, support gates (coverage ≥0.80, ≥1,000 available rows, non-degenerate
SD) forcing coefficient exactly 0 when unsupported. Corrections are clipped to
±2.0 pp100 (clip rates in Section 3). No form, constant, or threshold was
searched on evaluation data.

## 3. Results (MSE deltas vs additive; negative = trait better)

Factors are points-per-100-possession MSE on actual points. Primary intervals
are whole-game cluster bootstrap (10,000 draws, seed 535); week intervals are
sensitivity and agree throughout. Gold pooled = 2023-24 + 2024-25 (expanding;
previously inspected development folds). Silver 2025-26 is labelled exposed
descriptive and never decides. Unseen = dominant segment's offense lineup
never appears (positive weight) in that fold's training; repeat is its
complement (diagnostic only).

### Gold pooled (n=478,966 regular possessions)

| Trait | All ΔMSE [game CI95] | Unseen ΔMSE (n=415,420) [game CI95] | Repeat ΔMSE (n=63,546) | Level-free Δ (all) | Coef. pp100/SD |
| --- | --- | --- | --- | --- | --- |
| creation × usage conc. | −2.34 [−2.96, −1.71] | −2.49 [−3.15, −1.83] | −1.34 [−3.07, 0.42] | −2.05 | +0.89 / +1.02 |
| spacing vs rim protection | −0.48 [−0.79, −0.16] | −0.44 [−0.78, −0.09] | −0.74 [−1.67, 0.15] | −0.36 | +0.44 / +0.48 |
| usage × pressure | −1.06 [−1.50, −0.62] | −1.19 [−1.68, −0.70] | −0.22 [−1.39, 0.97] | −1.19 | −0.56 / −0.69 |

Additive reference MSE by fold: 14,063.0 (2023-24), 14,263.2 (2024-25),
14,168.9 (2025-26); mean errors −1.53, +0.14, −1.91 pp100. Trait–additive
correction clip rates (all eval rows): creation 2.7%/5.0% (Gold folds) and
4.2% in Silver 2025-26, spacing ~0% everywhere, usage×pressure 0.1%/2.9%
(Gold) and 3.1% in Silver. Mean-error deltas on Gold pooled
are small (+0.25, +0.09, −0.09 pp100) — gains are variance/shape, not level
shifts (see level-free column).

### Season stability (all-regular ΔMSE [game CI95]; unseen in evidence JSON)

| Fold | creation × usage | spacing vs protection | usage × pressure |
| --- | --- | --- | --- |
| 2023-24 Gold | −2.98 [−3.82, −2.15] | −0.66 [−1.09, −0.24] | −1.64 [−2.13, −1.18] |
| 2024-25 Gold | −1.69 [−2.64, −0.74] | −0.29 [−0.77, +0.18] | −0.48 [−1.23, +0.27] |
| 2025-26 Silver (exposed) | −1.57 [−2.52, −0.65] | −0.48 [−1.01, +0.07] | **+1.63 [+0.87, +2.39]** |

Creation×usage is negative with CI excluding zero in every fold including
Silver. Spacing is negative in point terms everywhere but its 2024-25 (and
Silver) interval crosses zero. Usage×pressure **reverses harmfully in Silver**
despite a supported Gold pooled result — a season-stability failure for that
term. Exact opposing-pair repeats are too rare for inference (per fold:
2023 unseen-pair Δ ≈ all-regular Δ for every trait; repeat-pair n=293/153/45).

**Silver usage×pressure harm mechanism (level shift).** The Silver reversal
(+1.63 ΔMSE) is a level effect, not a shape effect: its level-free ΔMSE is
still −0.225, while mean error shifts by −0.436 pp100 (candidate −2.349 vs
additive −1.913 pp100). The term is an uncentred raw product
(`raw_mean_train=0.2397` in the 2025 fold, coefficient −0.681), so a drift in
the Silver `HHI × pressure` distribution relative to training converts
directly into a correction level shift. This strengthens the motivation for
the centred-product follow-up in Section 6: component centring removes
exactly this drift-to-level channel.

## 4. Verdicts and falsification

Frozen verdict rule (Gold pooled decides; Silver descriptive only): supported
iff Gold ΔMSE <0 with game-CI upper <0, unseen-slice ΔMSE <0, and level-free
Δ <0. All three traits meet it — labelled `supported_descriptive_gold_only`
(retrospective development evidence on previously inspected folds, **not**
prospective support). Since the PR #601 repair each trait's evidence verdict
also carries machine-readable `season_stability_descriptive` (per-Gold-fold
CIs, `gold_folds_with_game_ci_crossing_zero`, Silver exposed block +
`silver_harmful_reversal_descriptive`), `form_and_strength_caveat`
(uncentred-product flag, corr-with-additive by fold,
`main_effect_strength_correlated`, pure-interaction attribution), and
`carry_forward_recommendation` — the frozen boolean/label above are unchanged
and Silver never decides them. Per-trait machine fields: creation —
`silver_harmful_reversal_descriptive=false`,
`main_effect_strength_correlated=true`, `carry_forward_recommendation=
descriptive_gold_support_retrospective_only`; spacing — false/false/same,
Gold folds crossing zero `[2024]`; usage×pressure — **true** (Silver ΔMSE
+1.632, game CI [+0.867, +2.388], unseen +1.535), strength-correlated false
on Gold folds, `carry_forward_recommendation=
do_not_carry_forward_without_new_frozen_test`. Per falsification axis:

| Axis | creation × usage | spacing vs protection | usage × pressure |
| --- | --- | --- | --- |
| Identity memorisation (unseen must gain) | Pass (unseen −2.49, CI<0) | Pass (−0.44, CI<0) on Gold pooled; fails to exclude 0 in 2024-25 alone | Pass on Gold (−1.19, CI<0); **fails in Silver** (+1.54 unseen) |
| Repeat-only gains | No (repeat −1.34, but CI crosses 0) | No (repeat −0.74, CI crosses 0) | No (repeat −0.22, CI crosses 0; 2024 repeat +1.65 point) |
| Strength/level-confounded | Level-free −2.05 passes, **but** correction correlates 0.35–0.38 with the additive prediction on Gold folds (Silver corr. 0.2611) and the raw product retains a creation main-effect component — pure-interaction attribution is not established (`main_effect_strength_correlated=true` in evidence) | Level-free −0.36 passes; corr. with additive only 0.08–0.12 across folds; centred difference is the cleanest form | Level-free −1.19 passes on Gold; corr. 0.02 (2023), 0.13 (2024), 0.19 (Silver); raw product likewise retains an HHI main component, and its Silver harm is the level-shift mechanism above |

Interpretation, stated plainly: the frozen rule supports all three corrections
as **descriptive Gold diagnostics**, but only creation×usage is season-stable
(including exposed Silver), and even it may partly re-express additive
strength (ridge-shrinkage recovery / creation main effect) rather than a pure
complementarity interaction. Spacing-vs-protection is the most interpretable
interaction form but is small and not significant in 2024-25 alone.
Usage×pressure should **not** be carried forward without a new frozen test:
its Silver reversal is significant harm. On-court results alone do not justify
any pregame use.

## 5. Downstream contract

`trait_correction(state, model)` (`TraitState` = offense/defense
`LineupTraits`; `ComplementarityModel` = fitted `TraitTerm`s) returns the
bounded correction in pp100: sum of per-term ridge coefficients × standardised
interactions, clipped to ±2.0. Absent traits, non-finite trait/coefficient/
standardisation inputs, a missing/empty model, or zero coefficients return
exactly 0.0 (non-finite values are skipped, never propagated); an invalid
`max_abs` (negative or non-finite) raises `ValueError`. Downstream consumers
can always fall back to the additive reference. Unsupported trait groups fit coefficient exactly 0.0
by construction (gates in Section 2; empirically coverage was ≥99.9%, so no
gate bound in this run).

## 6. Limitations and follow-ups

- **Raw products (b)/(c) are not component-centred**, so they retain
  main-effect components (e.g. `creation × HHI ≈ mean(HHI)·creation + …`).
  A centred-product variant would isolate interaction from main effects, but
  defining it now — after inspecting these folds — would be post-hoc form
  search; it needs its own frozen issue on uninspected folds.
- Trait coefficients are fit on **in-sample training residuals** of the ridge
  RAPM (the lead-frozen protocol). Ridge shrinkage systematically underfits
  strong players, so part of any trait gain can be shrinkage recovery; the
  level-free and correlation diagnostics above bound, but do not eliminate,
  this concern.
- `stl_per_36` uncertainty is held back in #546 (mean arm retained; SD
  uncertified). The pressure trait uses the mean rate only.
- HHI is computed over known players; its scale depends on the known count
  when <5 are known. Coverage is ~99.99%, so this is negligible here.
- Gold/Silver folds were previously inspected (#546/#547); all outputs remain
  `retrospective_proxy_development`. Playoffs are excluded from eval scoring
  (the additive training window includes them, as in #547; trait fits use
  regular-season training rows only). Skills are regular-season only.
- Follow-ups (not started): centred-product interactions under a fresh frozen
  protocol; a strength-orthogonalised trait test (residualising trait terms on
  the additive prediction within training folds); prospective-window scoring.

## Reproduction

```bash
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
python -m pytest tests/test_m12_complementarity.py -q
python -m bil.models.m12_complementarity --data-root "$ROOT/data" \
  --split-root "$ROOT/data/processed/stint-split-v1-reviewed" \
  --output /private/tmp/bil565/evidence-v2.json   # refuses to overwrite
python -m bil.models.m12_complementarity --data-root "$ROOT/data" \
  --split-root "$ROOT/data/processed/stint-split-v1-reviewed" \
  --output /private/tmp/bil565/audit-only.json --audit-only
```
