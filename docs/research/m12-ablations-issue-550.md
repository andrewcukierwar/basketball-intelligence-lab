# Matched mechanism ablations on the #548 rating (#550)

**December 12, 2026 · Original design · retrospective development replay · no prospective claim**

Module: `src/bil/models/m12_ablations.py` (`bil.models.m12_ablations`, version
`m12-ablations-issue-550-v1`). Tests: `tests/test_m12_ablations.py` (14 synthetic
tests). Frozen modules are imported and wrapped, never edited
(`m12_impact.py`, `m12_luck.py`, `m12_skills.py`, `openrapm/reallocation.py`,
`pulse/kalman.py`). Evidence JSON (outside the repo):
`/tmp/bil550-evidence/evidence.json`, SHA-256
`aaad6b48c024c69892da152c073df35d03dfd6b2734c8ca363f7a9afcf2eadee`; recorded
module SHA-256 `52379bb6…c18cd`, runtime 202.4 s, peak RSS 3.55 GiB (2 threads;
runtime/memory are non-byte-reproducible telemetry).

This resolves the remaining #349 mechanism questions (see
`m11-final-supplement-v1.md` §4: ARC EBV verdict `test_in_m12` on the v2
evidence) as three separate matched comparisons against the #548 combined
rating. One change per arm; priors, clocks, contexts, solver and scoring are
otherwise fixed. No combined arm was run or selected, and no arm was chosen
from evaluation slices.

## STEP 0 — mechanism isolation map (exact reusable code paths)

| Arm | Upstream mechanism (exact path) | Reused how | #548 application point |
| --- | --- | --- | --- |
| A `credit_redistribution` | `bil.models.openrapm.reallocation.hold_team_totals(line, anchor, exposure)`; call sites `openrapm/reference.py:345-353` (`adjusted`) and `openrapm/held_back.py:318` (`_project_same_donor`) | **Imported unchanged** (pure NumPy kernel) | Prior-training targets only |
| B `action_value` | `bil.models.arc_loki.action_ev.estimate_action_pricing` / `score_possessions` (EBV leaves); `bil.models.arc_loki.arc.compute_decayed_ebv_leaves` (decay `h_box`, pseudocount `k_ebv`, leaf centering); frozen `(s_O, s_D)` in `docs/research/arc-loki-freeze-v2.json` | Scoring reproduced on a synthetic fixture in tests; decayed aggregation formula replicated on loaded rows (the upstream loader pulls the parquet/duckdb stack, so it is loaded lazily only on the real-data path); published frozen scales used, not refit | Prior-training targets only |
| C `stint_updating` | `bil.models.pulse.kalman.diag_filter` (diagonal-covariance stint Kalman); stint definition `bil.models.pulse.current.directed_stints`; published primary theta in `data/processed/pulse-current-v1-fit/theta-fit.json` | **Filter imported unchanged**; published theta constants inlined with source | Residual updating cadence only (weekly refits → stint updates) |

### Arm definitions and divergences (nothing silently approximated)

**Baseline (`base`).** The #548 construction exactly: daily #546 skill-prior
offset, weekly expanding ridge residual via `m12_luck.fit_effects`
(4000/8000), same primary folds (Gold 2023–24, Gold 2024–25, Silver 2025–26),
same scoring on identical regular-season possessions. Validation: the
baseline MSEs reproduce #548's published combined MSEs to within 0.005 in
every fold (below), and a synthetic test asserts prediction-level equality
with `m12_impact.evaluate_fold` on a fixture panel.

**A — credit redistribution.** Per prior-fit season and side: `line` = the
baseline #548 prior prediction at the season-start skill snapshot,
`anchor` = the zero-prior RAPM target, `exposure` = team-by-player fractional
possessions from the #548 split-ledger panel. New target =
`(1-w)·anchor + w·hold_team_totals(line, anchor, exposure)`, `w = 1.0` by
default; the #548 prior is then refit on the transformed targets.
`w = 0` returns the baseline targets exactly (tested).
Divergences: upstream anchors on the scaled box-only component of a
context-model line and redistributes the context delta; #548 has no such
context split, so the anchor role here is the RAPM target total and the line
is the full #548 prior prediction (kernel exact, roles swapped and stated).
Exposure is season-level in the prior-fit season (upstream uses fit-design
team possessions at the rating origin). No upstream context models, hustle
overlay or spread cap are imported.

**B — action value.** Upstream as-of EBV player-game tables (pricing season
strictly before each season; absent upstream tables such as 2011/2013/2017
contribute no rows, as upstream) are decayed at each prior-fit season start
with the frozen `h_box = 1.5` seasons, `k_ebv = 4000` pseudocount and
leaf-centering, then `target_side += w · s_side · ebv_side` with the frozen
`s_O = 1.4627`, `s_D = 2.3294`; `w = 1.0` by default, `w = 0` exact identity
(tested). Divergences: EBV enters prior-training targets here; upstream ARC
centers the RAPM Gram solve on scaled EBV with jointly fitted scales/lambdas
and a lineup half-life — none of that is refit or imported (the Gram solver
would replace the #548 solver and break the one-change rule). The decay
aggregation is replicated on loaded rows rather than imported, because the
upstream module pulls the parquet stack at import time; the tables
themselves are the upstream artifacts. No lineup decay is applied
(targets are player-season level, matching #548 prior examples).

**C — stint updating.** Split-ledger segments are grouped by (date, directed
offense five, defense five) into directed stint observations with
`n` = summed shares and `z` the share-weighted residual (`y − prior_offset`)
centered by the strictly-earlier expanding residual level of that date.
The diagonal Kalman filter (published primary theta) updates sequentially in
daily batches; a date's possessions are scored from the snapshot taken
*before* that date's updates plus that date's strictly-earlier level.
`stint_enabled=False` delegates to the weekly baseline and reproduces it
exactly (tested). Divergences: fractional split segments replace PULSE's
one-lineup-per-possession rows (grouping keys on directed lineups; the
directed observations supplied to the filter carry the same information);
the level is the expanding strictly-earlier mean (PULSE uses a 30-day
level and a home coefficient; #548 has no home term — its intercept role is
the expanding level); theta is the published MLE constants, not refit.
The full-covariance cohort filter is excluded by this issue and is never
imported (a test asserts its absence from the module source).

Exclusions honoured: no full block covariance and no four-model boosted
prior stack anywhere (grep-able absence asserted in tests for the filter and
solver entry points).

## Predeclared analysis

- **Primary family (3 tests):** `credit_redistribution_vs_base`,
  `action_value_vs_base`, `stint_updating_vs_base` on pooled possession MSE
  (actual points, identical possessions), week-cluster paired intervals,
  10,000 draws, seed 535. Holm correction at α = 0.05 across the three
  (constants in code before the evidence run).
- **Secondary:** projected margin MSE — possession predictions (points per
  100) summed per team per game and divided by 100, margin =
  smaller-team-id reference minus other team (orientation flips both actual
  and predicted, leaving squared error unchanged), identical aggregation
  for every arm. Predictions already carry the #548 checkpoint intercept
  and centered effects (recentering preserves every possession prediction),
  so no further adjustment is applied. Margin contrasts are outside the
  primary family.
- **Stability:** sign of the per-season ΔMSE in each primary fold.
- **Latency/budget:** per-arm seconds = prior-offset computation plus
  residual scoring (shared prep and the shared per-fold feature cache are
  excluded and recorded separately). For arms A/B this covers only that
  equal-cost path: the arm transform (A team-exposure projection, B EBV
  lookup/scaling) and the prior refit are **not** timed in the evidence
  fields (see the latency caveat below; no shipped number changes). Single
  fold timings are noisy at roughly ±25%. Predeclared budget: an arm must
  run within **3.0×** the baseline fold latency (pooled multiplier recorded).
- **Verdicts (falsification):** retain a candidate only if the pooled ΔMSE
  is negative, Holm-significant, negative in every primary season, and
  within budget; otherwise drop with the reason recorded. Current runtime
  budget, signs and Holm results are in the evidence JSON `verdicts`.

## Results (identical later possessions, actual points)

Δ is arm − base in points²/100² (negative favours the arm); 95% intervals
are Monday–Sunday Eastern-week clusters, 10,000 draws, seed 535.

| Fold (n) | base MSE | A credit Δ [95%] | B action Δ [95%] | C stint Δ [95%] |
| --- | --- | --- | --- | --- |
| Gold 2023–24 (240,310) | 14053.51 | −0.13 [−0.31, +0.06] | −1.10 [−3.32, +1.03] | +0.96 [−1.74, +3.87] |
| Gold 2024–25 (238,656) | 14252.22 | −0.13 [−0.23, −0.03] | −1.48 [−3.27, +0.36] | +0.85 [−0.45, +2.12] |
| Silver 2025–26 (243,414) | 14154.97 | −0.01 [−0.10, +0.08] | −2.76 [−4.89, −0.70] | −0.53 [−2.21, +1.24] |
| **Pooled primary** | **14153.35** | **−0.09 [−0.16, −0.01]** | **−1.79 [−2.97, −0.61]** | **+0.42 [−0.75, +1.66]** |

Pooled raw p: A 0.0268, B 0.0038, C 0.4920. **Holm-adjusted:** A 0.0536
(not rejected), B 0.0114 (rejected at α = 0.05), C 0.4920 (not rejected).

### Projected margin (secondary, outside the primary family)

| Fold (games) | base margin MSE | A Δ | B Δ | C Δ |
| --- | --- | --- | --- | --- |
| Gold 2023–24 (1,218) | 201.66 | −0.13 [−0.34, +0.07] | −0.28 [−3.14, +2.70] | +0.95 [−1.00, +2.91] |
| Gold 2024–25 (1,205) | 199.76 | −0.14 [−0.31, +0.04] | −1.01 [−3.93, +2.03] | −0.39 [−2.49, +1.68] |
| Silver 2025–26 (1,221) | 209.27 | −0.03 [−0.15, +0.09] | −4.79 [−7.94, −1.66] | −0.31 [−2.35, +1.73] |
| Pooled (3,644) | 203.58 | −0.10 [−0.20, −0.00] | −2.03 [−3.81, −0.28] | +0.09 [−1.05, +1.25] |

### Latency (per-arm seconds, excl. shared prep/cache; pooled multiplier)

| Arm | Gold 23–24 | Gold 24–25 | Silver 25–26 | Pooled mult. vs base |
| --- | --- | --- | --- | --- |
| base | 8.15 | 7.87 | 8.24 | 1.00 |
| A credit | 8.12 | 7.86 | 8.29 | 1.00 |
| B action | 7.82 | 7.82 | 10.33 | 1.07 |
| C stint | 1.10 | 1.09 | 1.41 | 0.15 |

Stint arm processes 188,874 / 188,875 / 195,287 directed observations per
fold. Shared prep (skills fit/selection, panel, prior targets/examples) took
63.3 s once; EBV loading 0.5 s; feature caches are built once per fold and
excluded from arm latency (recorded per fold in the JSON).

**Latency caveat (PR #606 NB2, doc-only; evidence numbers unchanged).**
The A/B seconds above time only prior-offset computation plus weekly
residual scoring — the path identical in cost to base. The A transform
(per-season team-exposure bincounts + projection), the B transform (EBV
lookup/scaling), and the arm prior refits are not included in those fields.
Budget reasoning for the exclusion: each refit is one SPM linear-prior fit
per side on the order of 10³ player-season rows, versus 25 weekly RAPM fits
on ~10⁵–10⁶ possessions for the timed path, and the transforms are
bincount/lookup operations over prior-fit seasons; adding them cannot
plausibly move the pooled multipliers (A 1.00×, B 1.07×) anywhere near the
predeclared 3.0× budget, so no verdict changes. Single-fold multipliers are
additionally noisy at roughly ±25% (e.g. B Silver 1.25× against 0.96×/0.99×
in the Gold folds, pooled 1.07×); the pooled multiplier is the budget
metric, not any single fold.

## Verdicts per falsification rule

- **A `credit_redistribution` — drop (`drop_not_significant_after_holm`).**
  Pooled Δ −0.09 [−0.16, −0.01], negative in all three seasons, but the
  Holm-adjusted p = 0.0536 just misses α = 0.05 and the effect is tiny
  (≈0.0006% of base MSE). Within budget (1.00×). Neutral-to-negligible:
  do not adopt on this evidence.
- **B `action_value` — retain candidate (`retain_candidate`).** Pooled
  Δ −1.79 [−2.97, −0.61], Holm-adjusted p = 0.0114, negative in every
  season (−1.10, −1.48, −2.76), margin secondary agrees (−2.03
  [−3.81, −0.28]), within budget (1.07×). The effect is small (≈0.013% of
  base MSE) and this is development evidence on inspected folds: retain as
  a candidate for the next model iteration, with no prospective claim.
- **C `stint_updating` — drop (`drop_no_repeatable_incremental_value`).**
  Pooled Δ +0.42 [−0.75, +1.66] with mixed season signs (+0.96, +0.85,
  −0.53). It is the fastest arm (0.15×) but speed without repeatable gain
  does not meet the rule. Neutral-to-negative: do not adopt the diagonal
  stint cadence as implemented here.

No combined arm was run; combining the retentions cannot be inferred from
these single-change slices.

## Limitations

- Gold was previously inspected and Silver is development-exposed; nothing
  here is prospective evidence. The B retention is a development candidate,
  not an adoption claim.
- Arm A swaps the upstream anchor/line roles (documented above); a faithful
  upstream test would need the upstream context line, which #548 does not
  have. Its near-zero effect bounds this variant, not every conceivable
  credit redistribution.
- Arm B uses published frozen scales/decay and upstream as-of tables as
  artifacts; it does not refit pricing or scales inside #548, and EBV
  enters targets rather than the RAPM center.
- Arm C uses the diagonal filter with published theta and an expanding
  level (not PULSE's 30-day level/home term); the excluded
  full-covariance cohort filter was not tested.
- Margin aggregation uses the smaller-team-id orientation (squared-error
  invariant) and sums possession predictions only; it is not a minutes or
  rotation projection.

## Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
"$ROOT/.venv/bin/python" -m pytest tests/test_m12_ablations.py -q
EV=$(mktemp -d /private/tmp/bil550.XXXXXX)
"$ROOT/.venv/bin/python" -m bil.models.m12_ablations \
  --data-root "$ROOT/data" \
  --split-root "$ROOT/data/processed/stint-split-v1-reviewed" \
  --action-ev-dir "$ROOT/data/processed/arc_loki/action_ev/player_game_ebv_asof" \
  --output "$EV/evidence.json"   # must not exist; outside the repo
```

Reference run (this note): evidence JSON SHA-256
`aaad6b48…adee` (recorded module SHA-256 `52379bb6…c18cd`), 202.4 s total,
3.55 GiB peak RSS at 2 threads. `--folds` accepts a comma-separated subset
of the primary labels for labelled subsample runs; `--bootstrap-draws`
controls both the #546 selection recomputation and the paired intervals
(the reference run uses the 10,000-draw default).
