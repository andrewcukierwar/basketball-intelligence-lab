# Agent run: M11a review follow-ups (#462–#465)

- **Date:** 2026-12-09
- **Status:** Awaiting review and merge (see the PR)
- **Related issues:** #462, #463, #464, #465 (parent #350). This run supersedes an earlier blocked attempt, whose handoff (`2026-12-09-issues-462-465-swarm-blocked.md`) is untracked in the main checkout and was never committed.
- **Branch / commits:** `claude/issue-462-465-xpm-followups`, with one or two commits per issue: `755d100` and `164abe7` (#462), `6dde3d4` (#464), `ea099ea` and `40c5cd2` (#463), `c9a08a1` (#465).

## Objective and authorized scope

The maintainer asked for autonomous work on the four issues the Gemini review of M11a opened. Every Gemini finding was verified on pre-2023 data before any fix. No 2023+ outcome was read. `xpm-freeze-v1` and `xpm-freeze-v2` are unchanged, and no new freeze was made.

## Work completed

- **#462, stability ridge.**
  - `stack.lagged_anchors` is replaced by `fit_recursive`, which anchors on the regularized parent dated *t*−1.
  - New `responsiveness` measure and a new `select_ridge` rule: a strength is admissible only if the parents are stable and the 2022–23 parent's responsiveness is ≥ 0.5. Stable families are never regularized, and if no strength is admissible the parents stay unregularized.
  - Spec §3.6 amended, and [ADR-0063](../DECISIONS.md) added.
  - Private build `data/processed/xpm-stack-v5`: same inputs as v4, 63 s. Aggregates are in `docs/research/xpm-stack-v5.json`, with a v5 section in `xpm-stack.md`.
- **#464, B2B matching.**
  - `validation.b2b_head` and `calibrate_b2b` add B as a fixed offset after each model's own head.
  - The new `xpm-b2b-matched` replaces `xpm-b2b-refit` in the matched pairs. `GAME_B2B_MATCHED_V2` keeps v2's historical set.
  - The attenuation caveat is in `xpm-validation-v2.md`, and the spec is amended for the next freeze version.
- **#463, foul-wide study.**
  - The script now reports the lineup-only score, the differing-row and `final_two_minutes` decomposition, and RMS(Δcontext) and RMS(Δlineup).
  - Rerun at `ea099ea`; every earlier value reproduced exactly.
  - Docs corrected. The decision is unchanged and now rests on the inconclusive tie-break.
- **#465, provenance and docs.**
  - New test checks `xpm-freeze-v2` against the squash commit `4278667`.
  - Replay text corrected.
  - Year-to-year and next-season RAPM tables added, with the pool growth disclosed.
  - Fixed the `xpm-rolling-v2` typo, scoped the v2-only notes, clarified the 29 veterans against the 170 moved players, and documented `impute=None`.

## Key decisions and discoveries

- **#462: no ridge strength helps.** On pre-2023 folds, every stabilizing strength with a recursive or lagged anchor leaves the 2022–23 parent ≤ 36% responsive for `xpm`, `w2-50`, `raw`, `ctx-base` and `prior-box`. The MSE gains are at most about 0.01%. All arms therefore use unregularized parents, and the stability falsification stands unremedied.
  - The instability is mostly relative change in small weights (`P_D`, `B90_D`).
  - Fixed equal-weight shrinkage stabilizes at κ = 0.1 with responsiveness 0.62–0.71. It was rejected because it changes the remedy's estimand and worsens `xpm`'s inner-fold MSE. ADR-0063 flags this as a judgment call for the maintainer.
  - The 0.5 bound was set after seeing the pre-2023 grid. That is disclosed, and any bound above 0.36 gives the same outcome.
- **#464.** Slopes on the 2021–23 development games reproduce the issue exactly: `xpm` 1.095, `darko_dpm` 0.881, `bpm_bpm2` 0.732, `pipm_classic` 0.534. The v2 table is not rescored, because that would read 2023+ outcomes outside a freeze.
- **#463.**
  - Lineup-only: +0.0155 [−0.018, +0.055]. Full-prediction decomposition: −60,216 from the differing rows and +188,691 from the identical rows.
  - The issue's 92.4% is the net over all `final_two_minutes` rows.
  - RMS(Δlineup) per scored row is 0.075, against 0.045 in the issue, whose definition is not stated.
- **#465.** At `4278667`, every code hash, every doc hash and ADR-0056 match. Only the raw ADR-0061 section differs, by one trailing newline. My counts differ from the issue's "~141": 193 of the 344 moved rows are experience-1 rows, and of the 170 players who move by more than 0.01, 165 are experience-1 rows.
- **Freezes.** `features.py` and `validation.py` already drifted from `xpm-freeze-v2` before this branch, and the code-hash drift lists for every freeze are unchanged.
  - I first checked only code hashes. The reviewer caught that `check_freeze` compares whole record keys. This branch adds v2 record differences at HEAD: `b2b_matched` (#464) and the `xpm-methodology.md` and `xpm-stack.md` doc hashes (spec amendments).
  - These are disclosed in `xpm-validation-v2.md` (Provenance) and ADR-0063. v2 could not pass `check_freeze` at HEAD before this branch either.
- **Not updated.** `validation.record()`'s v2 description text (`known_deviations`, the lagged ridge) still describes v2. Update it when building the next freeze version.

## Verification performed

| Check | Actual result |
| --- | --- |
| `pytest -q` (worktree, `PYTHONPATH=src`) | 1,510 passed, 4 skipped |
| `ruff check .`, `ruff format --check .`, `mypy src` | Pass |
| Freeze drift recomputation, all records | Code-hash drift lists unchanged. The v2 record now also differs on `b2b_matched` and two spec-doc hashes (disclosed) |
| `stack_run` build `xpm-stack-v5` at `755d100` | Clean tree, 63 s, 3.7 GB peak RSS |
| `validation dry` (dev only) with the new B2B path | Ran in 19 s |
| `scripts/xpm_foul_wide_dev.py` at `ea099ea` | Reproduces the #456 values exactly |
| Independent review | Fresh-context Opus reviewer (read-only). One blocker: undisclosed record-key drift, now disclosed. The nonblocking wording items were fixed, and a selected-ridge responsiveness test was added. Focused re-review requested. |

## Blockers and remaining risks

- The 2023+ ratings of the stack arms change from v4 to v5, but nothing is scored. Any use needs a new freeze version (xpm-freeze-v3), which is not authorized here.
- The choice between the recursive anchor and fixed equal-weight shrinkage is open for the maintainer (ADR-0063).

## Next actions

- Merge after review and CI.
- If the maintainer wants an xPM v3 freeze, it should:
  - bind `xpm-stack-v5`, or a rebuild on `xpm-prior-v5`;
  - use the #464 matcher;
  - update the `record()` text.
