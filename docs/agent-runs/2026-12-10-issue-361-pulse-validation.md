# Agent run: PULSE freeze and M11 validation (#361)

- **Date:** 2026-12-10
- **Status:** Awaiting review
- **Related issues:** #361 (M11b validation), #357 (tracker), #360, #476 (inputs), #501 (deferred #360 follow-ups)
- **Branch / commit / PR:** `claude/issue-361-pulse-validation`. Harness e7357e4; freeze 8d09467; fix 9761203; freeze amendment 637df8b.

## Objective and authorized scope

Freeze, then score, Season PULSE v4 and Current PULSE v1 with every §7 ablation and structural head-to-head on the M11 harness. Publish `pulse-validation.md`, `pulse-validation-v1.json` and the gaps report (pulse-methodology.md §7), whatever the results show. No reselection or tuning on 2023+ outcomes.

## Work completed

- `src/bil/models/pulse/validation.py`:
  - `freeze` / `check_freeze`: hashes the build manifests, θ, gates, comparator exports, the cache, the spec and ADR texts and the import closure.
  - `score`: exports the 13 arms, runs the native possession view with the LEBRON level, the slices and the uncertainty diagnostic.
  - `shared`: `m11_run.run` with widened references and the comparators' frozen unrated values.
  - `report`.
- `tests/test_pulse_validation.py`: 9 tests covering the arm tables, ADR extraction, export checks, adapters, verdicts, the loader wrapper and comparator config hashes.
- `docs/research/pulse-freeze-v1.json` (committed before scoring and amended once), `pulse-validation.md` and `pulse-validation-v1.json`.
- Private outputs are in `data/processed/pulse-validation-v1/`: `native` (first run), `native-r2` (amended freeze), `shared` and `report.json`.

## Key decisions and discoveries

- **Results (Gold).**
  - The Kalman filter is a gain: `kalman-off` +11.3 possession MSE and +0.52 margin RMSE.
  - The prior is a gain (`prior-zero` worse).
  - **The four-model stack is not a demonstrated gain** for either estimand. `current-ridge-lgbm` is better than `current_pulse`.
  - **C1's DARKO claim does not reproduce:** −0.005 [−0.048, +0.038].
  - `current_pulse` is not better than `team_daily` on games.
  - `season_pulse_ahead` is worse than BPM and PIPM on games.
  - The runtime guard did not fire.
- **Uncertainty diagnostic.** `uncertainty_std` correlates *negatively* with future rating movement (ρ −0.47): inactive players accumulate variance but cannot move. Reported as a finding; nothing is decided on it.
- **Interpretation choices** (in the freeze): DARKO and EI native pairs get no verdict (context heads, #355 precedent); game verdicts use the M11 margin-RMSE intervals (sign-equivalent to MSE); comparators keep their own unrated values; `hca` = level alone.
- **Freeze amendment.** The first shared run crashed on a comparator config-hash bug before producing any result. The fix changed no rule. The freeze was re-recorded with an `amendments` entry and native scoring was rerun. Results and export hashes were identical; Spearman differed by ≤ 6×10⁻⁹ from tie order.

## Verification performed

| Check | Actual result |
| --- | --- |
| `pytest -q` (full) | Pass: 1597 passed, 4 skipped (before the fix commit); `tests/test_pulse_validation.py` 9 passed after it |
| `ruff check`, `ruff format --check`, `mypy src` (strict) | Pass |
| `check_freeze` against the committed record | Pass (score and shared both ran it) |
| Native rerun reproducibility | Results and exports identical; movement Spearman Δ ≤ 6e-9 |
| Independent review | Pending (Opus, fresh context) |

## Blockers and remaining risks

- The movement diagnostic's SQL has no ORDER BY, so ties order nondeterministically at about 1e-9. Fixing it changes the code hash; deferred.
- Season PULSE split-half and absence checks, 2026-27 and the published-PULSE agreement diagnostic were not run (§7).

## Next actions

- Independent review, CI, merge. Then mark #361 done and update #357 (M11b complete).
- The stack and cross-fitting findings suggest a leaner-stack arm. That would need a **new issue and a new freeze** (§5 exit gate); it is not authorized here.
