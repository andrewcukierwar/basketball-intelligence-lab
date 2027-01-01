# Agent run: the daily EPM replica, fourth version

- **Date:** 2027-01-01
- **Status:** Completed; #1047 stays open
- **Related issues:** #1047
- **Branch:** `claude/issue-1047-early-seasons`

## Objective and authorized scope

The maintainer asked whether the backfilled exports (1997–98 on) bring the replica closer to EPM. ADR-0149 applies, amended so that the oldest seasons may guide the possession regression.

## Work completed

- `scripts/m15_epm_daily_extra.py`: each possession goes to the five on the floor when it was decided; and-ones count as EPM counts them.
- `src/bil/models/epm_daily.py`: the penalty is a share of all possessions in the fit; no late-margin term.
- `scripts/m15_epm_daily.py`: half-life 220 days, no summer rule.
- [Report](../research/m15-epm-daily-replica.md) and ADR-0149 updated.

## Result

| Total rating | Before | After |
| --- | --- | --- |
| 2017–26, players left out, miss in the last round | 0.321 | 0.304 |
| 2026–27, miss | 0.351 | 0.336 |
| 2026–27, r | 0.9937 | 0.9941 |
| 2026–27, regulars within half a point | 89% | 91% |

Closer, not exact. Experimental.

## Key decisions and discoveries

- The third version set the old seasons aside because they did not help as teachers. That missed their use: their simpler prior shows how the regression counts.
- 2026–27 was scored once for this version, five times in all, and chose nothing.
- Rebuilding this season's possessions from SportsDataverse plays was worse than the live ledgers, so the ledgers stay.

## Verification performed

| Check | Actual result |
| --- | --- |
| ruff, ruff format, mypy `src` | Pass |
| pytest, whole suite in four parts | 5,735 passed, 6 skipped. One APEX test failed on the way: it ran the trial freeze by the real clock, which refuses since the first tip-off of January 1. The test now sets its own time; the trial code is untouched |
| Independent review, Gemini 4 Neon (medium) | No blockers. A guard for an empty fit was added after the build; it changes no result |
| Full build from the committed code | Season panels built twice, identical; everything else built once in a new folder |

## Blockers and remaining risks

- The and-one rule for 2006–07 to 2016–17 is assumed.
- This season only: a missed last free throw after a substitution goes to the five at the free throw, not at the foul (review). Rare; not fixed.
- See "What is left" in the report.

## Next actions

- Open lead: EPM's inputs beyond its displayed skills, above all on defense.
- Use in a game model still needs a decision by the maintainer (ADR-0149).
