# Agent run: what the GitHub mirrors add

- **Date:** 2026-12-24
- **Status:** Reviewed and approved
- **Related issues:** #936, #946, #483, tracker #947
- **Branch:** `claude/issue-936-mirrors`

## Objective and authorized scope

Audit and build the unused tables of the admitted mirrors, test assignment difficulty on held-out games, and decide what the weekly #483
captures are for. No NBA host was contacted and no live job was changed.

## Work completed

- `bil.data.stats_mirror` reads tracking, defensive box scores, season hustle and season shot dashboards.
- `bil.data.dashboard_history` reads the mirror's daily commits as dated dashboards and single games.
- `bil.evaluation.assignment_936` scores assignment difficulty on v10's margins, under a protocol committed first.
- The shot report is on the weekly capture list in code only.

## Key decisions and discoveries

- ADR-0127, with the numbers in [the audit](../research/mirror-tables-936.md).
- Two statements in the issue do not hold: `boxscoredefensivev2` has no 2016-17 players, and it is not needed for a live feed.
- Tried and dropped: a fixed publishing delay per dashboard, adding late corrections to a player's latest game, and single games from the shot
  dashboards.

## Verification performed

| Check | Actual result |
| --- | --- |
| Defensive files against reviewed matchups | At least 99.9% equal in every season |
| Rebuilt single games against the NBA's per-game tracking | 99.2% of passes, 99.1% of touches, 98.9% of rim shots defended |
| First review (Astra 6.3, medium) | Five blockers, all about single games: the delay was chosen with later data, one game was mixed up with the next, shot dashboards lag their game count, rates were differenced, and negative rows were miscounted. Games are now found by their own numbers |
| Second review | One blocker: a count missing from the earlier snapshot was read as zero. Fixed; no stored row changed. The third review approved it |
| Full test suite | All pass but the known `test_line_logger` args2, which fails only in a worktree whose `data` is a link |
| Assignment difficulty on 2025-26 | No change: 0.000 [−0.002, +0.002] RMSE |

## Blockers and remaining risks

- Hustle has no second source, so its single games are placed by minutes only.
- The history depends on a public repository that could be rewritten. The built copy is stored locally.

## Next actions

- With the maintainer's approval, update the capture job's code so that it copies the shot report.
