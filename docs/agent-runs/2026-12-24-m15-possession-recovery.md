# Agent run: recover quarantined games (M15)

- **Date:** 2026-12-24
- **Status:** Completed for the builds; the issues stay open under their closure policy
- **Related issues:** #933, #935, #936, #941, #942
- **Branch:** `claude/issue-933-possession-recovery`

## Objective and authorized scope

Bring 2026-27, 2017-18 and the older seasons to the limits of ADR-0022 without weakening a check.

## Work completed

- `pilot_recovery.py`: repairs inputs of failed games and marks disputes unresolved. `pilot_v3_r5.py`: event source for seasons with V3 text only. `stats_mirror.py`: evidence tables from a pinned commit. `scripts/rotation_audit.py`: independent lineup check.
- Eleven rebuilt seasons, a formal audit of 2025-26, and a 2026-27 build through December 23.

## Key decisions and discoveries

See ADR-0124 and [the research note](../research/possession-recovery-m15.md).

- Rejected: accepting tied credit choices, dropping a second rebound at one clock (the box counts both), and reading a one-shot clear path as a flagrant (its point would leave the possession).
- `season_quality.py` refuses 2026-27, as the holdout guard should. That season was checked with `check_build` only.

## Verification performed

| Check | Actual result |
| --- | --- |
| Astra 6.3 review, four rounds | Changes needed three times, then approved with no open finding at `14ba8d0e` |
| `pilot check --recovery` | 27 of 27 for eleven seasons; 28 of 28 for 2026-27 |
| `season_quality.py --run-checks` | nine recovered seasons and 2025-26 meet; 1996-97 and 2002-03 miss on playoff games |
| `rotation_audit.py` | no player more than 5.6 s apart in any season |
| Default builds against main, 750 games | identical, before the last two review rounds, which changed only opt-in modules |
| Test suite | 4,853 passed, 3 skipped, 1 failed. The failure (`test_line_logger` installer) happens only where `data` is a symlink and passes on main |

## Blockers and remaining risks

2017-18 has room for ten more unresolved possessions before it misses the limit.

## Next actions

- Maintainer: approve moving the live season to `v3r5`. It needs a daily refresh of the evidence tables and a new runner pin.
- Rebuild the 2017-18 features and four-factor channels from the new build (#942).
