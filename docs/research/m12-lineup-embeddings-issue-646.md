# Player embeddings, Deep Sets and multi-task lineup residuals (#646)

**December 14, 2026 · Original design · retrospective development replay on pinned historical artifacts · no prospective claim**

Module: `src/bil/models/m12_lineup_embeddings.py`
(`bil.models.m12_lineup_embeddings`, version `m12-lineup-embeddings-issue-646-v1`).
Tests: `tests/test_m12_lineup_embeddings.py` (28 synthetic tests).
Sealed evidence (repair rerun, PR #660): SHA-256
`ba95b466d0dbabf0b609d048d0b83a8d9f4b5b07ab2ca4668f6a6ccd7f7bc191`;
module SHA-256 `3028295a3395743a4f980bb1a3f3107a5684ab5802de4ec0d2447354dd8ac683`.
Runtime 997.1 s (≈2.5× the original 404.4 s — the 3-seed protocol was
retained per review instruction and the cost is reported honestly),
peak RSS 4.45 GB (2 threads).

**Verdict (unchanged, now decisive): no supported interaction; retain the
additive and shrunk-linear controls.** The repair decomposition shows the
entire fresh-lineup gain of the trait families is linear main effects:
`trait_linear_main` ΔMSE −4.93 pooled while the pure with/against cross
term (`trait_pure_bilinear`, no linear terms) is +0.04 [−0.18, +0.28] —
zero. Deep Sets gains likewise survive defense-edge destruction and do
not beat the informed #641-export additive. Set Transformer remains
ineligible (no gate-supported candidate); GNN remains skipped (no dated
informative edges). Interaction credit stays outside individual ratings.

## Repair record (PR #660, e843b25 → repair rerun)

Blockers B1–B3 and non-blocking NB1–NB6 from the adversarial review were
addressed in code, then the sealed run was repeated to a new output path
(`ba95b466…`). Exact movements are itemized below; the negative verdict
stands and strengthens (pure-bilinear Δ ≈ 0).

- **B1 (temporal leakage, fixed).** Skills now come from the #636
  `PastOnlySkillProvider` exactly as #641 (season-opening-July-1 cadence:
  2019 fixed-init, 2020 2019-only fit with last target 2020-03-11,
  2021/2022 2019+2020 fit with last target 2021-05-16).
  `validate_fold_clocks` enforces the skill-fit last-target date strictly
  before BOTH the inner cutoff (new) and the outer cutoff, with fail-closed
  unit tests. Additive and informed-export MSEs are bit-identical to the
  original run (eval-season snapshots unchanged, as predicted); training
  snapshots for 2019/2020 changed, moving fixed_traits −1.88→−1.77 and
  lowrank_trait −4.53→−4.78 (with B2/B3 changes combined below). Export
  reconstruction still passes at ≤3e-4 (0.000296 / 0.000104 vs tolerance 0.25).
- **B2 (undisclosed main effects, fixed).** `lowrank_trait` is now
  explicitly the combined arm (rank-3 cross + 20 linear main effects).
  New arms: `trait_linear_main` (20 main coefficients only) and
  `trait_pure_bilinear` (rank-3 cross only). Decomposition puts linear
  main effects in `trait_main_effects`, never inside `interaction`
  (clip-scaled so fields sum exactly; max err ~1e-14). Verdict logic
  (`compute_verdict`): an interaction claim requires the pure bilinear
  arm to pass the gate and beat fixed_traits per-season; the combined
  arm alone cannot claim. Result: linear-main −4.93 pooled fresh
  (−3.04/−6.89 by fold; edge-shuffled −3.89 — offense mains survive),
  pure bilinear +0.04 (+0.07/+0.01; edge-shuffled +0.15) — the combined
  arm's −2.65 vs fixed_traits in the original run was main effects.
- **B3 (seeds/collapse/criterion/audit, fixed).** All stochastic arms are
  3-seed averaged ({535,536,537} + deterministic offsets; per-seed
  predictions averaged). Per-seed train loss/grad-norm/correction-SD are
  in `folds[].seed_diagnostics`. **Dead-ReLU collapse disclosed:** in
  2021 all three scoreless-multitask seeds collapse (correction SD
  0.000/0.053/0.122, loss 1.6931 ≈ MSE 1 + BCE ln2, grad-norm 0.000;
  Brier 0.250001, logloss 0.693149 ≈ ln2); in 2022 one of three seeds is
  dead (SD 0.000) and one is live (1.178). DeepSets per-seed SDs vary
  widely (2022: 0.207/1.199/0.228). The original handoff inequality was
  wrong as stated; corrected truth (repair run): multitask is **worse**
  than event-only on all four event/fold combinations (fg3 Brier
  0.2178/0.2141 vs 0.2172/0.2135; scoreless 0.25000/0.24985 vs
  0.24953/0.24975). Shuffle-collapse criterion is now the named,
  post-repair declaration in code (`shuffle_collapsed`): pooled fresh
  week CI includes 0 AND point Δ ≥ (1−0.5)·true Δ; label-shuffle
  residuals are de-meaned before retraining. Under this rule the
  DeepSets actor (Δ −0.24) and label-shuffle (Δ −0.17) diagnostics
  collapse, edge (−1.89) does not — overall not collapsed. Order audit
  is fail-closed (`require_exact_order_invariance` raises on any nonzero
  diff), includes multitask/trait arms (all exactly 0.0), and excludes
  fixed_traits with a stated reason (its aggregates are symmetric and
  unit-tested at the source; a stage-level audit would be vacuous).
- **NB1.** lowrank_id: free alpha removed (fixed 1.0), in-loss tanh bound
  replaces train-unclipped/clip-at-inference mismatch. Harm shrinks
  +4.04→+1.36 pooled (+1.40/+1.33) but remains harmful both folds;
  embeddings still saturate the bound (correction SD ≈1.9, grad-norm
  ≈0) — disclosed, cleaner negative.
- **NB2.** Parameter counts in evidence `param_counts`: fixed_traits 3,
  trait_linear_main 20, trait_pure_bilinear 100 fitted / 51 effective
  (rank-3), lowrank_trait 120 / 71 effective, lowrank_id 6904
  (863 players × 8), deepsets 889, multitask/event-only 898
  (`deepsets_param_count` now used). Grid-edge selections flagged in
  `grid_edge_caveats` (lowrank_trait λ=10000 lower edge both folds;
  deepsets wd=1.0 upper edge originally, wd=0.01 lower edge in 2022
  repair run; pure bilinear λ=1e6 upper edge in 2022).
- **NB3.** fixed_traits actor-shuffle n/a reason now stated in the module
  docstring and evidence placebo fields.
- **NB4.** Docstring corrected precisely: import performs no filesystem
  access, but transitive imports may load duckdb into `sys.modules`.
- **NB5.** `traded` slice relabelled `debut_day_team_change` (last-team
  memory updates end-of-day ⇒ post-trade stints after debut day are not
  flagged), in code, evidence and this doc.
- **NB6.** coverage_paired is computed from finite prediction masks
  (1.0 realized, not hardcoded); repeat_offense and fresh_pair slices are
  scored with contrasts (below, diagnostic-labelled); `load_export`
  asserts `residual_fit_through < origin_date` per row (0 violations in
  the pinned export) with a synthetic-row test; Holm gate aligned to
  `<= 0.05`; direct-vs-fixed is per-season (both folds) plus pooled;
  `dominant == -1` never counts fresh; dead `_cat` branch removed; new
  tests for export_predict, fit_team_only, low-rank-ID finite
  differences, DeepSets bias gradients, and main() overwrite refusal.
- **Additional bug found by the new team test:** `_team_design` paired
  rows with `np.repeat` while columns were block-concatenated, scrambling
  team effects in the original team_only baseline. Fixed to
  `np.concatenate([local, local])`. Impact is confined to team_only
  (2021 MSE 14034.95→14035.05; 2022 13972.50→13971.19) — it was never a
  correction base, so no candidate number or verdict movement beyond
  ±0.1–1.3 MSE on that baseline row.

## Question

Can role-conditioned interactions predict future points on NEW lineups
beyond an additive player rating and a shrunk linear interaction? With
~98% of opposing lineup pairs seen in one game (#565), exact-combination
memorization is a weak bet, so the primary slice is **fresh offense
lineups**: the dominant-segment offense five never appears with positive
weight in the training window.

## STEP 0 — designated baselines reproduced before building (unchanged)

| Baseline | Published | Reproduced | Tolerance / diff |
| --- | --- | --- | --- |
| #565 additive MSE 2023-24 / 2024-25 / 2025-26 | 14063.0 / 14263.2 / 14168.9 (doc rounded) | 14062.980 / 14263.201 / 14168.917 | ≤0.02 (rounding) |
| #565 Gold-pooled trait ΔMSE | −2.34 / −0.48 / −1.06 | −2.337 / −0.478 / −1.063 | ≤0.005 |
| #566 Gold-pooled Δ log-loss rim / TOV / OREB | −9.0e-6 / +3.7e-6 / −1.04e-4 | −8.98e-6 / +3.74e-6 / −9.53e-5 | rim/TOV at rounding; OREB within 1e-5 |
| #641 FT-aware dev MSE (export reconstruction, in-run both runs) | 14012.584 / 13942.868 | 14012.584296 / 13942.868104 | ≤3e-4 (gate 0.25) |

#640 context consumed as recorded: winner `logistic_roles`, downstream
bound RMS 1.660. Roadmap decision rules (`post-m12-roadmap.md`) are
implemented as `interaction_gate` + `compute_verdict` in code.

## Library availability (checked, nothing installed)

numpy/scipy/sklearn/duckdb available; **torch missing** → numpy Deep
Sets at fixed capacity; TabPFN **skipped with reason** (not importable,
no download). LightGBM/XGB/CatBoost available but unused.

## Protocol (frozen in the module docstring)

Dev folds 2021-22/2022-23 earlier-only; #547 additive (4000/8000, 730d
window) as correction base; team-only and informed #641-export baselines
on identical keys; corrections bounded ±2.0 pp100 trained on the same
regular-season training residuals; matched 3-point inner-season grids
(pure/linear/combined trait arms share the lowrank_trait grid);
3-seed averaging for stochastic arms; primary fresh-slice possession
MSE; 10,000 Mon–Sun ET week resamples (seed 535) + game sensitivity;
Holm per scope over eight candidates (two-sided, reject ≤0.05);
placebos edge/actor/label-shuffle (label residuals de-meaned); collapse
criterion as declared above (post-repair). Gold/Silver not scored.

## Results (repair run)

Panel regular possessions: 2019-20 209,182; 2020-21 212,852; 2021-22
239,501 (fresh 215,495); 2022-23 240,280 (fresh 208,474).

### Baselines (all / fresh MSE)

| Fold | additive | team_only | informed_export |
| --- | ---: | ---: | ---: |
| 2021-22 | 14022.53 (14025.12) | 14035.05 (14037.66) | **14012.58 (14015.39)** |
| 2022-23 | 13957.72 (13946.52) | 13971.19 (13959.65) | **13942.87 (13930.89)** |

Additive/informed MSEs are bit-identical to the original run (B1 affects
only pre-2021 training snapshots).

### Candidates vs additive (fresh slice)

| Candidate | 2021 Δ | 2022 Δ | pooled Δ [week 95%] | vs fixed | vs informed |
| --- | ---: | ---: | ---:|---:|---:|
| fixed_traits | −1.01 | −2.56 | −1.77 [−2.64,−0.91] | — | +10.86 |
| **trait_pure_bilinear** | +0.07 | +0.01 | **+0.04 [−0.18,+0.28]** | +1.81 | +12.67 |
| trait_linear_main | −3.04 | −6.89 | −4.93 [−6.28,−3.56] | −3.16 | +7.70 |
| lowrank_trait (combined) | −3.37 | −6.24 | −4.78 [−6.08,−3.45] | −3.01 | +7.85 |
| lowrank_id | +1.40 | +1.33 | +1.36 | +3.14 | +13.99 |
| deepsets_idfree (3-seed) | −1.42 | −2.69 | −2.05 [−2.67,−1.42] | −0.27 | +10.58 |
| multitask fg3 (3-seed) | −1.50 | −1.06 | −1.28 | +0.49 | +11.35 |
| multitask scoreless (3-seed) | −0.04 | −1.37 | −0.69 | +1.08 | +11.93 |

Movements vs e843b25 evidence: deepsets −3.18→−2.05, multitask-fg3
−0.29→−1.28, multitask-scoreless −4.03→−0.69 (2021 collapse now visible
per-seed), lowrank_id +4.04→+1.36 (NB1), fixed −1.88→−1.77,
lowrank_trait −4.53→−4.78. Repeat-slice pooled Δ (diagnostic): pure
−0.25, linear-main −3.27, combined −4.36; fresh-pair Δ: pure +0.00,
linear-main −4.76. Component SDs (2021/2022): combined main 1.32/1.28,
cross 0.82/0.88; pure cross 0.37/0.03 (2022 λ=1e6 shrinks it to ~0).

### Shuffles (pooled fresh Δ vs additive; collapsed per declared rule)

DeepSets: edge −1.89 (not collapsed), actor −0.24 (collapsed), label
−0.17 (collapsed, de-meaned). Combined trait: edge −3.56 (no), actor
+0.85 (yes). Linear-main: edge −3.89 (no — offense mains intact by
construction), actor +0.59 (yes). Pure bilinear: edge +0.15, actor
+0.31 (both not "collapsed" under the rule because there is no gain to
collapse — its Δs are ≈0 before shuffling). Fixed traits: edge −0.66
(no). Every candidate fails the gate; pure bilinear additionally fails
sign/CI/Holm. Set Transformer: not eligible. GNN: skipped (no dated
edges; no spatial claim).

### Event heads (Brier; multitask vs event-only, both 3-seed)

fg3: 2021 0.2178 vs 0.2172; 2022 0.2141 vs 0.2135. Scoreless: 2021
0.25000 vs 0.24953; 2022 0.24985 vs 0.24975. Multitask never beats its
capacity-matched single-task counterpart. Scoreless event-only losses
are ≈ln2 in all seeds (no signal); fg3 losses ≈0.62 (some signal).

## Limitations

- In-sample training residuals for corrections (#565 protocol); trait
  main-effect gains are shrinkage-recovery-shaped (linear-main arm).
- Numpy Deep Sets at fixed capacity; large per-seed variance and
  dead-seed collapses disclosed in `seed_diagnostics`.
- Export consumed is the FT-aware arm (nil delta vs retained v1 in #641).
- No context head at dev origins; #223 not built (never fabricated).
- #640 turnover winner cited only (different estimand); possession
  events are fg3-presence/scoreless, not turnovers.
- Collapse criterion is a post-repair declaration (labelled as such);
  it does not change the verdict under either the original point rule
  (edge shuffles retain gains in both) or the declared CI rule.
- Runtime 997 s is ~2.5× the original run (3-seed protocol retained per
  review instruction; cost reported, not trimmed).

## Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_lineup_embeddings.py -q
PYTHONPATH=src OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 \
"$ROOT/.venv/bin/python" -m bil.models.m12_lineup_embeddings \
  --data-root "$ROOT/data" \
  --split-root "$ROOT/data/processed/stint-split-v1-reviewed" \
  --export /private/tmp/bil641/run3/impact-ftaware-export-2026-12-13.csv \
  --output /private/tmp/bil646/repair-final/evidence.json   # refuses overwrite; outside repo
"$ROOT/.venv/bin/ruff" check src/bil/models/m12_lineup_embeddings.py tests/test_m12_lineup_embeddings.py
"$ROOT/.venv/bin/ruff" format --check src/bil/models/m12_lineup_embeddings.py tests/test_m12_lineup_embeddings.py
PYTHONPATH=src "$ROOT/.venv/bin/mypy" src/bil/models/m12_lineup_embeddings.py
```

Original (superseded) evidence: `/private/tmp/bil646/final/evidence.json`
SHA `ec4589e0…90b11` (module `1e663635…`); STEP-0 reruns in
`/private/tmp/bil646/step0/` (unchanged by the repair).
