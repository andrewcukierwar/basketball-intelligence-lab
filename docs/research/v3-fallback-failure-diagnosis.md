# V3-native fallback: failure diagnosis and liveData-free ceiling

**Issue:** [#253](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/253), following [#214](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/214). **Date:** 2026-11-30. **Evidence class:** Experimental (development data) and Original engineering. Each claim is labelled **Documented** (a protocol, ADR or source says it), **Inferred** (our reasoning from evidence), **Experimental** (measured here on exposed data) or **Original** (a rule or threshold this note proposes).

**Scope.** Why does the frozen revision-4 fallback (`v3-native-1` with rule D3, used when a game has no liveData) reject about 13–14% of exposed games? Which of those games could a bounded, liveData-free repair recover, and does that reach the 97% floor? This note changes no adapter, protocol, limit or verdict. The frozen [revision-4 protocol](v3-event-path-protocol-r4.md) is unchanged. Every repair below is a proposal.

**Exposure.** Only 2023–24, 2024–25 and 2025–26 development data already on disk were read. No 2026–27 value was read. No request was made to any NBA host.

## Verdict

**Without liveData, the V3-only route does not reach the 97% floor in every season type. By #253's falsification clause it is not viable: keep waiting for the Shufinskiy liveData release.** The bounded repairs are still worth implementing as an adapter revision, because they raise fallback coverage from 84–88% to 94–98% per stage, with lineups that match the liveData build.

| Season | Type | Expected | Floor | Frozen fallback | Bounded rules | + immaterial choice | liveData build |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2023–24 | Regular | 1,230 | 1,194 | 1,070 (87.0%) | 1,211 (98.5%) | 1,216 (98.9%) | 1,221 |
| 2023–24 | Playoffs | 82 | 80 | 72 (87.8%) | 77 (93.9%) | **78 (95.1%)** | 81 |
| 2024–25 | Regular | 1,230 | 1,194 | 1,062 (86.3%) | 1,176 (95.6%) | **1,187 (96.5%)** | 1,202 |
| 2024–25 | Playoffs | 84 | 82 | 72 (85.7%) | 79 (94.0%) | **80 (95.2%)** | 84 |
| 2025–26 | Regular | 1,230 | 1,194 | 1,037 (84.3%) | 1,197 (97.3%) | 1,200 (97.6%) | 1,220 |
| 2025–26 | Playoffs | 85 | 83 | 72 (84.7%) | 83 (97.6%) | 83 (97.6%) | 84 |

- **Measured ceiling (Experimental).** Bold cells miss the floor: 2024–25 regular season by 7 games, and the 2023–24 and 2024–25 playoffs by 2 games each. 2025–26 playoffs meet it with no margin.
- **Floor arithmetic (Documented, Inferred).** R2 requires at least 97% of each stage's expected games ([protocol §5](v3-event-path-protocol-r4.md), ADR-0022). The floor is the smallest whole number of games at or above 97%.
- **Bounded rules** are the liveData-free rules adopted below. **Immaterial choice** adds the games whose remaining open jump balls leave every lineup and possession unchanged whichever team is chosen. That rule relaxes a hard check, so it is not counted as a bounded repair (§4).
- **This is an upper bound on R8 too (Inferred).** R8 counts T2 games, which must also be corroborated, so it cannot exceed the accepted count.
- **The figures were built with the frozen `build_pilot` (Experimental).** The diagnostic replaces module attributes only during each call: no liveData is read, and the proposed rules supply only the slots the frozen fallback leaves unresolved. Every hard check still applies.

## 1. Method

1. **Forced fallback (Experimental).** Each season's snapshot was built with the frozen `build_pilot(event_source="v3r4")`, with `pilot_v3_r4.live_actions` returning no games and `pilot.cross_feeds` receiving no liveData. Every game therefore takes the `live_from_v3` path, and no liveData starter or period-defect adjudication is available.
   - Snapshots: `data/raw/2023-24/issue-52-v1`, `data/raw/2024-25/issue-52-v1` and `data/raw/2025-26/issue-133-r3-v1` (with `conditional=True` for 2025–26, as registered).
   - The forced fallback accepts 1,142 of 1,312, 1,134 of 1,314 and 1,109 of 1,315 games.
   - Protocol §2 reports 1,141 and 1,130 for its rebuild of every 2023–25 game through the fallback with D3 on (Documented). This build accepts 1 and 4 more. The difference was not traced in full and does not change any conclusion below (Inferred: it is under 0.5% of a stage).
2. **Reference (Experimental).** The unchanged liveData build of the same snapshot. It accepts 1,221/81, 1,202/84 and 1,220/84 (regular/playoffs), matching [protocol §2](v3-event-path-protocol-r4.md#2-development-evidence-exposed-seasons). The reference is read only to measure agreement and never by a rule.
3. **Classification (Experimental).** Each rejected game is classified by its first failing hard check (`game_review.reason`). For `v3_native_unresolved`, the frozen code stops at the first slot it cannot fill, so the diagnostic lists every unresolved slot in the game, with its event-level cause.
4. **Simulation (Experimental).** The forced-fallback build again, with the proposed rules supplying only the slots the frozen code leaves open, through the frozen `live_from_v3` and `rebuild_game`.
5. **Trials (Experimental).** Two more simulations fill every jump ball the rules leave open with the game's first team, then its second team. A game both trials accept, with identical possession and stint tables, is **immaterial**. One where both accept but the tables differ is **material**. One that exactly one trial accepts would be **chosen by the checks**. No game fell in that last class.
6. **Comparison (Experimental).** Over the games both builds accept, per-game digests of the event, substitution-actor, jump-ball-actor, possession and stint rows.

Code: [`scripts/v3_fallback_diagnosis.py`](../../scripts/v3_fallback_diagnosis.py) and [`tests/test_v3_fallback_diagnosis.py`](../../tests/test_v3_fallback_diagnosis.py). Counts: [`v3-fallback-failure-diagnosis-counts.json`](v3-fallback-failure-diagnosis-counts.json), written deterministically by `report` from the run directory.

## 2. Failure taxonomy

### 2.1 Rejected games by first failing check and root cause

All rejected exposed games, regular season and playoffs combined (Experimental). The JSON splits them by season type.

| First failing check | Event-level root cause | 2023–24 | 2024–25 | 2025–26 | Total |
| --- | --- | ---: | ---: | ---: | ---: |
| `v3_native_unresolved` | Substitution name not resolved | 88 | 43 | 95 | 226 |
| `v3_native_unresolved` | Blank jump ball that D3 cannot assign | 36 | 64 | 53 | 153 |
| `v3_native_unresolved` | Jump-ball recoverer name not resolved | 23 | 43 | 32 | 98 |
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

- **93% of rejections are the V3 text slots (Experimental).** 518 of 556 rejected games stop at `v3_native_unresolved`. The other 38 mostly fail the same check in the liveData build (`shared`). They are not specific to the fallback.
- **Two need liveData evidence (Experimental).** In 2023–24, one period-score mismatch is passed in the liveData build by period-defect adjudication. In the 2025–26 playoffs, one same-clock reorder is passed by liveData's clock retry. Neither is recoverable without liveData (Inferred).

### 2.2 Slot-level causes

The frozen `_Names` resolves a name only when exactly one roster player of the team carries that form, and rule D3 assigns a blank jump ball only from a later field-goal attempt with nothing but skipped actions in between ([V3-native slots](v3-native-slots-development.md), Documented). Every unresolved slot across 2023–26 (Experimental):

| Slot | Cause | Slots | Proposed rule | Recovered | Agrees with liveData |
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

- **Comparison base (Experimental).** "Compared" excludes slots in games the liveData build rejects, or where it records no player or team.
- **S1, the lineup guard, changed no pool (Experimental).** Every substitution pool the name rules produce was tested against lineup evidence (an incoming player must not already be on court). No pool shrank in 2023–26, so S1 recovered nothing on its own. It remains a safeguard.
- **Double fouls (Experimental, Inferred).** F1 names the second party of 10 double technicals that the liveData build records with only one player. That is a representation difference in `event_actor`, which the comparison does not cover. A double technical changes no possession, lineup or score (Inferred), and the possession and stint tables match.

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

- **Thresholds (Original).** E3, E4, E6 and E7 are adopted because each agrees with liveData on at least 99% of the jump balls where it applies: E3 513 of 515, E4 41 of 41, E6 32 of 32, E7 557 of 561 (Experimental). Agreement is measured on every 2023–26 jump ball whose recovering team the liveData build records, whether or not D3 decides it.
- **D3 for comparison (Experimental, Documented).** On the same base D3 agrees 4,896 times and disagrees 2. Protocol §2 reports 4,813 and 2. The base here is taken from the reference builds' actor rows, and the 83-ball difference in the denominator was not traced.
- **Consistent with the protocol's rejected variants (Documented, Inferred).** Protocol §2 rejected "accepting a turnover, or a shot at the same clock" at about 20% disagreement. Split by direction, the same-clock turnover implies the *other* team (E7, 99.3%), while a later lost ball is close to random (E8). Pooling them gives the high disagreement the protocol saw.
- **Not adopted (Original).** E2 (98.3%), E1 (a same-clock shot, 18 of 20, 90%) and E8 (44.8%) fall below that bar.
- **Why E8 fails (Inferred).** After a jump ball the loose ball can go either way. A lost-ball turnover later in the possession says who lost it, not who secured the tip.

## 3. Repairs ranked by games recovered

Recovered games are those the frozen fallback rejects and the rule-supplied simulation accepts: 438 in all over 2023–26 (Experimental). A game counts toward every rule family it uses. "Alone" counts games that need only that family.

| Rank | Repair | Reads | Games | Alone | Weakens a limit? |
| ---: | --- | --- | ---: | ---: | --- |
| 1 | **S0** exact form before suffix variants, for substitutions and jump balls | V3 names, box roster | 209 | 199 | No |
| 2 | **E3/E6** blank jump ball before a non-technical foul: other team, or the fouling team for an offensive foul | V3 actions | 65 | 54 | No |
| 3 | **J1–J3** named recoverer: exclude players off court, match D3's team, else keep the team only | V3 actions, entries | 64 | 59 | No |
| 4 | **S2/S3/S4** season-wide forms, display forms, formless player | Both V3 archives, box roster | 53 | 49 | No |
| 5 | **E7** blank jump ball before a same-clock turnover: other team | V3 actions | 28 | 25 | No |
| 6 | **F1/F2** pair double-foul names one per team, else record a double technical without a second party | V3 actions, box roster | 19 | 16 | No |
| 7 | **E4** blank jump ball before a violation: other team | V3 actions | 14 | 12 | No |
| 8 | **J4** treat a `Coach Challenge` stub as a blank jump ball | V3 actions | 7 | 0 | No |
| — | **S1** lineup guard on every substitution pool | V3 actions, box minutes | 0 | 0 | No |

- **Accuracy of recovered games (Experimental).** Over games that both the rule simulation and the liveData build accept (1,287, 1,253 and 1,277), the event, substitution-actor, possession and stint rows are identical except in two games:
  - 0022400345: an E3 disagreement. The liveData build itself has unresolved possessions there.
  - 0042500171: already differs in the frozen fallback.
- **Jump-ball actors differ by design (Experimental).** They differ in 74, 82 and 83 games, because D3, J3 and the E rules record a team without a player where liveData names one. The frozen fallback differs the same way, in 43, 38 and 43 games.
- **Every fully recovered game passed every hard check (Experimental).** All 435 `slots_recovered` games were accepted, including by the box-minutes, plus-minus and period checks. The other 3 of the 438 are `shared` games, one per season, whose slots the rules fill and which pass every check without liveData while the liveData build rejects them.
- **Unresolved possessions stay within R2 (Experimental).** In the rule simulation, at most 0.092% of accepted possessions per season type (2024–25 playoffs), against the 0.1% limit. The liveData build reaches 0.147% in that stage.
- **The hard checks never choose a team (Experimental).** For every game rejected after the rules, filling the open jump balls with either team gave the same accept/reject outcome. So the box score adds no evidence beyond what the checks already use (Inferred).

## 4. Repairs that would weaken a limit (named, not made)

| Repair | Games it could add | Why it weakens a limit |
| --- | --- | --- |
| **Immaterial choice:** accept a game whose open jump balls change no lineup or possession under either team | 21 (5/1, 11/1, 3/0 regular/playoffs) | It admits a game with an unresolved slot, relaxing the `v3_native_unresolved` hard check. It also uses the checks' outcome as selection evidence, as `choose_starters` does with box minutes. That needs its own registration review (Inferred). |
| **E2:** later non-lost-ball turnover gives the turnover's team | At most 2 (2023–24 regular), 4 (2024–25 regular), 9 (2025–26 regular) of the material games | 98.3% agreement, below the 99% bar (Original). About 1 in 60 assignments would be wrong, and each would put a wrong lineup into an accepted game (Inferred). |
| **E8:** later lost-ball turnover gives the turnover's team | Up to 20 of the material games (1/2, 6/3, 7/1 regular/playoffs) | E8 is worse than a coin flip (44.8%, Experimental). E1 (90%) applies to no material game. |
| **Corroboration feeds as adapter input:** Bentes possessions or Bill Mill rotations to choose a team or name | Up to every material game | C1 (Bill Mill) and C2 (Bentes) are the independent corroboration sources for R5 and R6 ([protocol §5](v3-event-path-protocol-r4.md), Documented). Feeding them into the build would make those comparisons circular (Inferred). |
| **Looser minutes tolerance** | 19 (2024–25 regular) | The liveData build rejects 16 of these too. It would change a hard check's limit (Inferred). |

- **Even with the weakening repairs, the margin is thin (Inferred).** Adding E2 brings 2024–25 regular to 1,191, still 3 short. Only adding E8 as well, at below-chance accuracy, brings every short stage to the floor: 2024–25 regular to 1,197 (floor 1,194), 2023–24 playoffs to 80 (floor 80) and 2024–25 playoffs to 83 (floor 82).
- **Upper bound with perfect information (Experimental).** If every material game were resolved correctly (an oracle, not a rule), coverage would be 1,221/81, 1,204/84 and 1,222/84. That is essentially the liveData build. The gap is information V3 does not carry, not a flaw in the checks (Inferred).

## 5. The irreducible core without liveData

After the bounded rules and the immaterial rule (Experimental):

| Season | Type | Material jump balls | Shared with liveData | liveData-only evidence | Total rejected |
| --- | --- | ---: | ---: | ---: | ---: |
| 2023–24 | Regular | 5 | 8 | 1 | 14 |
| 2023–24 | Playoffs | 3 | 1 | 0 | 4 |
| 2024–25 | Regular | 17 | 26 | 0 | 43 |
| 2024–25 | Playoffs | 4 | 0 | 0 | 4 |
| 2025–26 | Regular | 22 | 8 | 0 | 30 |
| 2025–26 | Playoffs | 1 | 0 | 1 | 2 |

- **Material jump balls (Experimental).** Both team choices pass every hard check, but the lineups or possessions differ. The liveData build accepts every one of these games, and in all but one, one of the two choices matches it. All but one have exactly one open slot. The slot is blocked by a later lost-ball or other turnover, a period end, another jump ball, or a recoverer name that stays ambiguous between players of both teams.
- **Shared (Experimental).** Games the liveData build rejects too: player minutes (2024–25), plus-minus, parser order, V3 final score, possession ownership, starters, an unmapped action, a heave, and two 2024–25 games with open slots. These count against both routes.
- **liveData-only evidence (Experimental).** The two games described in §2.1.
- **2024–25 regular season is short even of the liveData build (Experimental).** The liveData build accepts 1,202 there, so its margin over the floor is only 8 games. Without liveData, the 17 material games alone are more than that margin.

## 6. Child-issue draft

> **Title:** Revision-5 candidate: liveData-free V3 slot repairs (S0, S2–S4, J1–J4, E3/E4/E6/E7, F1/F2)
>
> **Context.** #253 measured why the frozen `v3-native-1` fallback rejects 13–16% of exposed games without liveData, and which bounded repairs recover them ([diagnosis](docs/research/v3-fallback-failure-diagnosis.md)).
>
> **Coverage ceiling (development data, Experimental): below 97% in three of six stages.** With every bounded repair, the fallback accepts 98.5% / 93.9% (2023–24 regular/playoffs), 95.6% / 94.0% (2024–25) and 97.3% / 97.6% (2025–26). Adding the immaterial-choice rule gives 98.9% / 95.1%, 96.5% / 95.2% and 97.6% / 97.6%. **The ceiling is below 97% for the 2024–25 regular season and the 2023–24 and 2024–25 playoffs.** So these repairs alone do not make a V3-only route viable. The Shufinskiy liveData route stays the qualification path.
>
> **Why still do it.** As a fallback for games whose liveData is missing or late, the repairs recover 438 games over 2023–26. Their lineups and possessions are identical to the liveData build in every game both accept except two, one of which already differs in the frozen fallback. Unresolved possessions stay under 0.1% per stage.
>
> **Scope.**
> 1. Implement S0, S2, S3, S4, S1 (guard), J1–J4, E3, E4, E6, E7, F1 and F2 in a new adapter revision (`v3-native-2`). Do not edit frozen `v3-native-1` or `v3r4` behaviour.
> 2. Register it as a protocol revision before any held-out use. Limits R1–R8 and the 97% floor stay unchanged.
> 3. Do not include the immaterial-choice rule, E1, E2, E8, or any use of Bentes or Bill Mill data as adapter input. Each weakens a limit (§4). Any of them needs its own decision record.
>
> **Acceptance criteria.**
> - Fixture tests for each rule, including the S0 suffix case, the S3 display form, J4 stubs and F2 double technicals.
> - On 2023–26 development data, forced-fallback coverage reproduces the "bounded rules" column of the diagnosis within ±1 game per stage, with every hard check passing.
> - Event, substitution-actor, possession and stint rows are identical to the liveData build on every game both accept, apart from the documented exceptions.
> - The liveData-path build is row-identical to `v3r4`, because the repairs apply only where liveData is absent.
>
> **Falsification.** If the implemented rules recover fewer than 400 of the 438 games, or introduce any lineup difference from liveData beyond the documented ones, stop and report.
>
> **Not in scope.** 2026–27 data, network capture, and changes to R1–R8.

## 7. Limits of this diagnosis

- **Exposed seasons only (Experimental).** The ceiling is measured on 2023–26 development data. Held-out seasons may have a different share of material jump balls (Inferred).
- **Trials fill all open slots in a game with one team (Experimental).** Mixed assignments were not tried. Only one rejected game, in 2025–26, has two open slots, so this matters at most once.
- **Single-model work (Documented in the handoff).** No independent review has run on this diagnosis yet.
