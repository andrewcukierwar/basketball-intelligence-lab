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

- **Distance rule (Inferred).** `SHOT_DISTANCE` equals the rule on all 700,078 `shotdetail` rows of the six archives. V3 `shotDistance` differs from `SHOT_DISTANCE` on 369,714 of 700,075 matched rows (the sum of `v3_shot_distance_field_differs_from_shotdetail` in the counts), and is 0 on the 18 differing rows where V3 holds the placeholder, so it is not used. The adapter's file value is not read by pbpstats at all (§2, impact).
- **Shared action numbers (Experimental).** V3 blocks share the action number of the shot they block, so a join on game and `actionNumber` must use field goals only. The `v3_actions_with_this_number` entries in the counts show it.

## 2. Validation (Experimental)

`scripts/v3_shot_mapping_validate.py` maps each V3 archive and compares it with its `shotdetail` archive on game and event. The counts file records the code commit and a mechanical threshold verdict per season type, and is byte identical across runs at one commit. Its digest and location are in the [handoff](../agent-runs/2026-11-30-issue-254-v3-shots.md). It stays under the private `data/interim/`.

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

**Effect of the placeholder (Experimental).** The derived `SHOT_DISTANCE` of `(±223, 2)` is 22 feet. Against the 20 rows with a real value in the other source it differs by at most 1 foot in the file's distance. That bound is on the `SHOT_DISTANCE` column only, which pbpstats does not read. What pbpstats reads is `LOC_X` and `LOC_Y`, and the effects on those are in the impact section below. `LOC_X` moves by 4 to 28 tenths of a foot and `LOC_Y` by up to 131.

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

### Impact on the build (code read; Inferred pending a build-equivalence run)

- **What pbpstats reads.** `StatsNbaEnhancedPbpLoader._add_shot_x_y_coords` (`stats_nba/enhanced_pbp/loader.py`) builds a dict keyed by `game_event_id` holding only `loc_x` and `loc_y`, and copies them onto each `FieldGoal`. `SHOT_DISTANCE` and `TEAM_ID` are not used, except that a team with no shot list raises `missing_shot_chart`. The dict is keyed by event, so the order of the shot list is irrelevant.
- **What the coordinates feed.** `FieldGoal.distance` (hypot of the coordinates over 10), `shot_type`, `is_corner_3` (a three with `locY <= 87`), `is_heave` (distance over 40 ft and under 2 s left), `event_stats`, and through `shot_type` the rebound `event_stats` and `Possession.possession_start_type`.
- **What this repository reads.** A search of `src/bil` and `scripts` for `locX`, `locY`, `shot_type`, `is_corner_3`, `is_heave`, `event_stats`, `start_type` and `.distance` finds no read of any of them. `pilot_parser` uses the possession loader's events, `count_as_possession` and the offense team, none of which depends on the location. So the differences probably do not change build outputs. This is a code reading and is untested.
- **Real effects of the 26 differences on pbpstats fields (Experimental, from the counts).** A bound of one foot holds for the file's `SHOT_DISTANCE` column only, not for these fields.
  - **Corner three against arc three:** 0022300362/654 (V3 placeholder gives Corner3, `shotdetail` gives Arc3, y 2 against 115) and 0022501142/71 (y 2 against 133).
  - **At-rim against short mid-range:** 0022300326/451 (V3 gives ShortMidRange at 5.0 ft, `shotdetail` gives AtRim at 2.7 ft).
  - **Heave distance cutoff:** 0022500209/515 (V3 37.6 ft, `shotdetail` 47.0 ft). It crosses the 40 ft cutoff, and `is_heave` also needs under 2 s left, which is not tested here.
  - The other 22 rows keep the same shot type and the same side of the cutoffs. Placeholder rows that are corner threes in both sources stay corner threes (`locY` under 87 in both).
  - 0022300465/474 flips `LOC_X` from 218 to -192 (`x` changes sign, and `y` is 368 against 435). It leaves the shot type unchanged and moves the distance from 42.8 to 47.5 ft.

**Falsification test, as the issue states it.** The clause rejects a mapping if disagreements on used fields cannot be explained. `LOC_X` and `LOC_Y` are used fields. Twenty of the 26 disagreements are explained by the placeholder. Six are not, and they are 0.00086% of matched rows. **The clause is met as written, so the mapping is not adopted unless the maintainer rules otherwise.** The mapping copies V3's value on each of them, so it is not shown to be wrong, but the clause asks only whether the disagreement is explained.

## 3. Registered acceptance threshold for an unexamined season (Original)

Seasons 2023–24 to 2025–26 are examined above. Any other season, meaning an earlier one or 2026–27, is not. For each such season the check is run once per season type against that season type's pinned `nbastatsv3` and `shotdetail` archives, with `scripts/v3_shot_mapping_validate.py` at a recorded commit. `check_threshold()` computes the verdict mechanically and writes it into the counts under `threshold`. All six conditions must hold:

1. **Key coverage.** Matched rows are at least 99.95% of `shotdetail` rows and at least 99.95% of V3 field goals. Exposed worst case: 99.9991%.
2. **Field agreement.** Matched rows differing in any compared field are at most 0.05%. Exposed worst case: 0.0055%.
3. **Team and rule.** `TEAM_ID` never differs on a matched row, and the distance rule holds on every `shotdetail` row of the season type.
4. **No repeated shot keys.** No game and event repeats in `shotdetail`. A repeat in the V3 archive aborts the run with an error, which counts as a failure.
5. **No concentrated failure.** No game has more than 5 unmatched or disagreeing shots. Exposed worst case: 2, so the limit is 2.5 times it.
6. **No unexplained disagreement.** No matched row has both sources located and different coordinates, because that group has no mechanical explanation and meets the falsification clause. The allowance is zero.

Conditions 1 and 2 have 9 to 55 times headroom over the exposed worst cases. Condition 5 has 2.5 times, and condition 6 has none, by design.

**Failure is final.** A season type that fails any condition is not adopted. Changing the rule, the limits or the data afterward, or adopting despite the failure, needs a new registration or an explicit maintainer ruling recorded as an ADR. A failure is never cured by writing a root cause. Listing every unmatched row and disagreement with its group is a reporting requirement (the counts do it), not a condition.

**Applied to the exposed data (Experimental).** Both playoff seasons pass, and 2024–25 regular passes. 2023–24 regular and 2025–26 regular fail condition 6 only, with 3 and 3 both-located rows. So the rule as registered would not adopt the mapping on the seasons it was developed on, which is consistent with the falsification finding above. Reading a 2026–27 file for this check needs its own registration, and this document grants none. ADR-0048 states that agents request no NBA host and that exposure overlapping Stage R must be accounted for before any value is read.

## 4. Fitness to replace `shotdetail` in a future registration (Original, judgment)

**Not adopted on this evidence.** The falsification clause is met as written (§2), and the registered threshold fails on two of the six exposed season types (§3). The mapping reproduces the six fields on 99.9963% of matched rows and matches 99.9994% of rows by key, and the code reading suggests the differences may not reach build outputs. That makes it a reasonable candidate if the maintainer rules the six rows acceptable, but it is not fit to stand in for `shotdetail` unless that ruling is made and the build test below is run.

It is not equal to `shotdetail`, and it is not yet shown harmless to a build:

- **No build equivalence run.** This study compares inputs. It did not rebuild any game with the mapped input, so the effect of the 26 coordinate differences and 7 unmatched shots on pilot outputs is unmeasured. The impact reading in §2 is Inferred. A registration must include that equivalence test on exposed games before it relies on the mapping. [Feasibility §2.1 (b)](direct-capture-feasibility.md) already requires a registered non-frozen entry point.
- **Frozen path unchanged.** The revision-4 protocol and `pilot_sources.load_snapshot` require the pinned `shotdetail` archive. The mapping can serve only a separately registered path.
- **List order.** Irrelevant: pbpstats keys the shot data by `game_event_id`. The mapped lists keep V3 order, and equality was checked on sorted lists.
- **Unmatched shots.** Seven shots differ in presence. The mapping would add four shots that `shotdetail` lacks and omit three that it has, one of them a team heave.

## 5. Limits

- Three seasons from one provider's archives, sharing one lineage. They show agreement between two products, not the accuracy of either.
- The placeholder rule `(±223, 2)` is read from data (Inferred) and is a diagnostic only.
- A native V3 capture could differ from the Shufinskiy `nbastatsv3` archive. The #214 rehearsal found archive rows identical to native bytes on 1,608 rows of three games, which is not a shot-level test of this mapping.

## 6. Build-equivalence run (#259)

**Evidence class:** Experimental. Nothing here adopts or registers the mapping. The result goes to the maintainer for the ruling on the six both-located rows.

**Harness.** `scripts/v3_shot_build_equivalence.py` (tests: `tests/test_v3_shot_build_equivalence.py`). It calls the unmodified `pilot.build_pilot` and `rapm_rows.build_rows` and edits no frozen module.

**The seam (Original).** `pilot._season_games` reads shot data in exactly one place, `shot_rows(snapshot_dir / "shotdetail{suffix}_{year}.tar.xz")`. The harness replaces the module attribute `bil.data.pilot.shot_rows` for one build with `unittest.mock.patch.object`. Pin verification (`load_snapshot`), box scores, events, the parser and every acceptance rule run unchanged. The wall clock (`utc_now` in `pilot` and `rapm_rows`) is fixed to one constant so timestamp columns are comparable. Three modes:

| Mode | Patch |
| --- | --- |
| `frozen` | none (clock fixed only) |
| `baseline` | the original `shot_rows`, called through the patched attribute |
| `v3` | `map_shots` over the sibling pinned `nbastatsv3` archive, same nested shape |

`frozen` against `baseline` shows the patch changes nothing. `baseline` against `v3` isolates the shot rows, which is the only difference between those two builds.

**Scope (Experimental).** Per season: every game holding one of the 26 disagreeing shots or one of the 7 unmatched shots (all 31 such games: 13, 5 and 13), plus 40 seeded random control games outside that set (seed 259). That is 151 games: 2023–24 (53, event source `v2`), 2024–25 (45, `v2`) and 2025–26 (53, conditional `v3r4`, the r4 candidate). It includes the six both-located rows, the three shot-type-flip games (0022300326, 0022300362, 0022501142) and the heave-cutoff game 0022500209. Full seasons were not built. The harness compared the shot rows of every game in either source (1,312, 1,314 and 1,315 games) and found no game outside the 31 with any shot difference (Experimental, `games_outside_scope_with_shot_differences` is empty in all three seasons). So every game whose input differs was built, and the control games add evidence about the rest. 2025–26 was built through the r4 candidate, which is not registered for that season, so the result is about the shot input, not that path.

**Result (Experimental).** Each build writes 16 files (11 pilot files including the manifest, and 5 RAPM row files including the manifest). Per season, `baseline` against `v3` and `frozen` against `baseline` were compared byte for byte:

| Season | Games | Accepted | Quarantined (controls) | `frozen` vs `baseline` | `baseline` vs `v3` |
| --- | --- | --- | --- | --- | --- |
| 2023–24 | 53 | 52 | 1 | 16 of 16 identical | 16 of 16 identical |
| 2024–25 | 45 | 44 | 1 | 16 of 16 identical | 16 of 16 identical |
| 2025–26 | 53 | 53 | 0 | 16 of 16 identical | 16 of 16 identical |

**Every one of the 31 disagreement games is accepted and no build output differs.** Possessions, lineups, stints, events, score allocations, the RAPM model rows, dispositions and reconciliations, and both manifests (which carry the digest of every output table) are byte identical. The two quarantined games are control games that quarantine identically in all modes. The input difference was real in scope. The counts file (`input_shot_rows_differing_in_scope`) lists 29 rows only in `shotdetail` (13, 4 and 12) and 30 only in V3 (14, 5 and 11). That is 26 same-key pairs with changed values, plus 3 `shotdetail`-only shots and 4 V3-only shots.

**Positive control (Experimental).** For one game per season the harness removed one team's shot list. 15 of the 16 output files differed (only the game table was identical) in each season, so the comparison can see a change. It is not part of the verdict.

**What this shows.** `src/bil` does pass `LOC_X` and `LOC_Y` to pbpstats (`enhanced_pbp/loader.py:79-80`). What was measured is narrower: under default build flags, no build output (pilot tables, RAPM rows, manifests) changed on the 31 games that contain every known difference, and the shot rows of no other game differ. That agrees with the §2 code reading that nothing in `src/bil` reads the derived fields (Inferred, now consistent with a measurement). It does not show that the six both-located rows are correct. That is the maintainer's ruling, and the falsification clause as written (§2) concerns explanation, which this run does not alter.

**Limits.** Only default build flags were run: no `order_repair`, `same_clock_rule`, `order_repair_v2`, `free_throw_miss_rule` or `control_ownership`. A build with one of them could in principle react differently to a changed shot row. The 120 control games sample the rest of the 3,941 games, and the whole-universe shot comparison above covers the input side. A future change that reads `locX`, `locY`, shot type or heave flags would void the result. Only the pinned archives were read, no network request was made, and the counts file records the code commit. The file is private under `data/interim/v3-shot-build-equivalence-2026-11-30/counts.json` (sha256 `50c6dafd86eb051e632092e959db17e21db10cc68228abad777d64be60fddf61`, code commit `362a3f0a664398aada8de4eec9c6df62712b3068`). A second full run at that commit reproduced every result of the first run (differences, quarantined games, file comparisons); byte stability of the counts file itself across reruns at one commit was not tested.
