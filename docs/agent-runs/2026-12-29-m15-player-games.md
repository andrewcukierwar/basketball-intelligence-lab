# Agent run: player-game table for the skills challenger

- **Date:** 2026-12-29
- **Status:** Awaiting review
- **Related issues:** #1031, #1038
- **Branch:** `claude/issue-1031-player-games`

## Objective and authorized scope

Delivery 1 of [the plan](../research/m15-skills-challenger-plan.md), approved by the maintainer on December 29: one table of player-games with tracking and matchups in a morning build. No live job, no model fit, no change to APEX.

## Work completed

- `src/bil/data/player_games.py`: the table and its two commands. `stats_mirror.py`: a parser for matchup pairs.
- `tests/test_player_games.py`: 18 tests.
- [Study note](../research/m15-player-games.md) with coverage, data faults and checks.
- Plan: as the maintainer asked, the slopes from predicted use to efficiency learn from 1996–97 on; only `α` needs T−30 lineups. Older seasons predict use from who took part and earlier games. That presence is known only afterwards, so the slopes are compared with a T−30 fit first.

## Key decisions and discoveries

- Kept apart from `apex_upstream/sources.py`, whose copy runs in the live APEX job.
- 2026–27 tracking rates jumped in the first week (rim shots defended −18%, touches −7%). Skills must be measured against the league of the same time.
- The NBA doubles matchup possessions in 68 games. `data/processed/matchups-v2-reviewed` has them uncorrected; whether that matters to models using it was not examined.

## Verification performed

| Check | Actual result |
| --- | --- |
| `pytest`, in five parallel parts | 5,547 passed, 6 skipped |
| `ruff check`, `ruff format --check`, `mypy src` | Pass |
| Future rows, rebuild hash, comparison with frozen tables | Pass, see the note |

## Blockers and remaining risks

- The table needs the daily APEX bundle; the check used the one of December 27. Nothing runs it each morning yet. That needs the maintainer's approval.
- Private output: `/Volumes/Mini SSD/bil-1031-out` (`history`, `v3`).

## Next actions

Delivery 2: register the Stage 1 settings on #1031, make one timing run, then fit the 28 skills.
