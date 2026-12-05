# Agent run: LEBRON chronological validation and freeze (#318)

- **Date:** 2026-12-04
- **Status:** Awaiting re-review
- **Related issues:** #46, #318; consumes #314–#317 and #322
- **Branch / commit / PR:** `claude/issue-318-lebron-validation`; the freeze record was committed at `96a711e`; PR to follow.

## Objective and authorized scope

The maintainer asked for the open LEBRON issues to be worked autonomously, one by one, with subagents only for independent review. #318 asks for the following:
- a committed freeze record before any 2023+ scoring
- both primary configurations against DARKO, EI, `team_daily` and `hca` on DARKO's harness
- possession MSE as the primary metric, plus team-game metrics, stability and next-season RAPM
- the preregistered ablations
- provenance labels
- the validation note, a gaps report and machine-readable results
- a post-freeze agreement diagnostic against published LEBRON

## Work completed

- **`src/bil/models/lebron/validation.py`:**
  - The `freeze` and `evaluate` phases, 26 arms in all.
  - The zero-prior λ selection.
  - Calibration heads fit on 2021–23.
  - Next-season and stability checks.
  - A guard: `evaluate` refuses to run unless the freeze is committed, and rechecks code and input hashes against it. It also pins the DARKO archive and checkpoints each period.
- **`src/bil/models/darko/validation.py`:** an optional capture hook that exposes DARKO's possessions, predictions and games. The default behavior is unchanged.
- **`src/bil/models/lebron/box_prior.py`:** a `--hard-roles` build for the hard-roles ablation (`lebron-box-prior-hard-v1`).
- **`src/bil/models/lebron/agreement.py`:** the post-freeze diagnostic. It covers:
  - the current `/data/` files
  - as-published Wayback snapshots, one per season
  - restatement between the two
  - boxLEBRON vs #316, and LA-RAPM vs #317
- **Tests:** `tests/test_lebron_validation.py` (11), `tests/test_lebron_agreement.py` (4), and a `harden` test in `tests/test_lebron_box_prior.py`.
- **Docs:**
  - `docs/research/lebron-freeze.json`
  - `lebron-validation.md`, `lebron-validation-gaps.md`
  - `lebron-validation-v1.json`, `lebron-agreement-v1.json`
- **Private outputs:** `data/processed/lebron-validation-v1/`, `data/processed/lebron-box-prior-hard-v1/`.

## Key decisions and discoveries

- **Pre-freeze review** (fresh Opus subagent, high effort):
  - Round 1 found three blockers: a NULL correlation crash in stability, a freeze guard that did not check code or configuration, and no smoke tests. All were fixed.
  - The re-review found no blockers. Its pre-commit checks on the freeze file were followed.
  - One of those checks caught the 2026 zero-prior λ at the lower edge of the grid. The grid was widened to 0.001 before the freeze; the pick stayed at 0.01, now interior.
- **Results:**
  - **Possession MSE.** Both primaries are worse than DARKO and EI by 23–40, with every interval above 0. Part of the gap is the missing context term.
  - **Team-game metrics.** Under the matched #39 head, both primaries are level with DARKO and EI. With its own frozen head, `2026_A` is level with or better than them, and `classic_A` is level.
  - **R2.** Luck adjustment improves stability, but improves the primary metric only for `classic` in 2023–25. Role padding (ii) is not the best padding for `2026`, and hard vs soft roles makes no difference.
  - **Clear effects.** The box prior, the full model over the prior alone, and the decay window.
- **Agreement:**
  - `classic_A` correlates 0.93 with as-published LEBRON, but its spread is about 1.35–1.6 times too wide.
  - LA-RAPM agrees only weakly with #317 (r 0.49 / 0.61). It agrees just 0.66 with published LEBRON itself, so it is a different estimand.
  - Published values were restated (as-published vs current r 0.95).
  - Published values were first read about 12:31, after the freeze commit and before the scored run started (18:54). The hash guard keeps them out of the results.
- **Interruption.** The evaluation run was interrupted once by a computer restart and rerun from the start, because no checkpoint had been written yet. It took 2.9 hours.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | 1147 passed, 3 skipped |
| `ruff check .`, `ruff format --check .`, `mypy src` | Pass |
| Freeze crosscheck vs published #317 as-of | Max difference 5e-9 over 5,657 player-games |
| DARKO rerun vs archive | Matched (`darko_rerun_matches_archive.checked: true`) |
| Freeze guard at evaluate time | Passed: the 20 frozen dependency files matched `332ee00`'s hashes, against the committed freeze |
| Pre-freeze independent review | Two rounds (Opus, high effort); round 2 found no blockers |
| Post-results independent review | Opus subagent, high effort: no code bugs, no leakage. Two write-up blockers were fixed: the order of reading published values relative to the evaluation, and the matched `ei39` head result. Non-blocking items were applied. |

## Blockers and remaining risks

- **Development exposure.** 2023–25 is previously inspected, and 2025–26 is development-exposed. Neither is a clean hold-out.
- **Secondary metrics for ablations.** They are not computed, because each would need its own margin head (gaps report).
- **LA-RAPM.** The low agreement is unexplained: different shrinkage or a multi-season estimand are possible.

## Next actions

- Independent review of the PR. Then merge and close #318, and update #46.
- **Possible follow-ups (proposals only):**
  - a LEBRON possession model with a context or home-court term
  - padding (i)/(iii) for `2026`, as a separate experiment under project plan rule 3
