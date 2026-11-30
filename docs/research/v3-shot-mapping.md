# V3 shot mapping (#254)

**Status:** development result on exposed seasons. Nothing here changes a frozen protocol, module or verdict.
**Authority:** [ADR-0048](../DECISIONS.md) approves developing and validating this mapping. It does not approve using it.
**Evidence class:** Experimental for the validation results, Original for the mapping rule and the registered threshold. Claims are labelled **Documented** (stated by a source), **Inferred** (read from data, not confirmed by the provider), **Experimental** (measured here) or **Original** (a decision made here).

**Exposure.** Only the pinned Shufinskiy archives for 2023–24, 2024–25 and 2025–26 were read, from the local snapshot directories, after checking each digest and size against `pilot_sources`. No network request was made and no 2026–27 value was read.

## 1. The mapping (Original)

`src/bil/data/v3_shot_mapping.py`. The frozen adapter (`pilot_inputs.shot_rows`) reads `GAME_ID`, `TEAM_ID`, `GAME_EVENT_ID`, `LOC_X`, `LOC_Y` and `SHOT_DISTANCE`. Each comes from one V3 action in `nbastatsv3` archive form:

| shotdetail field | Rule |
| --- | --- |
| rows | V3 actions with `isFieldGoal` = 1 |
| `GAME_ID` | `gameId` zero-padded to ten digits (as `nba_game_id`) |
| `TEAM_ID` | `teamId` |
| `GAME_EVENT_ID` | `actionNumber` |
| `LOC_X`, `LOC_Y` | `xLegacy`, `yLegacy` unchanged |
| `SHOT_DISTANCE` | `isqrt(LOC_X² + LOC_Y²) // 10`, never V3 `shotDistance` |

`map_shots` returns the same nested shape as `shot_rows` (game, then team, then `(GAME_EVENT_ID, LOC_X, LOC_Y, SHOT_DISTANCE)` tuples). Malformed values and a repeated game and event raise `ValueError`, so no row is dropped or replaced silently. The placeholder test `is_sentinel` is a diagnostic and never filters a row.

Facts the rule rests on:

- **Distance rule (Inferred).** `SHOT_DISTANCE` equals the rule on all 700,078 `shotdetail` rows of the six archives. V3 `shotDistance` differs from `SHOT_DISTANCE` on 387,372 of 700,075 matched rows and is 0 on every placeholder row, so it is not used.
- **Shared action numbers (Experimental).** V3 blocks share the action number of the shot they block, so a join on game and `actionNumber` must use field goals only. The `v3_actions_with_this_number` entries in the counts show it.

## 2. Validation (Experimental)

`scripts/v3_shot_mapping_validate.py` maps each V3 archive and compares it with its `shotdetail` archive on game and event. The counts file is deterministic: two runs are byte identical. Its digest and location are in the [handoff](../agent-runs/2026-11-30-issue-254-v3-shots.md). It stays under the private `data/interim/`.

### Coverage

| Season | Type | V3 field goals | `shotdetail` rows | Matched | V3 only | Shot only |
| --- | --- | --- | --- | --- | --- | --- |
| 2023–24 | regular | 218,702 | 218,701 | 218,700 | 2 | 1 |
| 2023–24 | playoffs | 13,840 | 13,840 | 13,840 | 0 | 0 |
| 2024–25 | regular | 219,528 | 219,527 | 219,527 | 1 | 0 |
| 2024–25 | playoffs | 14,377 | 14,377 | 14,377 | 0 | 0 |
| 2025–26 | regular | 219,159 | 219,160 | 219,158 | 1 | 2 |
| 2025–26 | playoffs | 14,473 | 14,473 | 14,473 | 0 | 0 |
| **Total** | | 700,079 | 700,078 | 700,075 | 4 | 3 |

No key repeats on either side. The 2025–26 regular season reproduces #214: 219,158 matched, with 9 `LOC_X` and 10 `LOC_Y` differences.

### Field disagreements on matched rows

| Season | Type | `TEAM_ID` | `LOC_X` | `LOC_Y` | `SHOT_DISTANCE` | Any field |
| --- | --- | --- | --- | --- | --- | --- |
| 2023–24 | regular | 0 | 12 | 12 | 9 | 12 |
| 2023–24 | playoffs | 0 | 0 | 0 | 0 | 0 |
| 2024–25 | regular | 0 | 4 | 4 | 3 | 4 |
| 2024–25 | playoffs | 0 | 0 | 0 | 0 | 0 |
| 2025–26 | regular | 0 | 9 | 10 | 8 | 10 |
| 2025–26 | playoffs | 0 | 0 | 0 | 0 | 0 |
| **Total** | | **0** | **25** | **26** | **20** | **26** |

**700,049 of 700,075 matched rows (99.9963%) agree on every field.** Games whose per-team shot lists match exactly as sorted lists: 3,910 of 3,941. The other 31 hold a disagreement or an unmatched shot. Every playoff row agrees. `TEAM_ID` never differs.

### Unmatched rows (Experimental; the reading is Inferred)

| Side | Game, event | What the other source holds |
| --- | --- | --- |
| V3 only | 0022300078, 715 | A missed 2-foot putback layup. V3 also has a block row with the same action number. |
| V3 only | 0022300465, 499 | A missed 2-foot driving layup, again with a block row. |
| V3 only | 0022400217, 675 | A missed 1-foot driving layup. |
| V3 only | 0022500193, 625 | A missed 43-foot three. |
| Shot only | 0022300091, 351 | No V3 action with that number. |
| Shot only | 0022500792, 403 | No V3 action with that number. |
| Shot only | 0022500149, 356 | A V3 `Heave` action (`NETS Heave`) with `isFieldGoal` 0. |

Root causes: the four V3-only rows are shots absent from `shotdetail`, and the two shot-only rows with no V3 action are events absent from V3. Neither archive says why. The Heave is a team heave that V3 records as a non-field-goal action and `shotdetail` records as a missed shot. The rule keeps `isFieldGoal` = 1, so it omits it. The #191 heave handling is a separate frozen path and is untouched.

### Coordinate disagreements: 26 rows

Every disagreement falls in one of three groups. No row differs because of the mapping, which copies V3 values unchanged.

| Group | Rows | Root cause |
| --- | --- | --- |
| **V3 holds the placeholder** | 18 (2023–24: 8, 2024–25: 3, 2025–26: 7) | V3 writes `(±223, 2)` and `shotDistance` 0 for a shot with no tracked location, while `shotdetail` holds a real coordinate: `x` of ±195 to ±219, `y` within 131 of 2. |
| **`shotdetail` holds the placeholder** | 2 (0022300359/515, 0022400732/100) | The reverse: `shotdetail` has `(±223, 2)` and V3 has a real location. |
| **Both located, values differ** | 6 | The two feeds give different measurements for one shot. |

**The placeholder is a shared upstream default (Inferred).** `(±223, 2)` appears on 517 matched V3 rows. On 499 of those `shotdetail` has the identical pair. It appears on 501 `shotdetail` rows. The two products use the same default and differ on 20 rows.

**Effect of the placeholder on the adapter (Experimental).** The derived `SHOT_DISTANCE` of `(±223, 2)` is 22 feet, so the placeholder reads as a corner three. Against the 20 real values it differs by at most 1 foot in distance (for example 22 against 21, or 22 against 23). `LOC_X` moves by 4 to 28 tenths of a foot and `LOC_Y` by up to 131.

**The six rows where both are located (Experimental).** None has a placeholder. They lie in six different games.

| Game, event | V3 `(x, y, dist)` | `shotdetail` | Distance gap (feet) |
| --- | --- | --- | --- |
| 0022300326, 451 | (-36, 35, 5) | (10, 25, 2) | 3 |
| 0022300356, 612 | (-191, 141, 23) | (-160, 180, 24) | 1 |
| 0022300465, 474 | (218, 368, 42) | (-192, 435, 47) | 5 |
| 0022500209, 515 | (-4, 376, 37) | (-4, 470, 47) | 10 |
| 0022500806, 549 | (-160, 180, 24) | (-175, 159, 23) | 1 |
| 0022501006, 524 | (-21, 747, 74) | (-17, 734, 73) | 1 |

Each pair is a separate measurement of one shot. Nothing in the archives says which is correct or when each was captured, so no per-row cause can be proven (Inferred: independently maintained location values, possibly captured or corrected at different times). The play descriptions state a distance (for example `38'`, `75'`), and V3 `shotDistance` matches the description on all six, but both are V3's own values, so they do not settle which coordinate is right. Distance gaps above 1 foot occur on three of the six rows (3, 5 and 10 feet).

**Falsification test, as the issue states it.** The clause rejects a mapping if disagreements on used fields cannot be explained. Twenty of 26 are explained by the placeholder. The remaining six, 0.00086% of matched rows, are a source-level difference that no mapping rule can resolve, since neither side is ground truth. They are reported here as unresolved at row level, so the maintainer can decide whether that meets the clause. The mapping is not shown to be wrong on any row.

## 3. Registered acceptance threshold for an unexamined season (Original)

Seasons 2023–24 to 2025–26 are fully examined above, so no threshold is needed for them. Any other season, meaning an earlier one or 2026–27, has not been examined. For each such season the check is run once per season type against the pinned `nbastatsv3` and `shotdetail` archives of that season type, using `scripts/v3_shot_mapping_validate.py` at a recorded commit. A season type passes only if all of these hold:

1. **Key coverage.** Matched rows are at least 99.95% of `shotdetail` rows and at least 99.95% of V3 field goals. The exposed worst case is 99.9991%.
2. **Field agreement.** Matched rows differing in any of the four compared fields are at most 0.05%. The exposed worst case is 0.0055%.
3. **Team and rule.** `TEAM_ID` never differs on a matched row, and the distance rule holds on 100% of that season type's `shotdetail` rows.
4. **No repeats.** No game and event repeats in either archive.
5. **No concentrated failure.** No game has more than 5 unmatched or disagreeing shots. The exposed worst case is 2.
6. **Accounting.** Every unmatched row and every disagreement is listed with its group, as in §2.

The limits sit 9 to 55 times above the exposed worst cases. That leaves room for the observed placeholder behavior and fails a systematic change in coordinates or event numbering. A failed condition stops adoption for that season until a root cause is shown. It does not permit changing the rule or the limits afterward. Reading a 2026–27 file for this check needs its own registration under ADR-0048's exposure rules, and this document grants none.

## 4. Fitness to replace `shotdetail` in a future registration (Original, judgment)

**Fit as a candidate input, with conditions.** On exposed data the mapping reproduces the six fields on 99.9963% of matched rows and matches 99.9994% of rows by key. Every disagreement is accounted for at the source level. Differences from the archive are small and rare, and the one systematic cause, the placeholder, moves derived distance by at most a foot.

It is not equal to `shotdetail`, and it is not yet shown harmless to a build:

- **No build equivalence run.** This study compares inputs. It did not rebuild any game with the mapped input, so the effect of the 26 coordinate differences and 7 unmatched shots on pilot outputs is unmeasured. A registration must include that equivalence test on exposed games before it relies on the mapping. [Feasibility §2.1 (b)](direct-capture-feasibility.md) already requires a registered non-frozen entry point.
- **Frozen path unchanged.** The revision-4 protocol and `pilot_sources.load_snapshot` require the pinned `shotdetail` archive. The mapping can serve only a separately registered path.
- **List order.** Whether `pbpstats` depends on shot-list order is untested. The mapped lists keep V3 order, and equality was checked on sorted lists.
- **Unmatched shots.** Seven shots differ in presence. The mapping would add four shots that `shotdetail` lacks and omit three that it has, one of them a team heave.

## 5. Limits

- Three seasons from one provider's archives, sharing one lineage. They show agreement between two products, not the accuracy of either.
- The placeholder rule `(±223, 2)` is read from data (Inferred) and is a diagnostic only.
- A native V3 capture could differ from the Shufinskiy `nbastatsv3` archive. The #214 rehearsal found archive rows identical to native bytes on 1,608 rows of three games, which is not a shot-level test of this mapping.
