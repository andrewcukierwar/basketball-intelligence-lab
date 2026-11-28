# Agent run: #133 revision-3 registration and 2025–26 evaluation

- **Date:** 2026-11-28
- **Status:** Completed (verdict FAIL on R2)
- **Related issues:** #133, #166, #163, #42 (unchanged)
- **Branch / commit / PR:** #188, merged as `af70ad5` (registration). Result on `claude/issue-133-r3-result`.

## Objective and authorized scope

The maintainer authorized revision 3 (ADR-0044): semantic flopping checks, cross-implementation corroboration and tiered evidence. It was to be registered and independently reviewed before 2025–26 was opened, then run once. The maintainer also asked for a comparison of V3-native engines.

## Work completed

- **Merged in #188.** The protocol, comparators (`v3_semantic_flopping.py`, `v3_corroboration.py`), the verdict script, the `--conditional-v3` opt-in, and the [engine comparison](../research/v3-native-engine-comparison.md).
- **Result review.** A fresh Haiku review of the result doc found five disclosure gaps. All were fixed: the rerun, R7, the directories, the quarantine arithmetic and the labels.
- **Review.** A fresh Sonnet review found three blockers: the R5 denominator, the R4 single archive, and a count-only R4 match. A Haiku re-review then confirmed the fixes.
- **Evaluation.** Ran from a clean worktree at `af70ad5`. See the [result](../research/v3-event-path-r3-result.md).

## Key decisions and discoveries

- **Engines.** Keep BIL's adapter. Its possession count is closer to the NBA's than either external engine, and it wins every adjudicated disagreement. nba-lineup-model is unlicensed.
- **2025–26 fails on coverage.** One new action, `('Heave', 'Team Field Goal Attempt')`, quarantines 804 games. On the accepted games, C1 is 99.999% and C2 ownership 99.996%.
- **No retuning.** Per protocol §5, the adapter is not retuned on 2025–26, which is now development evidence only.

## Verification performed

| Check | Actual result |
| --- | --- |
| Runs 1–4 (capture, build, check, rows) | Completed. 26 of 26 checks pass |
| Run 5 `season_quality` | Crashed: null margin at `season_quality.py:163`. The permitted same-commit rerun crashed identically |
| Runs 6–7 | Completed at the same commit |
| Run 8 verdict | Not run (needs run 5). R1–R8 hand-computed with the script's formulas: R2 and R8 fail, the rest pass |

## Blockers and remaining risks

- **Revision 4.** Needs a new registration on an unexposed cohort (2026–27).
- **Defect.** The `season_quality` null-margin crash needs a fix.

## Next actions

- Revision-4 heave mapping, developed on 2023–26, then registered on 2026–27.
- Fix the `season_quality` margin crash.
- #166 stays blocked.
