# Agent run: PULSE freeze and M11 validation (#361)

- **Date:** 2026-12-10
- **Status:** Completed
- **Related issues:** #361 (M11b validation), #357 (tracker), #360, #476 (inputs), #501 (deferred #360 follow-ups)
- **Branch / commit / PR:** `claude/issue-361-pulse-validation`, PR #504.
  - Harness: e7357e4. Freeze: 8d09467.
  - Amendment 1: fix 9761203, record 637df8b.
  - Amendment 2 (review): ae8ec1c and 98cf4dc, record a29d7fb (sha256 ec920864…).
  - Amendment 3 (mechanical rebind after merging main; `pilot_sources.py` only): 5623a47, final record 2d0e04f (sha256 9498f663…).

## Objective and authorized scope

Freeze, then score, Season PULSE v4 and Current PULSE v1 with every §7 ablation and structural head-to-head on the M11 harness. Publish `pulse-validation.md`, `pulse-validation-v1.json` and the gaps report (pulse-methodology.md §7), whatever the results show. No reselection or tuning on 2023+ outcomes.

## Work completed

- `src/bil/models/pulse/validation.py`:
  - `freeze` / `check_freeze`: hashes the build manifests, θ, gates, comparator exports, the cache, the spec and ADR texts and the import closure.
  - `score`: exports the 13 arms, runs the native possession view with the LEBRON level, the slices and the uncertainty diagnostic.
  - `shared`: `m11_run.run` with widened references and the comparators' frozen unrated values.
  - `report`.
- `tests/test_pulse_validation.py`: 12 tests covering the arm tables, ADR extraction, export checks, adapters, verdicts, the loader wrapper, comparator config hashes, game-MSE capture and mapping.
- `docs/research/pulse-freeze-v1.json` (committed before scoring; two disclosed amendments), `pulse-validation.md` and `pulse-validation-v1.json`.
- Private outputs are in `data/processed/pulse-validation-v1/`. The final outputs are `native-rebind` and `shared-rebind` (identical to `native-final` and `shared-final`); the committed JSON is built from these. Earlier runs, kept for audit, are `native`, `native-r2`, `native-r3`, `shared` and `shared-r2`.
- **Review remediation (Opus, PR #504).**
  - Game pairs are now decided on §7's margin MSE (seed 2023). It is computed from M11's own per-game predictions, captured via a `game_scores` wrapper and checked against M11's RMSE. Previously they were decided on M11's RMSE intervals (seed 39).
  - The secondary shared views (context-matched and context-free, role, home/away, all game slots, Brier, calibration) are in the JSON and the doc, restricted to the registered pairs.
  - Rounding and attribution are corrected.

## Key decisions and discoveries

- **Results (Gold).**
  - The Kalman filter is a gain: `kalman-off` +11.3 possession MSE and +14.7 projected margin MSE.
  - The prior is a gain (`prior-zero` worse).
  - **The four-model stack is not a demonstrated gain** for either estimand. `current-ridge-lgbm` is better than `current_pulse`.
  - **C1's DARKO claim does not reproduce:** margin MSE −0.15 [−1.31, +0.97].
  - On the context-matched shared possession view, `current_pulse` beats `darko_dpm` (−9.65). DARKO's native edge is its context head.
  - `current_pulse` is not better than `team_daily` on games (inconclusive in both cohorts).
  - `season_pulse_ahead` is worse than BPM and PIPM on games.
  - The runtime guard did not fire.
- **Uncertainty diagnostic.** `uncertainty_std` correlates *negatively* with future rating movement (ρ −0.47): inactive players accumulate variance but cannot move. Reported as a finding; nothing is decided on it.
- **Interpretation choices** (in the freeze): DARKO and EI native pairs get no verdict (context heads, #355 precedent); comparators keep their frozen unrated values; `hca` = level alone.
- **Freeze amendment.** The first shared run crashed on a comparator config-hash bug before producing any result. The fix changed no rule. The freeze was re-recorded with an `amendments` entry and native scoring was rerun. Results and export hashes were identical; Spearman differed by ≤ 6×10⁻⁹ from tie order.
- **Second amendment, after the shared results.** The game metric was corrected to the §7 rule. It changes one Silver verdict: `team_daily`, from worse to inconclusive. No Gold verdict changes.

## Verification performed

| Check | Actual result |
| --- | --- |
| `pytest -q` (full) | Pass: 1636 passed, 4 skipped (merged with main, final head) |
| `ruff check`, `ruff format --check`, `mypy src` (strict) | Pass |
| `check_freeze` against the committed record | Pass (score and shared both ran it) |
| Native rerun reproducibility | Results and exports identical; movement Spearman Δ ≤ 6e-9 |
| Independent review | Opus (fresh context): 2 blockers (game seed/metric; missing secondary views), both fixed; re-review: no blockers; 3 doc nits fixed |
| Final rerun under the final freeze | Native results, exports, M11 cohorts and game MSE all identical to the earlier runs |

## Blockers and remaining risks

- The movement diagnostic's SQL has no ORDER BY, so ties order nondeterministically at about 1e-9. Fixing it changes the code hash; deferred.
- Season PULSE split-half and absence checks, 2026-27 and the published-PULSE agreement diagnostic were not run (§7).

## Next actions

- Independent review, CI, merge. Then mark #361 done and update #357 (M11b complete).
- The stack and cross-fitting findings suggest a leaner-stack arm. That would need a **new issue and a new freeze** (§5 exit gate); it is not authorized here.
