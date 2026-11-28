# 2025–26 team heaves: development results

[#191](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/191), [#133](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/133), 2026-11-28.

This is development evidence on 2025–26, which is exposed and therefore development-only (ADR-0044; [revision-3 result](v3-event-path-r3-result.md)). It registers nothing. No 2026–27 data was read. The frozen revision-3 verdict (FAIL on R2) and its outputs are unchanged.

## The heave action (Documented from the 2025–26 V3 archives)

- **The rule.** From 2025–26 a missed heave is a team field goal attempt (NBA.com/AP, 2025-09-12): a shot in the last 3 s of a quarter, from 36 ft or more, on a play that starts in the backcourt. A made heave stays a player's field goal.
- **How V3 records it.** V3 writes 1,146 such rows (regular season and playoffs) as `('Heave', 'Team Field Goal Attempt')`. They have no `personId`, `teamId`, result or score. The team appears only in the description, as in `ROCKETS Heave`. liveData mirrors each row as `heave` with no person.
- **The team.**
  - The nickname resolves to exactly one team through that team's own team-actor rows in the same game, such as `Rockets Rebound`. This works for 1,145 of the 1,146 rows.
  - One row's description is `Team Field Goal Attempt`, with no team.
- **What follows.**
  - A team rebound, credited to the heaving team 1,135 times and to the other team 10 times.
  - Sometimes a block row comes first.

## Mapping (Original; `--event-source v3heave`, `v3-heave-1`)

- **The rewrite.** `bil.data.pilot_v3_heave` rewrites each heave, before the frozen `rebuild_game`, as a missed shot by the team.
  - It uses the V2 form for team actors: PERSON1TYPE 2 or 3, and PLAYER1_ID set to the team.
  - The team must resolve as above. Otherwise the game quarantines (`v3_heave_unresolved`).
- **No shooter on court.** A team attempt has no player to place on court. Two hard gates exempt it, and only builds whose source carries `v3-heave-1` apply the exemption, so every other source keeps its checks unchanged:
  - **The normalizer.** `shooter_outside_lineup` skips a missed shot whose actor is a team.
  - **The independent check.** `shooters_on_court` exempts such a row only when the pinned V3 archive records that event as a team heave. A new check, `team_attempts_are_v3_heaves`, counts team-actor shots it does not. On the build below, it exempted all 1,121 accepted heaves, and 0 rows failed it.
- **Fallback (`v3heavefb`).** This source adds the per-game fallback from [V3-native slots](v3-native-slots-development.md). A game without liveData takes its secondary players from its V3 text instead of quarantining, and carries the `no_livedata` stratum.

## Results on 2025–26 (Experimental; default flags as in revision 3, scratch outputs)

| | r3 (registered) | `v3heave` | `v3heavefb` |
| --- | --- | --- | --- |
| Regular season accepted | 448 / 1,230 | 1,219 / 1,230 (99.1%) | 1,219 / 1,230 (99.1%) |
| Playoffs accepted | 32 / 85 | 59 / 85 (69.4%) | 81 / 85 (95.3%) |
| `check` invariants | — | 27 of 27 | 27 of 27 |
| R3 control conflicts | — | 1 | 1 |
| R5 agreement with Bill Mill rotations | 99.9988% | 99.995% | 99.995% |
| R6 ownership and lineups against Bentes | 99.996% / 99.999% | 99.996% / 99.9996% | 99.996% / 99.9996% |
| R7 possessions per game; single-lineup share | 197.9; 86.3% | 198.9; 86.4% | 198.9; 86.3% |
| r3 verdict script | FAIL | FAIL: R2 and R8 | FAIL: R2 and R8, playoffs only |

- **No change to games without heaves.** The 480 games revision 3 accepted have identical event, actor, possession and stint tables under `v3heave`. The 1,278 games `v3heave` accepts are identical again under `v3heavefb`.
- **Ownership.**
  - 1,120 of the 1,121 accepted heaves lie in a possession that the heaving team owns.
  - The exception, game 0022500587, follows a Brooklyn offensive rebound with no recorded change of possession before New Orleans heaves. That is an upstream gap.
  - The #138 control check counts it (R3), and a build with `--control-ownership` would leave that possession unresolved.
- **Heave possessions.** End-of-period heave possessions are mostly `excluded` by the existing short-possession rule. Excluded possessions run at about 2.18 per game, as in 2023–25.
- **Remaining quarantines.** All fail closed.
  - **Regular season (11).**
    - Parser errors: 4.
    - Plus-minus mismatches: 2.
    - One each:
      - invalid lineup;
      - box-final mismatch;
      - unpaired substitution;
      - heave with no team;
      - `('Foul', 'Bench')`, a new subtype that the heave quarantine had hidden.
  - **Playoffs (4).** One unsupported reorder, and three games without liveData whose V3 jump ball is blank.

## Reading (Inferred)

- **What the mapping fixes.** It removes the cause of the revision-3 failure, with every hard gate kept. Regular-season coverage passes 97% easily.
- **Playoffs.** Even with the fallback, 95.3% fails the 97% per-season-type limit, because 4 of 85 games quarantine. Lowering that limit is not proposed.
- **Revision 4 as a whole.** If revision 4 uses `v3heavefb`, playoff coverage depends on how many playoff games lack liveData and have blank jump balls. 2025–26 cannot test that further without tuning on it.
- **Registering revision 4.**
  - Revision 4 would register `v3heave` or `v3heavefb` on an unexposed cohort, for example 2026–27 games after capture. The choice and the cohort are maintainer decisions.
  - The adapter must stay frozen from that registration commit.
  - The development shows the `('Foul', 'Bench')` subtype exists. Classifying it before registration would be development on 2025–26, which is allowed. Classifying it after registration would be a deviation.

## Reproduce (private data)

```sh
.venv/bin/python -m bil.data.pilot build data/raw/2025-26/issue-133-r3-v1 OUT \
  --code-commit <commit> --event-source v3heavefb --conditional-v3
.venv/bin/python -m bil.data.pilot check OUT data/raw/2025-26/issue-133-r3-v1 --conditional-v3
```

Then run `rapm_rows`, `scripts/season_quality.py`, `scripts/v3_semantic_flopping.py`, `scripts/v3_corroboration.py` and `scripts/v3_r3_verdict.py` as in revision 3 §4, runs 4–8, into new scratch directories.
