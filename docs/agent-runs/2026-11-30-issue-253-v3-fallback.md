# Agent run: diagnose the V3-native fallback rejections and bound a liveData-free route

- **Date:** 2026-11-30
- **Status:** Awaiting review
- **Related issues:** #253 (follows #214, #191)
- **Branch / commit / PR:** `claude/issue-253-v3-fallback-diagnosis`, one commit `#253 …` on `origin/main` at 2aaa3db. Not pushed, no PR.

## Objective and authorized scope

- **Goal.** Explain why the frozen `v3-native-1` + D3 fallback rejects about 13–14% of exposed games without liveData. Estimate what liveData-free evidence can recover, rank bounded repairs, name repairs that would weaken a limit, and draft a child issue with a coverage ceiling.
- **Falsification.** If the ceiling is below 97% without liveData, report that the V3-only route is not viable.
- **Constraints.** Exposed seasons only (2023–24, 2024–25, 2025–26). No NBA-host requests. No change to frozen adapters, protocols, limits or verdicts. Repairs are proposed, not implemented.

## Work completed

- **[`scripts/v3_fallback_diagnosis.py`](../../scripts/v3_fallback_diagnosis.py)** (new). Subcommands:
  - `build`: forced fallback, or `--reference` for the liveData build;
  - `classify`: every rejected game and every unresolved slot;
  - `simulate`: the proposed rules fill only the slots the frozen code leaves open, optionally with `--trial 0|1`;
  - `trials`, `compare` and `report`.
  - Every build runs the frozen `build_pilot`, with module attributes replaced only during the call. No adapter file changed.
- **[`tests/test_v3_fallback_diagnosis.py`](../../tests/test_v3_fallback_diagnosis.py)** (new, 18 tests). Fixture tests for S0, S3, S1, slot listing, the E rules, D3 precedence, F1/F2, stub and technical preparation, simulation scope, liveData withholding, root-cause classes, the floor, trial labels and unresolved-possession counting.
- **[`docs/research/v3-fallback-failure-diagnosis.md`](../research/v3-fallback-failure-diagnosis.md)** (new): taxonomy, slot causes, ranked repairs, limit-weakening repairs, irreducible core and the child-issue draft.
- **[`docs/research/v3-fallback-failure-diagnosis-counts.json`](../research/v3-fallback-failure-diagnosis-counts.json)** (new): written by `report`. A second run produced byte-identical output.

## Key decisions and discoveries

- **Verdict (Experimental).** The V3-only route is not viable. With every bounded rule plus the immaterial-choice rule, the ceiling is 96.5% for the 2024–25 regular season (7 games short), 95.1% for the 2023–24 playoffs and 95.2% for the 2024–25 playoffs (2 short each). Keep waiting for Shufinskiy liveData.
- **Cause (Experimental).** 518 of 556 rejections stop at V3 text slots:
  - substitution names: S0 suffix ambiguity, display forms;
  - blank jump balls D3 cannot assign;
  - ambiguous jump-ball recoverers;
  - double-foul pairs.
- **Bounded rules (Experimental).** They recover 438 games, with lineups and possessions identical to liveData except in 2 games.
- **Adoption threshold (Original).** E rules are adopted at 99% or better agreement with liveData. E2 (98.3%), E1 (90%) and E8 (44.8%) are rejected.
- **Named, not made.** These repairs weaken a limit:
  - the immaterial-choice rule, which relaxes the `v3_native_unresolved` hard check;
  - E2, E8 and E1;
  - Bentes or Bill Mill data as adapter input, which would break C1/C2 independence for R5/R6;
  - a looser minutes tolerance.
- **The hard checks never choose a team (Experimental).** Both team choices always gave the same accept/reject outcome, so box evidence is exhausted.
- **Failed approaches, all fixed before the final run:**
  - an "E5" rule that assumed liveData records no team;
  - a reference loader that missed team-only recoveries (`raw_actor_id`);
  - a display-form helper that also stripped suffixes;
  - a lineup check that skipped single-candidate pools.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | Pass: 722 passed, 3 skipped |
| `uv run ruff check .` | Pass |
| `uv run ruff format --check .` | Pass: 436 files formatted |
| `uv run mypy src` | Pass: no issues in 90 files. The script is outside `src`. Run under `mypy --strict`, it reports only two `attr-defined` errors, for the non-exported attributes it patches. |
| Full rerun into `data/interim/v3-fallback-diagnosis-2026-11-30/run3/` | Completed: builds, classify, simulate, trials and compare for all three seasons |
| `report` run twice | Byte-identical JSON |
| liveData reference builds vs protocol §2 | Match: 1,221/81, 1,202/84, 1,220/84 |

## Blockers and remaining risks

- **No independent review yet.** The lead should arrange one.
- **Two small differences not fully traced.**
  - Forced-fallback acceptance is 1 and 4 games above protocol §2's 1,141 and 1,130.
  - The D3 agreement denominator is 4,898, against protocol §2's 4,815.
  - Neither changes the verdict.
- **Trials fill all open slots in a game with one team.** Only one rejected game has two open slots.
- **Data under `data/` is not committed.** Outputs are in `data/interim/v3-fallback-diagnosis-2026-11-30/`. `run3/` is final; the top-level files and `run2/` are superseded intermediates.

## Next actions

- Independent review of the diff and the research note.
- The lead decides whether to file the child issue from §6 of the note. It would be an adapter revision (`v3-native-2`) needing protocol registration, not a qualification route.
- Keep #214's Stage R waiting for the Shufinskiy liveData release.
