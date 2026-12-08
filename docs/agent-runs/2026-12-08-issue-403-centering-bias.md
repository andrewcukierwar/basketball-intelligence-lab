# Agent run: M11 snapshot-centering bias (#403)

- **Date:** 2026-12-08
- **Status:** Complete, pending review and merge
- **Related issues:** #403 (parent #47; informs #348; unblocks #414 and #430)
- **Branch / PR:** `claude/issue-403-centering-bias`; PR to follow

## Objective

Choose between Option A and Option B for the unweighted snapshot-centering bias in M11's matched possession views. Add the bias/variance decomposition and tests before #348.

## Work completed

- **Decision: Option A, additive** ([ADR-0058](../DECISIONS.md); [protocol amendment](../research/m11-benchmark-protocol.md#amendment-level-bias-and-the-calibrated-view-403-2026-12-08)).
- `bil.evaluation.m11`:
  - `mse_decomposition`: `mean_error`, `bias_sq` and `var_mse`, now included in every `possession_scores` result;
  - `development_possessions`;
  - `development_intercepts`, guarded to regular-season possessions before 2023-07-01.
- `bil.evaluation.m11_run`:
  - loads the 2021–23 development rows;
  - computes per-arm development signals, including the `team_daily` dev signal;
  - checks that the development rows equal the context freeze (row count, plus a zero `hca` intercept);
  - adds a `context_calibrated` view for regular season and playoffs;
  - records the intercepts in the manifest.
- Tests (`tests/test_m11_benchmark.py`):
  - an asymmetric (−1.7, −0.3) replacement world, where `context_matched` has bias² of about 27.6 and the calibrated view brings it to about 0, with `var_mse` unchanged;
  - leakage and playoff guards;
  - the decomposition arithmetic.

## Key decisions

- **Why not Option B.** Changing the centering in place would alter the frozen #332, #338 and xPM results and the #347 tables. Option A keeps them and fixes the level artifact for #348.
- **Freeze status.** `pipm-freeze-v1` hashes `bil.evaluation`, so it becomes historical (reproducible at its freeze commit), like `bpm-freeze-v1` and `xpm-freeze-v1`.

## Verification

| Check | Result |
| --- | --- |
| `pytest -q` | 1423 passed, 4 skipped |
| `ruff check`, `ruff format --check`, `mypy src` | Pass |
| Real-data M11 four-model score at `c04a797` (37 s) | `hca` intercept 0.000; development count 418,731 matches the freeze. See below. |
| Independent review (Opus, high effort) | One blocker: overstated claims and leftover-bias reordering. Fixed by demoting the view and escalating; wiring, leakage and parity confirmed. |

## Real-data check (four pinned models)

- **Timing.** The calibrated view was coded and committed at `c04a797` *before* this run. The run is a harness check on previously inspected Gold data and development-exposed Silver data. After the run and the review, `ff83aae` reverted the calibrated-primary rule to the original `context_matched` primary. That reversion is outcome-informed, and it is disclosed in the amendment and in ADR-0058.
- **Development intercepts α:**

  | Arm | α |
  | --- | --- |
  | DARKO | −4.23 |
  | OpenRAPM | −4.15 |
  | LEBRON | −3.73 |
  | EI | −3.30 |
  | `team_daily` | −0.002 |
  | `hca` | 0 |

- **Gold regular-season mean error, `context_matched` → `context_calibrated`:**

  | Arm | Matched | Calibrated |
  | --- | --- | --- |
  | DARKO | −3.43 | +0.81 |
  | OpenRAPM | −3.77 | +0.38 |
  | LEBRON | −2.06 | +1.67 |
  | EI | −1.13 | +2.17 |
  | `hca` | +1.77 | +1.77 |

  The calibrated mean errors land on both sides of the drift every arm shares (`hca` +1.77). `var_mse` is unchanged by construction.
- **Blocker from independent review.** Leftover bias reorders the models.
  - Gold regular-season MSE order is EI < LEBRON < DARKO < OpenRAPM matched, but DARKO < OpenRAPM < LEBRON < EI calibrated.
  - EI − DARKO is +6.33 [4.71, 7.91] calibrated, while on `var_mse` it is +2.26.
  - In Silver the calibrated order comes entirely from leftover bias².
  - **Cause:** α removes the development-era centering offset, and snapshot composition drifts after it.
  - **Response:** `context_calibrated` was demoted to a secondary diagnostic, and `context_matched` stays primary. The primary-view choice for #348 is escalated to the maintainer on #348, because it is now outcome-informed.
- **Gold playoffs.** The bias falls but does not vanish, for example DARKO −7.97 → −3.73.

## Next actions

- #414 and #430: cut `bpm-freeze-v2` on the amended harness, then rescore v4 with `context_matched` as primary and `context_calibrated` reported as a diagnostic.
- #348: the maintainer chooses the primary possession view. Options: keep matched with `var_mse` beside it, uncentered plus intercept, or co-primary.
