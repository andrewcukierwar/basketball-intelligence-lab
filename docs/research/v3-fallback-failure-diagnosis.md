# V3-native fallback: failure diagnosis and liveData-free ceiling

**Issue:** [#253](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/253), following [#214](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/214) and ADR-0048. **Date:** 2026-11-30. **Evidence class:** Experimental (development on exposed data) and Original engineering. Each claim is labelled **Documented** (a protocol, ADR or source says it), **Inferred** (our reasoning from evidence), **Experimental** (measured here on exposed data) or **Original** (a rule or threshold this note proposes).

**Scope.** Why does the frozen revision-4 fallback (`v3-native-1` with rule D3, used when a game has no liveData) reject about 13–16% of exposed games? Which of those games could a bounded, liveData-free repair recover, and does that reach the 97% floor? This note changes no adapter, protocol, limit or verdict. The frozen [revision-4 protocol](v3-event-path-protocol-r4.md) is unchanged. Every repair below is a proposal.

**Exposure.** Only 2023–24, 2024–25 and 2025–26 development data already on disk were read. For Bentes, only the 2023–24 and 2024–25 development files were read. No 2026–27 value was read, and no request was made to any NBA host.

**Development, not a held-out result (Original).** The rules were developed on these same seasons against the liveData build. No rule reads liveData when it runs. But the adopted blank-jump rules were chosen because they agree with liveData, and defects found by comparing with liveData were fixed. Every agreement figure below is therefore a development measurement, not an independent check.

## Verdict

**Not viable under non-weakening repairs that keep liveData and C2 independent. By #253's falsification clause, keep waiting for the Shufinskiy liveData release.**

- **The verdict flips only if a corroborating feed decides the material jump balls (Inferred).** In every short stage the material games outnumber the shortfall: 17 against 7, 3 against 2 and 4 against 2. With perfect knowledge of those games, every stage clears its floor (the "oracle" column).
- **Using Bentes that way is a maintainer decision, not a data limit (Inferred).** Bentes is C2, the source R6 compares against. Feeding it into the build would make R6 circular (§4).
- **The bounded repairs are still worth implementing as a fallback (Experimental).** They raise coverage without liveData from 84–88% to 94–98% per stage, with possessions and lineups matching the liveData build in every comparable game but one.

| Season | Type | Expected | Floor | Frozen fallback | Bounded rules | + immaterial | Material | Oracle bound | liveData build |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2023–24 | Regular | 1,230 | 1,194 | 1,070 (87.0%) | 1,211 (98.5%) | 1,216 (98.9%) | 5 | 1,221 | 1,221 |
| 2023–24 | Playoffs | 82 | 80 | 72 (87.8%) | 77 (93.9%) | **78 (95.1%)** | 3 | 81 | 81 |
| 2024–25 | Regular | 1,230 | 1,194 | 1,062 (86.3%) | 1,176 (95.6%) | **1,187 (96.5%)** | 17 | 1,204 | 1,202 |
| 2024–25 | Playoffs | 84 | 82 | 72 (85.7%) | 79 (94.0%) | **80 (95.2%)** | 4 | 84 | 84 |
| 2025–26 | Regular | 1,230 | 1,194 | 1,037 (84.3%) | 1,197 (97.3%) | 1,200 (97.6%) | 22 | 1,222 | 1,220 |
| 2025–26 | Playoffs | 85 | 83 | 72 (84.7%) | 83 (97.6%) | 83 (97.6%) | 1 | 84 | 84 |

- **Measured ceiling (Experimental).** Bold cells miss the floor: the 2024–25 regular season by 7 games, and the 2023–24 and 2024–25 playoffs by 2 games each.
- **2025–26 playoffs pass with zero margin (Experimental).** They reach exactly 83 of 83.
- **That pass depends on a game the liveData build rejects (Experimental).** The 83 include 0042500404, which the liveData build rejects as `v3_native_unresolved`. Without it the stage is one game short.
- **Some accepted games are uncorroborated by liveData (Experimental).** Over all stages, 6 games pass every hard check without liveData, but the liveData build rejects them (`rules_accept_livedata_rejects` in the JSON):
  - 2023–24 regular: 1
  - 2024–25 regular: 2
  - 2025–26 regular: 2
  - 2025–26 playoffs: 1

  They inflate the ceiling by those amounts.
- **Floor arithmetic (Documented, Inferred).** R2 requires at least 97% of each stage's expected games ([protocol §5](v3-event-path-protocol-r4.md), ADR-0022). The floor is the smallest whole number of games at or above 97%.
- **Column definitions.**
  - **Bounded rules:** the liveData-free rules of §3.
  - **+ immaterial:** adds the games whose open jump balls leave possession and stint tables identical under either team (§4).
  - **Material:** both team choices pass every hard check, but the possession tables differ.
  - **Oracle bound:** + immaterial plus every material game. It is not reachable by any rule.
- **This is an upper bound on R8 too (Inferred).** R8 counts T2 games, which must also be corroborated.

## 1. Method

1. **Forced fallback (Experimental).** Each season's snapshot was built with the frozen `build_pilot(event_source="v3r4")`.
   - `pilot_v3_r4.live_actions` returns no games, and `pilot.cross_feeds` receives no liveData. So every game takes the `live_from_v3` path, without liveData starters or period-defect adjudication.
   - Snapshots: `data/raw/2023-24/issue-52-v1`, `data/raw/2024-25/issue-52-v1` and `data/raw/2025-26/issue-133-r3-v1`. 2025–26 is built with `conditional=True`, as registered.
   - The forced fallback accepts 1,142 of 1,312, 1,134 of 1,314 and 1,109 of 1,315 games.
   - Protocol §2 reports 1,141 and 1,130 for its rebuild of every 2023–25 game through the fallback with D3 on (Documented). This build accepts 1 and 4 more. The difference was not traced in full.
2. **Reference (Experimental).** The unchanged liveData build of the same snapshot. It accepts 1,221/81, 1,202/84 and 1,220/84 (regular/playoffs), matching [protocol §2](v3-event-path-protocol-r4.md#2-development-evidence-exposed-seasons). No rule reads it at run time. It was used to measure agreement, and, during development, to choose rules and find defects.
3. **Classification (Experimental).** Each rejected game is classified by its first failing check (`game_review.reason`). For the `v3_native_unresolved` adapter quarantine, the frozen code stops at the first slot it cannot fill. The diagnostic therefore lists every unresolved slot in the game, with its event-level cause.
4. **Simulation (Experimental).** The forced-fallback build again, with the proposed rules supplying only the slots the frozen code leaves open, through the frozen `live_from_v3` and `rebuild_game`. Every check still applies. A game passed to `live_from_v3` without precomputed repairs raises an error instead of falling back silently.
5. **Trials (Experimental).** Two more simulations fill every jump ball the rules leave open with the game's first team, then with its second team.
   - **Immaterial:** both trials accept the game, with identical possession and stint tables.
   - **Material:** both trials accept it, but the tables differ.
   - **Chosen by the checks:** exactly one trial accepts it. No game fell in this class.
6. **Comparison (Experimental).** Over the games both builds accept, per-game digests of the event, substitution-actor, jump-ball-actor, possession and stint rows.
7. **Bentes (Experimental).** For the open jump balls of the material games, Bentes's jump-ball row at the same period and clock is read:
   - its recoverer (`player2_name`) if it names one;
   - otherwise the offense team on Bentes's next row.

   Only the development files `dev-2026-11-28/bentes/pbp_*_2024` and `_2025` were read.

**Provenance.**
- **Run.** Every figure comes from `data/interim/v3-fallback-diagnosis-2026-11-30/run4/` (private, not committed).
  - The builds, classify, simulate, trials, compare and bentes steps ran from commit `d4f80ec`, and every build manifest records that `code_commit`.
  - `report` was rerun from run4 by the commit that adds this text. It changes only how counts are aggregated, not any build.
- **Run3.** Every count also appeared in the earlier `run3/`, whose manifests carry placeholder commits. Nothing changed between the runs: stage counts, taxonomy, slots, blockers, agreement, trials and comparisons are identical.
- **Counts file.** [`v3-fallback-failure-diagnosis-counts.json`](v3-fallback-failure-diagnosis-counts.json) is written by `report`. Every figure in this note is a key of it, or a sum or difference of its keys. The one exception is the split of the 438 recovered games into 435 + 3, which comes from the per-game records in run4's classify and simulate files.

Code: [`scripts/v3_fallback_diagnosis.py`](../../scripts/v3_fallback_diagnosis.py) and [`tests/test_v3_fallback_diagnosis.py`](../../tests/test_v3_fallback_diagnosis.py).

## 2. Failure taxonomy

### 2.1 Rejected games by first failing check and root cause

All rejected exposed games, regular season and playoffs combined (Experimental, summed from `taxonomy`):

| First failing check | Event-level root cause | 2023–24 | 2024–25 | 2025–26 | Total |
| --- | --- | ---: | ---: | ---: | ---: |
| `v3_native_unresolved` | Substitution name not resolved | 88 | 43 | 95 | 226 |
| `v3_native_unresolved` | Blank jump ball that D3 cannot assign | 36 | 64 | 53 | 153 |
| `v3_native_unresolved` | Jump-ball player name not resolved | 23 | 43 | 32 | 98 |
| `v3_native_unresolved` | Jump ball and substitution | 7 | 5 | 9 | 21 |
| `v3_native_unresolved` | Double-foul names not paired | 6 | 4 | 6 | 16 |
| `v3_native_unresolved` | Double foul with jump ball or substitution | 1 | 0 | 3 | 4 |
| `player_minutes_mismatch` | Substitution timing vs box minutes | 0 | 16 | 0 | 16 |
| `player_plus_minus_mismatch` | Same-clock score credit vs box plus-minus | 3 | 3 | 2 | 8 |
| `parser_error` | Event order the parser rejects | 2 | 0 | 3 | 5 |
| `unsupported_reorder` | Event order at one clock | 1 | 0 | 1 | 2 |
| `v3_box_final_mismatch` | Upstream V3 final score | 1 | 0 | 1 | 2 |
| `v3_period_score_mismatch` | Upstream V3 period score | 1 | 0 | 0 | 1 |
| `unknown_possession_offense` | Possession ownership | 1 | 0 | 0 | 1 |
| `unresolved_starters` | Period-start lineup | 0 | 1 | 0 | 1 |
| `v3_unmapped_action` | Unmapped V3 action | 0 | 1 | 0 | 1 |
| `v3_heave_unresolved` | Heave team name | 0 | 0 | 1 | 1 |
| **Total** | | **170** | **180** | **206** | **556** |

By recovery class (Experimental):

| Class | 2023–24 | 2024–25 | 2025–26 | Meaning |
| --- | ---: | ---: | ---: | --- |
| `slots_recovered` | 145 | 120 | 170 | The rules fill every unresolved slot |
| `slots_partial` | 3 | 5 | 4 | Some slots stay open |
| `slots_open` | 11 | 28 | 22 | No slot is filled |
| `shared` | 10 | 27 | 9 | The liveData build rejects the game too |
| `livedata_evidence` | 1 | 0 | 1 | A non-slot check that only liveData adjudication passes |

- **93% of rejections are V3 text slots (Experimental).** 518 of 556 rejected games stop at the `v3_native_unresolved` adapter quarantine. The other 38 mostly fail the same check in the liveData build.
- **Two need liveData evidence (Experimental).**
  - In 2023–24, one period-score mismatch is passed in the liveData build by period-defect adjudication.
  - In the 2025–26 playoffs, one same-clock reorder is passed by liveData's clock retry.

  Neither is recoverable without liveData (Inferred).

### 2.2 Slot-level causes

The frozen `_Names` resolves a name only when exactly one roster player of the team carries that form. Rule D3 assigns a blank jump ball only from a later field-goal attempt with nothing but skipped actions in between ([V3-native slots](v3-native-slots-development.md), Documented). Every unresolved slot across 2023–26 (Experimental):

| Slot | Cause | Slots | Proposed rule | Recovered | Agreement with liveData (development) |
| --- | --- | ---: | --- | ---: | --- |
| Substitution | Name matches two forms (`Smith` vs `Smith Jr.`) | 535 | S0 | 535 | 534 of 534 compared |
| Substitution | Unknown name: display form (`Hansen` for `playerName` `Yang`) | 72 | S3 | 72 | 72 of 72 |
| Substitution | Unknown name: traded player missing from the playoff archive's forms | 3 | S2 | 3 | 3 of 3 |
| Substitution | Unknown name: team player with no form | 5 | S4 | 4 | 4 of 4 |
| Jump ball | Blank, D3 blocked by a non-technical foul | 65 | E3/E6 | 65 | 61 of 62 compared |
| Jump ball | Blank, D3 blocked by a same-clock turnover | 30 | E7 | 30 | 30 of 30 |
| Jump ball | Blank, D3 blocked by a violation | 13 | E4 | 13 | 12 of 12 compared |
| Jump ball | `Coach Challenge` stub instead of a jump ball | 7 | J4, then D3/E3/E4/E6 | 7 | 7 of 7 |
| Jump ball | Blank, other blocker (§2.3) | 59 | none | 0 | — |
| Jump ball | Recoverer name ambiguous or unknown | 113 | S0, S3, J1, J2 | 97 | 94 of 94 compared |
| Jump ball | Losing jumper's name ambiguous or unknown | 3 | S0, S3 | 3 | 3 of 3 |
| Double foul | Names not paired one per team | 16 | F1, F2 | 16 | see note |
| Double foul | Unreadable coach double technical | 5 | F2 | 5 | 5 of 5 |

- **Comparison base (Experimental).** "Compared" excludes slots in games the liveData build rejects, and slots where it records no player or team.
- **Where the E rules actually fill a slot (Experimental, `rule_slot_agreement_2023_26`).**
  - E3 and E6 together agree on 63 of 64 compared slots (98.4%), stubs included. That is below the 99% bar used to reject E2 (98.3%), and statistically indistinguishable from E2.
  - E4 agrees on 14 of 14 and E7 on 30 of 30.
  - E3 and E6 were adopted on their rate over all jump balls (§2.3). On this small base the evidence does not separate them from E2.
- **S1, the lineup guard, changed no pool (Experimental).** Every substitution pool the name rules produce was tested against lineup evidence. No pool shrank in 2023–26, so S1 recovered nothing on its own.
- **J3 never fired (Experimental).** No slot in 2023–26 ended with every remaining candidate on one team and none chosen. J3 is implemented but untested on real data.
- **Double fouls (Experimental, Inferred).** F1 names the second party of 10 double technicals that the liveData build records with one player. That difference is in `event_actor`, which the comparison does not cover. A double technical changes no possession, lineup or score (Inferred).

### 2.3 What blocks the 59 open blank jump balls

The first action after the jump ball that stops D3 (Experimental):

| Blocker | Open slots | Candidate rule | Agreement with liveData, all 2023–26 jump balls |
| --- | ---: | --- | --- |
| Later `Lost Ball` turnover | 22 | E8 (turnover's team) | 139 of 310 (44.8%) |
| Later turnover of another kind | 21 | E2 (turnover's team) | 473 of 481 (98.3%) |
| Period end | 7 | none | — |
| Another jump ball | 4 | none | — |
| Shot-clock turnover | 3 | none | — |
| Technical foul (double, delay) | 2 | none | — |

- **The 99% bar (Original, development).** The bar was set during development, after the candidates' agreement rates had been seen. It was not fixed in advance. The adopted rules agree as follows (Experimental):
  - E3: 513 of 515
  - E4: 41 of 41
  - E6: 32 of 32
  - E7: 557 of 561

  That base is every 2023–26 jump ball whose recovering team the liveData build records, whether or not D3 already decides it.
- **D3 on the same base (Experimental, Documented).** D3 agrees 4,896 times and disagrees 2. Protocol §2 reports 4,813 and 2. The 83-ball difference in the denominator was not traced.
- **Consistent with the protocol's rejected variants (Documented, Inferred).** Protocol §2 rejected "accepting a turnover, or a shot at the same clock" at about 20% disagreement. Split by direction, a same-clock turnover implies the *other* team (E7, 99.3%), while a later lost ball is close to random (E8).
- **Not adopted (Original).**
  - E2: 98.3%.
  - E1, a same-clock shot: 18 of 20, 90%.
  - E8: 44.8%.

## 3. Repairs ranked by games recovered

Recovered games are those the frozen fallback rejects and the rule-supplied simulation accepts: 438 over 2023–26 (Experimental, `rule_families_2023_26`). A game counts toward every rule family it uses. "Alone" counts the games that need only that family. D3 is frozen behaviour and is not counted as a family.

| Rank | Repair | Reads | Games | Alone | Weakens a limit? |
| ---: | --- | --- | ---: | ---: | --- |
| 1 | **S0** exact form before suffix variants, for substitutions and jump balls | V3 names, box roster | 209 | 199 | No |
| 2 | **E3/E6** blank jump ball before a non-technical foul: other team, or the fouling team for an offensive foul | V3 actions | 65 | 54 | No |
| 3 | **J1/J2** named recoverer: exclude players off court, then match D3's team | V3 actions, entries | 64 | 59 | No |
| 4 | **S2/S3/S4** season-wide forms, display forms, formless player | Both V3 archives, box roster | 53 | 49 | No |
| 5 | **E7** blank jump ball before a same-clock turnover: other team | V3 actions | 28 | 25 | No |
| 6 | **F1/F2** pair double-foul names one per team, else record a double technical without a second party | V3 actions, box roster | 19 | 16 | No |
| 7 | **E4** blank jump ball before a violation: other team | V3 actions | 14 | 12 | No |
| 8 | **J4** treat a `Coach Challenge` stub as a blank jump ball | V3 actions | 7 | 3 | No |
| — | **S1** lineup guard; **J3** team-only recoverer | V3 actions, box minutes | 0 | 0 | No |

- **Of the 438 (Experimental).** 435 are all the `slots_recovered` games, and every one passed every check. The other 3 are `shared` games, one per season, that the liveData build rejects.
- **Agreement with the liveData build on games both accept (Experimental, development).** That is 1,287, 1,253 and 1,277 games. The event, substitution-actor, possession and stint rows are identical except in two games:
  - 0022400345, an E3 disagreement;
  - 0042500171, which already differs in the frozen fallback.
- **Jump-ball actors differ by design (Experimental).** They differ in 74, 82 and 83 games, because D3 and the E rules record a team without a player where liveData names one. The frozen fallback differs the same way in 43, 38 and 43 games.
- **Unresolved possessions stay within R2 (Experimental).** In the rule simulation, at most 0.092% of accepted possessions per stage (2024–25 playoffs), against the 0.1% limit.
- **The box score is exhausted (Experimental, Inferred).** For every game rejected after the rules, filling the open jump balls with either team gave the same accept/reject outcome. The Bill Mill box logs #253 lists are that box score, which the build already reads through its minutes, plus-minus and final-score checks. They add no evidence beyond the checks.

## 4. Options that would weaken a limit or need a maintainer decision (named, not made)

| Option | Games it could add | Why it is excluded |
| --- | --- | --- |
| **Immaterial games:** accept a game whose open jump balls leave possession and stint tables identical under either team | 21 (5/1, 11/1, 3/0 regular/playoffs) | Nothing is selected: both choices pass with identical tables. But accepting the game relaxes the adapter's `v3_native_unresolved` quarantine, an adapter rule rather than an ADR-0022 limit, and leaves the jump-ball actor unknown. That changes frozen adapter semantics and needs its own registration (Inferred). |
| **Accept material games with the affected possessions marked unresolved** | 7 needed in 2024–25 regular, 2 in each short playoff stage | See below. It flips 2 of the 3 short stages, not all 3, and it is the D2 approach the slots development rejected (Experimental, Documented). |
| **E2:** later non-lost-ball turnover gives the turnover's team | Material games fully filled: 2 (2023–24 regular), 4 (2024–25 regular), 9 (2025–26 regular). Of those, 2, 2 and 7 match liveData. | 98.3% overall agreement, below the 99% bar (Original). |
| **E8 with E2** | 3/2, 10/3 and 16/1 games (regular/playoffs). Of those, 3/0, 2/0 and 8/0 match liveData. | E8 is worse than chance (44.8%, Experimental). E1 applies to no material game. |
| **Bentes (C2) as adapter input** | All material games are decided mechanically | R6 compares the build with Bentes, so this makes R6 circular. That is a maintainer decision (Inferred). |
| **Looser minutes tolerance** | 19 (2024–25 regular) | The liveData build rejects all 19 of these too. It changes a check's limit (Inferred). |

- **E2 and E8 together (Experimental).** They would reach the floor in every short stage (2024–25 regular 1,197; 2023–24 playoffs 80; 2024–25 playoffs 83). But only 2 of the 15 games they add in those stages match the liveData possessions.
- **Marking the affected possessions unresolved (Experimental, `mark_unresolved_option`).**
  - **How small the change is.** Material games differ only in possession ownership: no stint differs in any of them. Under a symmetric comparison across all possession fields, the open jump ball affects 1–4 possessions per game: 109 over 52 material games (plus 6 untouched pre-existing unresolved possessions), including 33 affected and 2 pre-existing unresolved out of 3,357 joined possession rows in the 2024–25 regular season.
  - **Projected unresolved share** if the fewest material games needed for the floor are accepted, choosing those contributing the fewest unresolved possessions (affected plus pre-existing):

    | Stage | Projected share | Within 0.1%? |
    | --- | ---: | --- |
    | 2023–24 playoffs | 0.093% | Yes, passes (accepting all 3 material games gives 0.105%) |
    | 2024–25 regular | 0.059% | Yes, passes |
    | 2024–25 playoffs | 0.120% | No, fails R2's unresolved limit |

    In 2024–25 playoffs the base share is already 0.092%.
  - **So it flips two of the three short stages, not all three (Experimental).**
  - **Why it is excluded.** Rule D2, leaving blank jump-ball slots empty, was tried and rejected in the slots development because it changed possessions and added `unknown_possession_offense` quarantines ([V3-native slots](v3-native-slots-development.md), Documented). This option is its accepted-game form. It would spend R2's unresolved budget on ambiguity the adapter currently quarantines, weakening how r4 applies its limits (Inferred).
  - **A maintainer option, not a data limit (Inferred).**
- **Bentes on the material games (Experimental, `bentes_on_material`, 2023–25 only).**
  - **No recoverer for blank balls.** Bentes's jump-ball rows name a recoverer for only one of the 29 open slots, so for blank balls it decides only through its own offense label.
  - **Agreement with the team liveData records:**

    | Stage | Slots that agree |
    | --- | --- |
    | 2023–24 regular | 5 of 5 |
    | 2023–24 playoffs | 1 of 3 |
    | 2024–25 regular | 9 of 17 |
    | 2024–25 playoffs | 1 of 4 |
    | **Total** | **16 of 29** |

  - **Counting only Bentes decisions that agree with liveData:**

    | Stage | Accepted | Floor | Result |
    | --- | ---: | ---: | --- |
    | 2023–24 playoffs | 79 | 80 | Fails |
    | 2024–25 regular | 1,196 | 1,194 | Passes |
    | 2024–25 playoffs | 81 | 82 | Fails |

  - **liveData is the yardstick, not ground truth (Documented).** Protocol §2 found the V3 reading more consistent in both D3 disagreements.
  - **Not measured for 2025–26.** That season's Bentes files sit in the evaluation directory and were not read. Its stages do not decide the verdict.
- **Bill Mill.** #253 lists the Bill Mill box logs, which are the box score above. Bill Mill rotations (C1) were not considered as input. They would make R5 circular in the same way as Bentes for R6.

## 5. The irreducible core without liveData

After the bounded rules and the immaterial games (Experimental):

| Season | Type | Material jump balls | Shared with liveData | liveData-only evidence | Total rejected |
| --- | --- | ---: | ---: | ---: | ---: |
| 2023–24 | Regular | 5 | 8 | 1 | 14 |
| 2023–24 | Playoffs | 3 | 1 | 0 | 4 |
| 2024–25 | Regular | 17 | 26 | 0 | 43 |
| 2024–25 | Playoffs | 4 | 0 | 0 | 4 |
| 2025–26 | Regular | 22 | 8 | 0 | 30 |
| 2025–26 | Playoffs | 1 | 0 | 1 | 2 |

- **Material jump balls (Experimental).** Both team choices pass every check, and the possession tables differ. Lineups do not differ.
  - The liveData build accepts every one of these games, and in all but one, one of the two choices matches it.
  - All but one game have exactly one open slot. It is blocked by a later lost-ball or other turnover, a period end, another jump ball, or a recoverer name that stays ambiguous between players of both teams.
- **Shared (Experimental).** Games the liveData build rejects too. They count against both routes.
- **The 2024–25 regular season has little room even with liveData (Experimental).** The liveData build accepts 1,202, only 8 over the floor. The 17 material games alone exceed that margin.

## 6. Child-issue draft

> **Title:** Register a liveData-free V3 slot-repair path (S0, S2–S4, J1, J2, J4, E3/E4/E6/E7, F1/F2) as a fallback
>
> **Context.** #253 measured why the frozen `v3-native-1` fallback rejects 13–16% of exposed games without liveData, and which bounded repairs recover them ([diagnosis](docs/research/v3-fallback-failure-diagnosis.md)). Under ADR-0048 a V3-only alternative is a new, separately registered path. This path does not touch r4, its frozen adapters or Stage R.
>
> **Coverage ceiling (development on exposed data, Experimental): below 97% in three of six stages.**
> - With every bounded repair, the fallback accepts 98.5% / 93.9% (2023–24 regular/playoffs), 95.6% / 94.0% (2024–25) and 97.3% / 97.6% (2025–26).
> - The 2025–26 playoffs pass with zero margin, and only through one game the liveData build rejects.
> - **This path is a fallback for games without liveData, not a qualification route.** The Shufinskiy liveData route stays the qualification path.
>
> **Why do it.** For games whose liveData is missing or late, the repairs recover 438 games over 2023–26. Possessions and lineups are identical to the liveData build in every game both accept but one new E3 case.
>
> **Scope.**
> 1. Implement S0, S2, S3, S4, S1 (guard), J1, J2, J4, E3, E4, E6, E7, F1 and F2 in a new adapter (`v3-native-2`) behind its own registration. Do not edit `v3-native-1`, `v3r4` or any r4 protocol.
>    - J3 never fired on 2023–26 and may be left out.
>    - F2 must handle the double technical directly. The diagnostic rewrote `subType` instead.
> 2. Keep R1–R8 and the 97% floor unchanged.
> 3. Do not include any of these; each is a §4 option that needs its own maintainer decision:
>    - the immaterial-games acceptance;
>    - marking material possessions unresolved;
>    - E1, E2 or E8;
>    - Bentes or Bill Mill rotations as input.
> 4. Any qualification use needs its own registration, accounting for overlapping exposure: these rules were developed on 2023–26 against liveData.
>
> **Acceptance criteria.**
> - Fixture tests for each rule.
> - On 2023–26 development data, forced-fallback coverage reproduces the "bounded rules" column within ±1 game per stage, with every check passing.
> - Event, substitution-actor, possession and stint rows match the liveData build on every game both accept, apart from the documented exceptions.
> - The liveData-path build is row-identical to `v3r4`.
>
> **Falsification.** Stop and report if either of these happens:
> - the implemented rules recover fewer than 400 of the 438 games;
> - they introduce any possession or lineup difference from liveData beyond the documented ones.
>
> **Not in scope.** 2026–27 data, network capture, and changes to R1–R8.

## 7. Limits of this diagnosis

- **Development on exposed data (Original).** The rule set, the 99% bar and the defect fixes were all made while comparing with liveData on 2023–26. Held-out seasons may have a different share of material jump balls, and the E3/E6 evidence on blank balls is thin (Inferred).
- **The simulation differs from a real adapter (Inferred).** A real `v3-native-2` could differ from this simulation, and the child's ±1-game criterion would catch that. Known deviations:
  - **J3** would insert the lowest-numbered candidate (`min(feasible)`) as the player, because the frozen code needs one. A real adapter would write the team only. J3 fired on no slot here.
  - **F2** is simulated by rewriting the action's `subType` before the frozen `live_from_v3` reads it.
- **Trials fill all open slots in a game with one team (Experimental).** Only one material game has two open slots.
- **Bentes measurement (Original).** The decision procedure is one plausible reading of Bentes's rows: its named recoverer, else its next offense label. A different reading could score differently. It would still be circular for R6.
- **Independent review.** Reviewed by a fresh-context independent reviewer; the symmetric possession diff, pre-existing unresolved accounting, and §4 minutes-tolerance count were corrected and verified against `run4`.
