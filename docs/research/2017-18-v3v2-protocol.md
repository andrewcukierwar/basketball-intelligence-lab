# 2017–18 V3-with-V2-slots recovery: registered protocol

[#163](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/163), 2026-11-28. This experiment is registered under ADR-0044 before any 2017–18 output of the event source it tests exists. Experimental, data-pipeline evidence only. No model, target or EPM value is read.

## 1. Question and event source

Can 2017–18 meet ADR-0022's hard limits when its events come from the archived PlayByPlayV3 actions instead of the V2 rows? The V2 rows failed twice: the #25 build, then #99's repair at 86.7% regular-season coverage and 0.388% unresolved possessions. That verdict stands.

- **The `v3v2` source (Original).** `--event-source v3v2` (`bil.data.pilot_v3_v2slots`, version `v3-v2slots-1`) runs the #133 revision-2 V3 adapter unchanged.
  - **Event order.** It comes from V3, not V2.
  - **Secondary players.** The adapter takes liveData's assister, blocker, stealer, fouled player and jump-ball fields. Before 2020–21 the archive has no liveData, so these come from the V2 row with the same event number. V3 `actionNumber` equals V2 `EVENTNUM` (Documented in #133).
  - **Missing V2 rows.** A game without V2 rows is quarantined as `v3_v2_missing`. Nothing is spliced across sources.
- **Why it might help (Inferred).** #99's residual quarantines are dominated by V2 order defects: 86 parser errors and 67 unsupported reorders. V3 has its own action order and clocks. The secondary players carry no order.

## 2. Development evidence (all exposed)

| Season | Comparison | Result |
| --- | --- | --- |
| 2023–24 | `v3v2` against the revision-2 V3 build, which uses liveData | Event and possession tables identical in all 1,301 shared games. `v3v2` accepts 1 more game |
| 2018–19 | `v3v2` against the canonical V2 build | Same accepted games: 1,206 regular, 80 playoff. Unresolved 0.070% vs 0.067% |
| 2018–19 | `v3v2` under R1–R9 below, against Bill Mill season-2019 rotations and Bentes 2018–19 | All pass. C1 agreement 99.995%. C2 ownership 99.990%, lineups 100%. R9 gap −0.069%. 14 control conflicts, 5 modeled |

These runs were development runs. They select nothing for 2017–18 beyond what this document fixes.

## 3. 2017–18 exposure before registration

- **Exposed: BIL's V2-derived builds.** #25, #99 and #174 produced these. They include quarantine reasons, unresolved strata and box reconciliation.
- **Exposed: V3 2017–18 actions, through other implementations.**
  - #174 used Bill Mill's V3-derived `game_events` and `game_rotations` aggregates: 154 of 163 regular-season quarantines and both playoff quarantines match the box.
  - The [engine comparison](v3-native-engine-comparison.md) ran deep_rapm on the V3 archive with Bill Mill rotations. It reconciled points in 119 of 163 quarantined games and matched our V2 build's ownership on 99.964% of decisive events.
  - BIL's own V3 or `v3v2` reconstruction of 2017–18 has never been run.
- **Exposed: the free BigDataBall Golden State sample** ([assessment](bigdataball-assessment.md)).
- **Not exposed: Bentes 2017–18 play-by-play.** It was downloaded and hashed, and only its parquet schema has been read. That schema matches the 2018–19 file column for column.
- **Consequence.** This is not a clean holdout. Past V2 results and other engines' 2017–18 aggregates are known, so a pass is Experimental recovery evidence. It is not an out-of-sample validation. The limits below are the #133 r3 limits plus one possession-count limit. They are fixed in advance, and none is relaxed for 2017–18.

## 4. Pinned inputs

- **Snapshot.** `data/raw/2017-18/issue-25-v1`, `snapshot.json` SHA-256 `b7df4c826d425723db81de1af117fb3cd533d0c7df68e1612b59fd81bcd9fc60`. It carries:

  | Archive | SHA-256 |
  | --- | --- |
  | `nbastatsv3_2017` | `e9fedc33…62c` |
  | `nbastatsv3_po_2017` | `e12f876c…a7e` |
  | `nbastats_2017` | `efd8c713…50f` |
  | `nbastats_po_2017` | `a0146951…1a2` |
  | `team_game_logs` | `09ce5a1c…ee88` |
  | `player_game_logs` | `c85d95c9…611` |

  `pilot build` verifies every pin.
- **Corroboration, C1.** Bill Mill `game_rotations` season 2018, SHA-256 `7aa5aea23204abe8d75039ab18a6cb5f0675cb62de846f7aeec4b2db7e993bdd`.
- **Corroboration, C2.** Bentes `pbp_regular_2018`:
  - SHA-256 `3a0dd22f0c45fa199af884b0bf9a41918f3c3661f5e19caeb6977b777125ecda`;
  - 14,955,576 bytes;
  - release asset 582062016.
- **Corroboration, C2 (playoffs).** Bentes `pbp_playoffs_2018`:
  - SHA-256 `f4930218ba2f50e3cd63e7ee44910e1e6e254c17fc4843acd5f7330805045d3f`;
  - 963,646 bytes;
  - release asset 582060452.

## 5. Runs and limits

All runs come from the registration commit, which merges this document, in a clean worktree. Outputs go into new directories, and one build covers both season types, as in #133.

1. Verify the six corroboration and snapshot SHA-256 values above.
2. `pilot build data/raw/2017-18/issue-25-v1 data/processed/2017-18/issue-163-v3v2-v1 --event-source v3v2 --code-commit <registration commit>`, with default flags.
3. `pilot check` on that build.
4. `rapm_rows` in the canonical variant, as row set `issue-163-v3v2-v1-rows`.
5. `scripts/season_quality.py issue-163-v3v2-v1-quality --build <build> <snapshot> --run-checks`, with default replicates.
6. `scripts/v3_semantic_flopping.py` on the build and both 2017 V3 archives. The flopping technical did not exist in 2017–18, so zero flops is expected.
7. `scripts/v3_corroboration.py` on the build, the rows, the rotations and both Bentes files.
8. `scripts/v3v2_verdict.py 2017-18 …` with the snapshot's `team_game_logs.parquet`. Its verdict is the result. Where this table and the script differ, the script decides, and the difference is reported.

| ID | Limit (all must hold) |
| --- | --- |
| R1–R8 | The #133 revision-3 limits, evaluated by the unchanged `scripts/v3_r3_verdict.py`. These are: every `check` invariant; ≥97% accepted per season type and ≤0.1% unresolved; #138 conflicts ≤0.01%; zero flopping failures; C1 ≥99% compared with ≥99.9% agreement; C2 ≥90% matched with ≥99.9% ownership and event-lineup agreement; 187.2–207.0 accepted possessions per game and an 80–92% single-lineup share; T2 ≥97% of expected games per season type |
| R9 | Possessions in accepted games are within ±1% of the NBA's team `poss` totals for the same games. Any accepted game missing either team's estimate fails R9 |

Tiering and quarantine follow #133 r3: T4 if the build quarantines the game; T3 if more than 3 contradictions, missing from a corroborator, or a flopping failure; T2 otherwise, minus contradicted and modeled-conflict possessions.

## 6. Outcome rules

- **All pass.** 2017–18 becomes an ADR-0044 `conditional_t2` research season: T2 games minus the quarantined keys, as a pinned candidate row set.
  - Canonical promotion is a separate, independently reviewed decision, as is any change to the target cohort, #42 or #44.
  - Tracking-window linkage is reported after promotion, not before.
- **Any fail.** The result is reported, and 2017–18 stays excluded.
  - Neither `v3v2` nor the revision-2 adapter is retuned on 2017–18.
  - A later attempt needs new evidence, such as a qualified independent stream or a paid source under the BigDataBall assessment, plus its own registration.
- **Single shot.** The verdict of the first complete run stands. A crash before an output file is written allows one rerun at the same commit, into a new directory, which is reported. A failed `check` is a result (R1), not a crash.
- **Prior verdicts.** The #99 and #174 verdicts are preserved whatever this run shows.

**Residual risk (Inferred).**
- **Shared lineage.** All corroborators derive from NBA feeds, so this is T2, not T1.
- **Untested V2 slot mapping.** The secondary-player mapping relies on V2 event numbers, which have been validated only on 2018–19 and 2023–24. A V2 event-number defect specific to 2017–18 would surface as R1 box mismatches. It would not be silently accepted.
