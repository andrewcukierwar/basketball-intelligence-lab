# M12 v2 grading (#685): #607 fork for any pinned ratings CSV, next-season RAPM correlation, K0

**Status:** implemented and run retrospectively. Gold 2023–25 folds are
previously inspected and Silver 2025–26 is development-exposed; every number
below is a descriptive retrospective replay, not prospective evidence and not
an adoption claim. Labels: **Documented** = source/study citation,
**Experimental** = produced by the runs recorded here, **Inferred** =
cross-check reasoning, **Original** = #685 design choice frozen in the #666
core spec §6 before these runs.

## What shipped

- `src/bil/models/m12_v2_grading.py` (new, additive; all v1 modules imported
  read-only and byte-untouched) + `tests/test_m12_v2_grading.py` (12 synthetic
  tests, data-free). CLI:
  `python -m bil.models.m12_v2_grading grade --ratings <csv> --sha256 <pin> --label <name> [--ratings ... repeated] --output <json>`
  (`--ratings/--sha256/--label` repeat in paired order; output must be new
  and outside the repo, exclusive-create).
- Reused by import from `m12_possession_grading`: `load_ratings_csv`
  (with a per-candidate `expected_sha256` pin instead of the hardcoded #548
  pin), `bil_fold_predictions`, `context_matched_bil`, `common_indices`,
  `summarize_shared`, plus `_possession_seqs`, `_ensure_registration_cwd`,
  `_require_outside_repo`, `_peak_memory_bytes`, `_sha256_file`.
  **Documented:** `summarize_shared` is called per candidate/fold with the
  candidate aliased onto the fixed #607 `bil548_*` keys (its `ARM_ORDER` and
  contrast names are frozen); the main candidate-minus-comparator contrasts
  use `m12_luck.paired_contrast` directly (Monday-week bootstrap, 10,000
  draws, seed 535, whole-game sensitivity included), because the comparator
  set here (all ten `matched_<arm>` plus #548) exceeds #607's fixed arms.

## Pool, gate, arms

Per fold the common pool is the **fixed #548 gate pool** — fixture
regular-season keys ∩ exact panel/fixture `y` ∩ #548 support (the exact
#607 pool) — identical keys for every arm (review r1, Blockers 1–2). A
candidate carrying any ratings for a fold season must have full support and
finite combined/intercept on *every* gate-pool row, else the run fails
closed naming label/season/support-rate: fallbacks are the candidate CSV's
responsibility (walk exports emit a row for every player), so deleting
players/days or co-grading a straw candidate cannot shrink the pool or flip
a headline (regression tests below). A candidate with no ratings at all for
a fold season does not participate in that fold (null entries). Pooled-Gold
per-arm level-free values are emitted only for arms present in *every*
Gold fold, over all Gold gate-pool rows on identical keys; arms absent
from any Gold fold are pooled `null` with the reason recorded. Pooled
paired contrasts are always on identical keys over the candidate's present
folds, labelled with folds/n. This matters for the #641 export, which
contains dev 2021/2022 origins only (below).

The reproduction gate is computed on the #548-only pool (the exact #607
pool), pooled over Gold, and fails closed unless both values are within
0.05 of **Documented** #607 constants:

| Gate (pooled Gold, n=418,477) | This fork (**Experimental**) | #607 pin | Gap |
|---|---|---|---|
| #548 context-matched LF MSE | 14259.132 | 14259.13 | 0.002 |
| Ten-arm (`ensemble_all`) LF MSE | 14251.626 | 14251.63 | 0.004 |

Both runs passed the gate before any output was written.

### Pooled-Gold level-free MSE on the common pool (n=418,477)

**Experimental** (candidate `v1_548_rerun` = the #548 CSV graded as a
candidate; identical to the `v1_548` comparator by construction):

| Arm | LF MSE | | Arm | LF MSE |
|---|---|---|---|---|
| ten-arm `ensemble_all` | 14251.63 | | `matched_lebron` | 14258.86 |
| ten-arm base (`ensemble_base`) | 14254.67 | | **#548 ctx-matched** | **14259.13** |
| `matched_xpm` | 14255.01 | | `matched_openrapm` | 14260.22 |
| `matched_current_pulse` | 14255.56 | | `matched_bpm_bpm2` | 14264.49 |
| `matched_darko_dpm` | 14255.72 | | `matched_pipm_classic` | 14265.47 |
| `matched_epm_v2` | 14255.95 | | `team_daily` | 14274.47 |
| `matched_arc` | 14257.38 | | context-only (`matched_hca`) | 14290.48 |
| `matched_ei_daily` | 14257.98 | | #548 combined (no context) | 14292.24 |

**Inferred** cross-check: the published full-fixture-pool values
(xPM 14255.05, PULSE 14255.60, DARKO 14255.76, EPM v2 14255.99) sit ~0.04
above these common-pool recomputations — exactly the two excluded
y-mismatch possessions, as scouted in S09. Per fold: Gold 2023–24
#548 ctx 14159.24 vs ten-arm 14151.19 (n=210,323); Gold 2024–25 14359.97 vs
14352.78 (n=208,154); Silver (exposed) 14286.47 vs 14277.48 (n=210,318).

### Candidate − comparator (pooled Gold, level-free Δ [Monday-week 95% CI])

**Experimental**, candidate = #548 re-graded (so Δ vs `v1_548` is 0 by
construction and the rest measure #548 against each comparator on the
identical pool — the table a future v2 candidate fills):

| Comparator | Δ LF MSE | 95% CI |
|---|---|---|
| ten-arm possession | **+7.51** | [+5.14, +9.81] |
| ten-arm base | +4.46 | [+2.85, +6.01] |
| `matched_xpm` | +4.12 | [+2.22, +5.92] |
| `matched_current_pulse` | +3.57 | [+1.87, +5.23] |
| `matched_darko_dpm` | +3.41 | [+1.99, +4.79] |
| `matched_epm_v2` | +3.18 | [+1.64, +4.71] |
| `matched_arc` | +1.75 | [−0.65, +4.09] |
| `matched_ei_daily` | +1.15 | [−0.35, +2.66] |
| `matched_lebron` | +0.27 | [−3.23, +3.56] |
| `matched_openrapm` | −1.08 | [−4.13, +1.89] |
| `matched_bpm_bpm2` | −5.36 | [−8.49, −2.15] |
| `matched_pipm_classic` | −6.33 | [−13.14, −0.58] |
| team_daily | −15.34 | [−18.04, −12.71] |
| context-only | −31.35 | [−34.26, −28.48] |

The ten-arm row reproduces #607's headline (+7.51 [+5.14, +9.81]) exactly.

### The #641 export through the same CLI

**Experimental:** the #641 FT-aware export (seasons 2021–2022 only,
SHA-256 `7568ae85…e443657`) has support 0.0 on every Gold/Silver fold —
by construction it carries no 2023+ origins, so its Gold level-free entries
are null and it does not shrink the pool (gate still passes on the #548
pool). Its comparable measurements here are next-season correlation and K0
(below). Grading a dev-only export on Gold is undefined, not zero; dev-fold
MSEs remain the #641 study's own (14012.605 / 13942.883 for its v1 control).

## Next-season zero-prior RAPM correlation (M11 semantics)

**Documented** semantics (`m11_run._next_season_target` +
`m11.player_diagnostics`, reused verbatim): rating table at the last origin
of season Y vs the single-season zero-prior RAPM of Y+1 (alpha `0.05·n/2`,
exposure-weighted centering, min 250 next-season possessions per side).
**Original** additions per spec §6: exposure-weighted Pearson (weights =
min(next-season off, def) possession counts) and Spearman. M11 arm tables
load from the frozen canonical/replay/OpenRAPM artifacts (latest available
pregame snapshot day per season; all ten arms available). Intersections are
pairwise per arm (n=398–418), whereas the published M11 table uses one
common pool (408/411 players), so small differences vs published are
expected.

**Experimental** — M11-semantics Pearson (offense/defense/total) and total
weighted-Pearson/Spearman:

| Arm (Y→Y+1) | n | r_O | r_D | r_T | wtd r_T | ρ_T |
|---|---|---|---|---|---|---|
| xpm 2023→24 | 417 | .498 | .365 | .445 | .488 | .433 |
| xpm 2024→25 | 418 | .486 | .384 | **.481** | .534 | .431 |
| pipm_classic 2023→24 | 414 | .508 | .397 | .461 | .517 | .444 |
| pipm_classic 2024→25 | 415 | .465 | .400 | .466 | .512 | .399 |
| epm_v2 2023→24 | 416 | .451 | .364 | .452 | .492 | .437 |
| epm_v2 2024→25 | 418 | .433 | .390 | .427 | .501 | .366 |
| darko_dpm 2023→24 | 417 | .476 | .361 | .443 | .480 | .420 |
| darko_dpm 2024→25 | 418 | .445 | .374 | .425 | .468 | .362 |
| current_pulse 2023→24 | 416 | .466 | .358 | .430 | .449 | .443 |
| current_pulse 2024→25 | 416 | .475 | .377 | .445 | .491 | .405 |
| ei_daily 2023→24 | 415 | .428 | .335 | .423 | .465 | .392 |
| ei_daily 2024→25 | 415 | .430 | .361 | .422 | .497 | .368 |
| lebron 2023→24 | 417 | .446 | .349 | .413 | .459 | .399 |
| lebron 2024→25 | 418 | .459 | .332 | .448 | .492 | .383 |
| openrapm 2023→24 | 414 | .469 | .372 | .423 | .498 | .405 |
| openrapm 2024→25 | 415 | .454 | .362 | .421 | .467 | .368 |
| bpm_bpm2 2023→24 | 414 | .477 | .333 | .396 | .448 | .352 |
| bpm_bpm2 2024→25 | 415 | .431 | .323 | .374 | .427 | .306 |
| arc 2023→24 | 406 | .407 | .338 | .394 | .455 | .373 |
| arc 2024→25 | 409 | .394 | .363 | .400 | .451 | .333 |
| **v1 #548 2023→24** | 414 | .428 | .314 | **.393** | .420 | .364 |
| **v1 #548 2024→25** | 415 | .432 | .362 | **.421** | .461 | .365 |
| v1 #548 2022→23 (exploratory fold) | 398 | .475 | .287 | .420 | .465 | .336 |
| ftaware #641 2021→22 | 403 | .439 | .282 | .459 | .477 | .391 |
| ftaware #641 2022→23 | 398 | .481 | .321 | .431 | .477 | .348 |

**Inferred** validation: every M11 arm reproduces its published total
within 0.016 (e.g. xpm .446/.481 published vs .445/.481 here; pipm
.461/.467 vs .461/.466), confirming snapshot timing and target fit. On
this metric #548 sits mid-pack overall but with the weakest defensive
correlations of the table in 2023→24 (.314); the #641 candidate edges
#548's exploratory-fold table on the shared 2022→23 target (.431 vs .420
total, n=398 both).

## K0 (#641 semantics)

**Documented** (`m12_impact_ftaware.k0_compare` reused): same-season
zero-prior target (ridges 2000/4000), opening-day ratings, equal-player
centering, ≥250 cohort. Reported absolute (candidate as its own control)
and candidate−#548 where a #548 opening exists. **Experimental:**

| Candidate | Season | n | Off RMSE | Def RMSE | Total RMSE |
|---|---|---|---|---|---|
| #548 (rerun) | 2022 | 460 | 1.6576 | 0.9592 | 1.8961 |
| #548 | 2023 | 462 | 1.5873 | 1.0252 | 1.9384 |
| #548 | 2024 | 486 | 1.6819 | 0.9859 | 1.9929 |
| #548 | 2025 | 494 | 1.6588 | 1.0362 | 1.9705 |
| ftaware #641 | 2021 | 485 | 1.6879 | 1.0230 | 1.8887 |
| ftaware #641 | 2022 | 460 | 1.7097 | 1.0133 | 1.9358 |

**Inferred** validation: the #641 absolutes reproduce the #641 study's
published candidate values (2021 total 1.8887 = control 1.890167 − 0.00144;
2022 total 1.9358 = 1.936957 − 0.00111), confirming CSV opening extraction
equals the walk openings. Caution: the ftaware 2022 candidate−#548 delta
(+0.0398 [+0.0088, +0.0723]) compares against the #548 *exploratory-fold*
2022 opening, not the #641 dev v1 control (published Δ −0.00111); only the
absolute rows are comparable across studies. K0 is a surrogate that can
reward shrinkage and never decides alone (#641 study).

## Runs, outputs, verification

| Run | Output (outside repo) | SHA-256 | Runtime / peak RSS |
|---|---|---|---|
| #548 candidate | `/Volumes/Mini SSD/bil-m12v2-out/685/grade-v1_548.json` | `a48c4388…fc03a702` | 79.1 s / 2.78 GiB |
| #641 candidate | `/Volumes/Mini SSD/bil-m12v2-out/685/grade-fta641.json` | `2be2354a…cd3e2c8a857c` | 27.0 s / 2.55 GiB |
| #548 candidate (r1-fix rerun) | `…/685/grade-v1_548-r1fix.json` | `a2c53949…4073` | 78.9 s / gate passed, 0 numeric diffs vs above |
| #641 candidate (r1-fix rerun) | `…/685/grade-fta641-r1fix.json` | `144e14b0…f50991ad` | 26.4 s / gate passed, 0 numeric diffs vs above |

Inputs: #548 CSV SHA-256 `7cdfb3f4…4de6` (the #607 pin;
`/private/var/folders/…/opencode/m12548/ratings.csv`), #641 export
`7568ae85…e443657` (`/private/tmp/bil641/run3/impact-ftaware-export-2026-12-13.csv`),
fixture `/private/tmp/bil570/reference-v1` (manifest SHA `bc9e053b…`,
verified by `read_fixture`). Both runs held a heavy-run slot with 2 threads.

Verification (**Experimental**): focused tests
`pytest -q tests/test_m12_v2_grading.py` → 16 passed (incl. the five r1
attack/pooled regression tests) plus `tests/test_m12_possession_grading.py`
predecessor suite green; full suite at first implementation
`pytest -q -p no:cacheprovider` → 3138 passed, 6 skipped; `ruff check .` and
`ruff format --check .` clean; `mypy src` (strict) clean. The gate above is
the in-run end-to-end check on real data. R1-fix reruns: #548 78.9s, #641
26.4s, both gates passed, zero numeric diffs vs published evidence.

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
cd <worktree> && PYTHONPATH=src OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 \
"$ROOT/.venv/bin/python" -m bil.models.m12_v2_grading grade \
  --ratings /private/var/folders/3v/1hxvmw1s3_sdqzk17lv2bmgc0000gn/T/opencode/m12548/ratings.csv \
  --sha256 7cdfb3f46bdbc38cce1037fa72196ba3d3029b5a03c24b8f68b00311dfa06de6 \
  --label v1_548_rerun \
  --output "/Volumes/Mini SSD/bil-m12v2-out/685/grade-v1_548.json"   # must not exist
```

## Limitations and deviations

- **Review r1 fixes (Blockers 1–2, implemented and rerun):** the first
  version let candidate support shrink the pool (a candidate could delete
  players/days, or a co-graded straw candidate could flip another
  candidate's headline) and pooled per-arm LF over per-arm fold subsets.
  Both are fixed: the pool is now the fixed #548 gate pool for every arm
  with fail-closed full-support enforcement for season-present candidates,
  and pooled LF is null-with-reason for arms absent from any Gold fold.
  Regression tests cover the reviewer's four attacks (deleted-player rows,
  straw co-candidate, omitted bad days, token unmatched day) plus the
  pooled-absent-fold case. Both real gradings were rerun under the fixed
  grader (`grade-v1_548-r1fix.json` SHA `a2c53949…4073`,
  `grade-fta641-r1fix.json` SHA `144e14b0…f50991ad`): a field-by-field
  comparison against the published evidence shows **zero numeric
  differences** (gate, per-fold arms/contrasts, pooled LF/deltas/CIs,
  next-season, K0), as expected since real candidate support is 1.0 — the
  files differ only in runtime/module-SHA telemetry and the new
  `absent_arms`/folds-n labels. The r1fix outputs supersede the originals.
- **R2 hardening (reviewer follow-up, implemented):** duplicate
  (season/fold, origin_date, player_id) rows in any ratings CSV fail closed
  in the fork's load wrapper (`assert_no_duplicate_rating_rows`, applied to
  candidates and the #548 comparator before the read-only #607 loader,
  whose silent last-wins is otherwise inherited). The published #548
  (428,732 rows) and #641 (221,450 rows) CSVs were asserted duplicate-free
  with the same check, so no rerun was needed.
- Next-season intersections are pairwise here vs one common pool in the
  published M11 table (differences ≤0.016 observed); M11 snapshot day is the
  latest available pregame day in-season (published: last regular-season
  game day's snapshot — same object when the arm publishes that day).
- K0 candidate−#548 for dev season 2022 uses the #548 exploratory opening;
  see the caution above. Absolute K0 is the portable quantity.
- Gold/Silver here are retrospective and previously exposed; nothing here
  selects or tunes any model. The value of this fork is measurement
  comparability for the v2 candidates that follow (#686 solver arms).
