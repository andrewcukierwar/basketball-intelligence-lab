# Agent run: V3-native secondary players and 2025–26 heave mapping (development)

- **Date:** 2026-11-28
- **Status:** Completed (development); revision 4 registration awaits maintainer decisions
- **Related issues:** #191, #133, #163, #165, #169, #171
- **Branch / commit / PR:** [#198](https://github.com/andrewcukierwar/basketball-intelligence-lab/pull/198) (merged as `404d9aa`); [#199](https://github.com/andrewcukierwar/basketball-intelligence-lab/pull/199) (`claude/issue-191-heave`)

## Objective and authorized scope

The maintainer's 2026-11-28 direction had three parts:

- Separate schema discovery from reconstruction validation.
- Find out whether V3-only reconstruction can remove the liveData dependency, which also covers the 25 late 2025–26 playoff games that have no liveData.
- Develop the heave mapping on 2025–26, which is exposed, without weakening hard gates and without consuming 2026–27.

## Work completed

- **#198: `v3native` (`v3-native-1`).**
  - Builds liveData-shaped secondary-player actions from V3 text and resolves them against the game's box roster:
    - substitutes;
    - jump-ball players;
    - double-foul pairs;
    - assisters.
  - Feeds them to the unchanged `rebuild_game`.
  - Reads neither V2 nor liveData.
  - Fails closed everywhere except the assister (rule D1).
  - Report: [v3-native-slots-development.md](../research/v3-native-slots-development.md).
- **#199: `v3heave` and `v3heavefb` (`v3-heave-1`).**
  - `v3heave` turns each 2025–26 team heave into a team missed shot.
  - `v3heavefb` adds the `v3native` per-game fallback for games without liveData.
  - The normalizer and `pilot check` shooter gates are relaxed only for these sources. The check verifies each exempted row against the pinned V3 archive.
  - Report: [v3-heave-development.md](../research/v3-heave-development.md).
- **Tracker.**
  - Reopened #169 and #171. Each was closed as completed one second after a comment saying it stays in progress.
  - Set #191 to in progress.

## Key decisions and discoveries

- **`v3native` is exact but incomplete.**
  - Event, possession and stint tables are identical to the liveData builds on every shared accepted game: 1,099 in 2023–24 and 1,092 in 2024–25.
  - Coverage is only about 84%. Blank jump balls and same-team bare surnames quarantine.
  - So it is a per-game fallback, not a replacement.
- **Rule D2 rejected.** Leaving blank jump balls empty changed possessions.
- **Heaves.** V3 names the heaving team only by nickname. It resolves for 1,145 of 1,146 heaves through the game's own team-actor rows.
- **2025–26 coverage.** `v3heavefb` reaches 99.1% regular season and 95.3% playoffs (81/85). The playoff figure still fails the 97% per-season-type limit, which was not changed.
- **New subtype.** The development surfaced `('Foul', 'Bench')`, which the heave quarantine had hidden.

## Verification performed

| Check | Actual result |
| --- | --- |
| `pytest -q`, ruff, ruff format, mypy (strict) | Pass: 572 passed, 3 skipped |
| `v3native` vs liveData builds, 2023–24 and 2024–25 | Identical on 1,099/1,099 and 1,092/1,092 shared accepted games |
| `v3heave` vs r3 on the 480 r3-accepted games | Identical event, actor, possession and stint tables |
| `v3heavefb` vs `v3heave` on 1,278 games | Identical |
| `pilot check` on the `v3heavefb` 2025–26 build | 27 of 27 |
| r3 verdict script on the `v3heavefb` build | R1, R3–R7 pass; R2 and R8 fail on playoff coverage only |
| Independent review of #198 | Haiku subagent: 3 blockers, fixed, then a focused re-review passed |
| Independent review of #199 | Sonnet subagent (medium): no blockers; nits fixed (whitespace in the check, error text, a SQL test) |
| CI | Green on #198. See #199 |

All development outputs are in the session scratchpad, not `data/`. Each build used the placeholder commit (40 zeros).

## Blockers and remaining risks

- **Playoff coverage.** Under the current limits, 2025–26 playoffs fail R2 and R8 in every variant. A registered revision 4 could fail the same way on a cohort with a few playoff games lacking liveData.
- **2025–26 is exposed.** All results here are development evidence. Nothing is adopted.

## Next actions

- **Maintainer decisions** for a revision-4 registration:
  - the source: `v3heave` or `v3heavefb`;
  - the unexposed cohort, for example 2026–27 after capture;
  - whether `('Foul', 'Bench')` is classified before freezing.
- **#168 and #169.** #169 slice 2 and #162 still wait on #168's final receipts from Codex.
- **#171.** The final audit runs after the promoted workstreams land.
