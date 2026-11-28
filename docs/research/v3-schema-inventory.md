# V3 and liveData schema inventory

[#191](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/191), [#133](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/133), 2026-11-28. This is API schema discovery, kept separate from reconstruction validation as the maintainer directed on 2026-11-28. It reports vocabulary and field presence only. It rebuilds no game and reads no box score, reconstruction output, model output or EPM. Development evidence (Documented counts, Inferred readings).

## Method and exposure record

- **Script.** `scripts/v3_schema_inventory.py OUT.json ARCHIVE...` reports:
  - each archive's columns;
  - every `(actionType, subType)` pair, with row, primary-row and game counts;
  - for V3, the frozen revision-2 coding of each primary pair (`v3-live-events-2`): exact, rule, shot fallback, description fallback or unmapped;
  - per action type, the share of rows whose fields are filled. Empty, `0`, `NA` and `[]` count as unfilled.
  - for V3, the number of action-number groups with no typed row, which `rebuild_game` rejects. This field was added after review, so inventory v1 predates it.
- **Inputs.** There are 62 pinned shufinskiy archives (revision `46488f0`), one copy per file name from the existing private snapshots:
  - V3 `nbastatsv3[_po]_YYYY` for 2001–02 through 2025–26 (50 files);
  - liveData `cdnnba[_po]_YYYY` for 2020–21 through 2025–26 (12 files).

  Each archive's SHA-256 is recorded in the private output `data/interim/schema-inventory/inventory-v1.json` (SHA-256 `714c7fd3c8bbe180c9f4beb5be110698f88ef7b07643fc30d5251958b7986ce0`).
- **Exposure.** Every season inventoried was already used by earlier private builds or audits, as the snapshot names show (#25, #52, #90, #96–#98, #105, #111, #133 r3, batch 4). Vocabulary counts and field fill for 2001–2026 are now exposed as well. No 2026–27 data was captured or read. That season stays the unexposed cohort for semantic and reconstruction validation of revision 4.

## Schema changes

| Feed | Seasons | Change |
| --- | --- | --- |
| V3 | 2001–02 to 2023–24 | Same 23 columns throughout. Actor columns are `personId`, `teamId`, `playerName` and `playerNameI`; text is `description`. **No secondary-player ID columns in any season** |
| V3 | 2024–25 on | `shotValue` added |
| liveData | 2020–21, 2021–22 | 55 columns |
| liveData | 2022–23 | 59 columns: adds `area`, `areaDetail`, `isTargetScoreLastPeriod`, `jerseyNumber` and `shortFormattedClock`, and drops `value` |
| liveData | 2023–24 on | 57 columns: `jerseyNumber` and `shortFormattedClock` dropped again |

**Actor fields.** liveData carries `assistPersonId`, `blockPersonId`, `stealPersonId`, `foulDrawnPersonId`, the three jump-ball person IDs, `personIdsFilter`, `possession` and `shotActionNumber`. V3 has none of these. Its steals and blocks are separate rows with an empty `actionType` that share the turnover's or the shot's action number and carry the actor's `personId`. Assisters, players who drew fouls and jump-ball participants appear only in `description`.

| 2023–24 liveData action | Secondary field fill |
| --- | --- |
| 2pt / 3pt | `assistPersonId` 29.4% / 30.9% (assisted makes), `blockPersonId` 9.0% / 0.9% |
| turnover | `stealPersonId` 54.9% |
| foul | `foulDrawnPersonId` 96.5% |
| jumpball | won and lost 100%, recovered 96.1% |

## Coverage gap: 2025–26 playoff liveData (Documented from upstream history)

- **Coverage.** `cdnnba_po_2025` holds 60 games. All 25 playoff games played from 2026-05-10 to 2026-06-13 are missing: part of round 2, both conference finals and the Finals. These are the r3 result's 25 `v3_livedata_missing` quarantines.
- **Upstream history.** shufinskiy added `cdnnba_po_2025` in `2a203a0` (2026-05-10), which the commit message describes as games to 2026-05-09. The later "full PO 2025/26" commit `e829d46` (2026-07-17) refreshed `nbastatsv3_po_2025`, matchups and shot detail, but not liveData. `46488f0` is the latest revision, so no newer copy exists there.
- **Other archives.** Bill Mill's `game_events` is built from `playbyplayv3`, the same lineage as V3, and has no liveData fields. No other free archive of these games' liveData was found.
- **The arithmetic.** Fixing the heave mapping alone could restore at most 32 + 28 = 60 of 85 playoff games (70.6%), below R2's 97%.

## Vocabulary gaps under the frozen revision-2 coding

These are primary pairs coded `unmapped`, so each one quarantines its game. Primary rows add the regular-season and playoff files together. Max games is the largest number of games affected in any one file.

| Pair | Seasons | Primary rows | Max games |
| --- | --- | ---: | ---: |
| `Timeout` / `Short` | 2001–2016 | 43,726 | 1,150 |
| `Timeout` / `Official` | 2001–2016 | 35,057 | 1,146 |
| `Foul` / `Shooting Block` | 2010–2017 | 7,049 | 648 |
| `Foul` / `Personal Block` | 2010–2017 | 5,642 | 492 |
| `Heave` / `Team Field Goal Attempt` | 2025 | 1,146 | 777 |
| `Ejection` / `Second Technical` | 2001–2016 | 743 | 69 |
| `Foul` / `Inbound` | 2001–2017 | 737 | 67 |
| `Timeout` / `Official TV` | 2001–2002 | 645 | 126 |
| `Free Throw` / `Free Throw Clear Path` | 2001–2005 | 374 | 77 |
| `Ejection` / `First Flagrant Type 2` | 2001–2016 | 189 | 17 |
| Nine rarer pairs, including `Foul` / `Bench` in 2023–25 | various | ≤69 each | ≤7 |

- **Fully mapped seasons.** 2018–19 through 2022–23 have no unmapped primary pairs. 2023–24 has 1 and 2024–25 has 4 (`Foul` / `Bench`, `Foul` / empty). This matches the revision-2 development window.
- **2017–18.** It has only the block and inbound fouls: 1,214 regular and 90 playoff primary rows. That accounts for the 642 games #163's run lost.
- **Before 2017.** Timeout and ejection subtypes are also unmapped, in nearly every game.
- **Heave rows (2025–26).** All 1,094 regular-season heave rows have no person or team ID, no shot result, no score change and a clock of at most 2 s. The rule is Documented: from 2025–26, a shot taken in the final 3 s of quarters 1–3, from at least 36 ft, on a play that starts in the backcourt, is a team attempt and not an individual one ([NBA.com / AP, 2025-09-12](https://www.nba.com/news/nbas-heave-rule-will-allow-deep-end-of-quarter-shots-without-hurting-shooting-percentages)). The article does not say how a made heave is recorded.

## Implications for revision 4 (Inferred; nothing is frozen here)

- **Heave mapping.** A missed heave with no actor, no score and a period-ending clock looks like a team field-goal attempt that changes neither score nor offense. Development checks must show:
  - whether a rebound row follows;
  - how a made heave appears;
  - that box possessions and team FGA reconcile on 2025–26, which is now development evidence only.
- **Dropping the liveData dependency.** The only liveData-only inputs are secondary players. A V3-native resolver could take steals and blocks from their own V3 rows by ID, and assisters, fouled players and jump-ball players from descriptions matched to the game's own V3 actors. That could be compared event by event with liveData on 2020–25 development seasons, before any registration.
  - **If it reaches liveData-level agreement, it removes:**
    - the 25-game playoff gap;
    - the V2 dependency of `v3v2` before 2020;
    - a source of shared lineage with the corroborators.
  - **It must keep** every hard reconciliation check and quarantine any name it cannot resolve uniquely.
- **Pre-2020 vocabulary.** Coding the timeout, ejection, block-foul and clear-path pairs needs Documented V2 codes. Each class changes free-throw or possession handling, so none may fall back silently.
- **Validation cohort.** 2026–27, after capture, stays reserved for the registered semantic and reconstruction test.
