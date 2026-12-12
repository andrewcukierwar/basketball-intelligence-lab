# M12 locked M11 reference v1 (#536)

**Issue #536 · Parent #48 · Runner `bil.evaluation.m12_reference` · Contract [m12-contract.md](m12-contract.md) · Frozen study [m11-final-comparative-study.md](m11-final-comparative-study.md) (#349) · [Supplement v1](m11-final-supplement-v1.md) (#520/#522/#525)**

**Evidence class: Experimental development evidence.** Gold 2023–25 was previously inspected and Silver 2025–26 is development-exposed (ADR-0051). This note locks the historical comparison set for M12. It fits, refits and promotes nothing: the frozen pre-2023 weights, intercepts, heads, pace and scoring rules are applied unchanged, and the archived PULSE path is replayed under `pulse-freeze-v1` (#525), never rewritten under a live freeze.

## What is pinned

- **Ten input exports** in registered order (`epm_v2`, `ei_daily`, `darko_dpm`, `lebron`, `openrapm`, `pipm_classic`, `bpm_bpm2`, `xpm`, `current_pulse`, `arc`), each with config hash, artifact path and SHA-256 where the freeze provides one, OpenRAPM partition digests, the M11 rating-cache receipt, cold priors and game replacement values. Both EPM versions are present: `epm_v2` as the canonical #438 export and `ei_daily` (EPM v1 continuity) through the M9.6 rating cache. ARC is bound by its canonical export hash under `arc-loki-freeze-v2`.
- **Development weights** (possession and projected-game OLS for every registered set, including `all` and the two-model `base = darko_dpm + epm_v2`), **development intercepts** per arm, **game heads** (`projected`, `actual`, `actual_established`), the **shared context head** (level, eight gamma coefficients, fit through 2023-04-09 on 418,731 possessions), frozen **pace** 99.92825203252032 with the #39 team-rating configuration, and the **minutes rules**: projected minutes from earlier games only are the primary pregame view; actual minutes are an oracle diagnostic and are labelled as such in every fixture. `require_primary_view` refuses a diagnostic view as primary.
- **Game IDs** per cohort (order-independent SHA-256 pin in the fixture manifest) and the **scoring rules**: `context_matched` is the primary possession view, `context_calibrated` adds the frozen per-arm intercept, and `var_mse = MSE − mean_error²` is the level-free view. Playoffs are kept in separate cohorts with ratings held at the last regular-season checkpoint. Possession and game tables keep their own registered counts (possession-game counts 2423/165/1221/84 are not the game counts 2455/166/1225/85).

## Reproduction against the frozen records

The replay binds the published report by its pinned digest, requires the private `benchmark.json` to match the report's output digest, requires `analysis.json` to match the published development/cohorts records, and requires `m11_final.record(data, historical=True)` to equal the committed #349 freeze manifest. It then recomputes possession signals and game projections and compares every score with the frozen record.

| Check | Result |
| --- | --- |
| Frozen-record cross-checks (counts, per-arm MSE/RMSE/log loss in all views and slots, intercepts, heads, weights; incl. `team_daily`) | 452 checks, max gap 0.0 |
| Recomputed-vs-frozen scores (matched/calibrated possession MSE, ensemble possession MSE/`var_mse`, projected and actual game RMSE, ensemble margin MSE, common-panel correlations) | 276 checks, max gap 3.6e-12 |
| Fixture rescore on read-back (incl. actual-view RMSEs) | 216 checks, max gap 3.6e-12 |

Registered regular-season counts and full-ensemble (`all`) projected-minute margin MSEs match the frozen analysis:

| Cohort | Games | Possessions | `all` margin MSE | `base` margin MSE |
| --- | ---: | ---: | ---: | ---: |
| Gold 2023–25 regular | 2,455 | 418,479 | 194.1689624726805 | 196.51628232240037 |
| Silver 2025–26 regular | 1,225 | 210,318 | 207.76355697521564 | 214.9583352040296 |
| Gold playoffs | 166 | 26,725 | 266.49243386450297 | 266.8793491039867 |
| Silver playoffs | 85 | 13,678 | 279.67054106877805 | 285.45765924982726 |

The first two `all` values are the acceptance constants of #536 (194.16896247 and 207.76355698) at full precision; all comparisons use a 1e-6 tolerance and fail closed beyond it. Playoff game ensembles are the supplement-v1 values (fixed pre-2023 weights, regular-season heads). Common player panels (players rated by all ten arms at both endpoints) are 507 players for 2023→2024 and 517 for 2024→2025, with per-arm correlations reproduced from the supplement.

## Fixture export

`bil.evaluation.m12_reference` writes, to a caller-chosen output directory outside the data tree:

- `possessions.npz` / `possessions.parquet` — keyed by (`game_id`, `possession_seq`): season, day, outcome `y`, playoff flag, cohort code, per-arm matched and calibrated predictions for all twelve names (ten arms plus `team_daily` and `hca`), and the `ensemble_all` / `ensemble_base` possession predictions.
- `games.npz` / `games.parquet` — keyed by `game_id`: season, day, final margin, playoff flag, per-arm projected predictions and home-win probabilities, per-arm actual-minutes predictions (diagnostic), and `ensemble_all_projected` / `ensemble_base_projected`.
- `reference.json` — the full pin set above: export pins with digests, development weights and members, intercepts, heads, context head, pace, team configuration, minutes-view labels, scoring-rule labels, per-cohort counts with game-ID digests, frozen score tables, common-panel player IDs and correlations, and input-file hashes.

The output leaf must not already exist: `write_fixture` and the replay refuse to overwrite (checked before any replay computation), so a frozen fixture cannot be clobbered. The manifest binds the NPZ file digests, a digest per column (matched, calibrated, projected, actual and ensemble arrays included), per-cohort possession/game key digests, the canonical manifest digest, the ensemble-weights digest, and the pace/context clock pins. Reading a fixture re-verifies all of these plus manifest counts, key uniqueness and finiteness, and rescoring it must reproduce the pinned per-arm (projected and actual) and ensemble scores within 1e-6. Missing or mutated keys, duplicate keys, missing/malformed columns, weight or clock-pin drift, count drift and score drift all raise rather than pass silently (covered by `tests/test_m12_reference.py`, including key-mutation, manifest-tamper, weight-drift, clock-drift and no-overwrite cases).

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.evaluation.m12_reference \
  --data "$ROOT/data" \
  --benchmark "$ROOT/data/processed/m11/issue-349-m11-final/m11" \
  --analysis "$ROOT/data/processed/m11/issue-349-m11-final/analysis.json" \
  --output /tmp/m12-reference-v1
```

Writes stay in the chosen output directory; the private data tree and every family freeze/validation directory are read only.

## Limitations

- Development evidence only: no untouched cohort is admitted, and playoff ensembles remain inconclusive (supplement §3). A shortened or reconstructed reference cannot stand in for this full ensemble under the M12 contract.
- `actual_established` game scores are pinned and cross-checked against the frozen record but are not exported as fixture columns; the exported diagnostic is the full actual-minutes view.
- The fixture is a scoring reference, not a deployable forecast: calibrated and level-free views are post-hoc decompositions of the matched view, and actual-minutes predictions use oracle lineups.

### Independent fixture pin

The trusted reader and scorer require `REFERENCE_CONTENT_SHA256` in the
module. Two independent local replays yielded the same logical digest.
It binds the exact column contents, keys, cohorts, model heads, weights,
intercepts and scores, including the diagnostic views. Rewriting the files
and generating a new receipt cannot change this anchor. Packaging details
(NPZ compression bytes, optional Parquet export and outer manifest seal)
are excluded. Use the verified NPZ reader for scoring. Parquet is a
convenience export. A platform-dependent numerical change to a column
requires investigation even if its aggregate score stays within tolerance.
