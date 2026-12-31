# Agent run: a closer daily EPM replica

- **Date:** 2026-12-30
- **Status:** Completed; #1047 stays open
- **Related issues:** #1047
- **Branch:** `claude/issue-1047-closer`

## Objective and authorized scope

The maintainer asked to close the replica's remaining gap to the EPM exports further. ADR-0149 applies unchanged.

## Work completed

- `scripts/m15_epm_daily.py`: richer skills, points and true shooting read off the other skills, a wide prior next to the listed one.
- `scripts/m15_epm_daily_wide.py` (new): every count at three memories, and the company a player kept.
- `src/bil/models/epm_daily.py`: normal equations that add up, so that players can be left out cheaply; one penalty per input.
- [Report](../research/m15-epm-daily-replica.md) updated.

## Result

2026–27: total r 0.993 (0.991 before), SD 0.36 (0.40), 90% of regulars within half a point (83%). Not exact. Changes between listings are about as close as before.

## Key decisions and discoveries

- Regression settings were confirmed: half-life 190, summer 66.5, playoffs weight 1. Pulls are now 4700 and 5000.
- A wide ridge matched any selected list. Trees, extra memories, and skills frozen at the team's last game gave nothing.
- 2026–27 was scored twice; the penalties tuned in between used 2019–26 only. The report gives both numbers.

## Verification performed

| Check | Actual result |
| --- | --- |
| ruff, ruff format, mypy `src` | Pass |
| pytest, whole suite in four parts | 5,719 passed, 6 skipped |
| Independent review, Gemini 4 Neon (medium) | Two rounds. First: two blockers (this season's tracking missing from the wide part; league rate subtracted twice), fixed. Second: no blockers, "merge" |
| Exports rated | 1,699 of 1,702 dates; the last three need games after December 26 |

## Blockers and remaining risks

See "What is left" in the report. Skill weights and opponents' ratings saw all players of 2019–26.

## Next actions

- Possible leads: defense of players with few minutes, 2P% and usage skills, play-in and cup final possessions.
- Use in a game model still needs a decision by the maintainer (ADR-0149).
