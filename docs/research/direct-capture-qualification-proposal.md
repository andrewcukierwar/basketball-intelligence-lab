# DRAFT — NOT REGISTERED: direct-source qualification of the v3r4 adapter (Stage D)

> **Status: DRAFT proposal for [#214](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/214). It is not registered, not frozen and not approved.** It authorizes no capture, recurring collection or read of 2026–27 values. Registration needs, in this order:
> 1. the maintainer decisions listed in the [feasibility report](direct-capture-feasibility.md#approval-requested-before-219-can-run);
> 2. an independent review of a frozen version of this file;
> 3. merge of that version, which is the registration commit.
>
> Execution is [#219](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/219).

**Relation to the frozen Stage R.**
- The [revision-4 protocol](v3-event-path-protocol-r4.md) and [ADR-0047](../DECISIONS.md#adr-0047--staged-qualification-of-in-season-v2-free-sources-by-season-type) Stage R are unchanged.
- This stage never edits Stage R's frozen files, cohort, pins, limits or outcome rules. Stage R's verdict, whenever it runs, stands on its own.
- Neither verdict changes the other.

**Evidence class.** Experimental source-validation evidence only. It computes no model output and is not a model holdout. Protocol §7 applies unchanged.

## 1. What is held fixed

- **The adapter.**
  - `--event-source v3r4`, parser version `v3-live-events-2+v3-heave-1+v3-native-1-fallback+v3-r4-1`.
  - The adapter modules and rebuild, check and row functions are byte-identical to the Stage R registration commit `a0070cf`, or to its pin commit.
  - **The entry point cannot be.** The frozen `pilot.build_pilot` always calls `pilot_sources.load_snapshot`, and `pilot_check.check_build` calls `pinned_season`. Both accept only pinned Shufinskiy archive `Source` records and `CONDITIONAL_YEARS = (2025,)` ([feasibility §2.1](direct-capture-feasibility.md#21-the-frozen-build-path)).
  - **So Stage D needs a registration-level code path.** It is a new snapshot module and non-frozen copies of the build and check entry points, calling the frozen rebuild functions.
    - It must reproduce the frozen build's outputs byte for byte on exposed 2023–26 snapshots before registration.
    - It is reviewed as part of this registration.
    - Until that is demonstrated, the claim that the frozen build accepts direct-route inputs is Inferred and unverified.
- **The limits.** R1–R8 exactly as in protocol §4, with the same tiering and quarantine rules. They are computed by the unchanged `scripts/v3_r4_verdict.py --stage regular`.
- **The runs.** Runs 2–9 of protocol §4, on the Stage D snapshot.
- **Corroboration.** The same two sources as Stage R, downloaded and hashed after the box logs:
  - C1, Bill Mill `game_rotations` season 2027;
  - C2, Bentes `pbp_regular_2027`, in its first version updated at least one day after the Stage D cutoff.
- **Single shot.** One complete run stands. A crash before any output allows one rerun at the same commit. A failed check is a result.

## 2. Gate 0: source access (must pass before any 2026–27 value is read)

Stage D starts only after the maintainer records each of the following:

1. **An approved byte route for each Shufinskiy-replaced input.** The inputs are `nbastatsv3` (V3), `cdnnba` (liveData) and `shotdetail`.
   - The route must comply with NBA terms and robots policy. `www.nba.com/robots.txt` disallows Anthropic agents, so no agent captures from NBA hosts.
   - Candidates include:
     - maintainer-operated, non-agent capture;
     - a permitted mirror of native bytes. Bill Mill's bundles carry V3 and box only. ADR-0049 authorizes its existing exposed-season private research use. Standing 2026–27 byte use requires explicit acceptance of its routing posture, written publisher permission or terms, and exclusion of same-byte C1 evidence from independent R5/R8 corroboration.
2. **liveData coverage.**
   - **Why it is required.** Without liveData the frozen fallback accepted about 86–87% of games in development, below R2's 97% ([feasibility §verdict](direct-capture-feasibility.md#verdict)).
   - **The check.** A metadata-only check (HTTP status and byte counts, no values) must show the approved route returning liveData for at least 97% of the expected cohort.
   - **Otherwise** Stage D does not start.
3. **The shot input.**
   - **Default.** Native `shotchartdetail` result sets.
   - **Alternative.** #259 compared 151 exposed games, including every game with a measured shot-input difference, and found byte-identical pilot and RAPM outputs. ADR-0049 permits V3-derived shots in a separately registered path whose outputs do not depend on those coordinates. Revalidate any path that reads coordinates, shot type or heave flags. Stage D still needs to pin its chosen shot input and validate its own build entry point.
4. **The crosswalk.**
   - `scripts/direct_capture_crosswalk.py` is frozen at registration. It is extended, before freezing, to write archive-form `tar.xz` files from native bytes.
   - They are read through the **new** snapshot module and build entry point of §1. `pilot_sources.py` and the other Stage R frozen files are not edited.
   - **Equivalence test, per feed.** Before freezing, the extended writer must reproduce the pinned exposed-season archive rows exactly as text, as ordered lists keyed on `actionId` (V3) or `actionNumber` (liveData).
     - It must do so for every exposed game whose native bytes the approved route supplies, and for at least 30 games per feed.
     - **The spread is mechanical.** At least 3 games from each calendar month of the exposed regular season (2025–26: October through April). Within each month, take the lowest game IDs the route supplies. If the route supplies fewer than 3 games for any month, Gate 0 fails.
     - **liveData is mandatory**: without a liveData equivalence pass, Gate 0 fails.
     - Native V3 archive-form text and order matched for three games (1,608 rows). This is below the per-feed gate. Native liveData and shot archives still lack a passing crosswalk. If the registration selects the separately approved V3-derived shot path, its build-equivalence evidence is distinct from native shot archive equivalence.

## 3. Sources and pins

- **Raw captures.**
  - **What is kept.** Every native response, stored immutably with its retrieval UTC instant, URL, HTTP status, response headers, SHA-256 and byte count.
  - **The log.** A capture log of every request, including failures.
  - **Location.** `data/raw/2026-27/issue-219-direct-v1/`, gitignored.
- **Finality.** A game is captured only when:
  - its liveData box `gameStatus` is final, where the route provides it;
  - at least 6 hours have passed since its last `timeActual`. In development no liveData edit came later than 2.04 h, but that is a lower bound on liveData edits only ([feasibility §1.4](direct-capture-feasibility.md#14-availability-and-finality)).
  - **The capture used.** The last capture made at least 48 hours after the game's **last action**: its final `timeActual`, or for a route without liveData, the box's game end.
    - The game's date is not the anchor: counting from it would leave only about 29–36 hours after the final action for late games.
    - The 48 hours is an **Inferred working assumption**. It is modelled on Bill Mill's two-day refetch policy. No NBA correction window for V3, box or stats has been measured or documented.
    - The registration must say so, and report any byte change between successive captures of a cohort game.
    - **This is the finality capture.** Stage D and every `qualified_daily` batch are built only from finality captures. Corroboration versions must also postdate the batch's latest finality capture ([feasibility §4](direct-capture-feasibility.md#4-corroboration-latency-and-admission-semantics)).
    - So a night's games are admitted on D+3 at the earliest, about 57–60 hours or more after the night's last game. They are never admitted before 48 hours.
- **Archive-form files.** Generated deterministically from the raw captures by the frozen crosswalk, then hashed.
- **Pin commit.** One commit after registration and before run 1. It contains only data:
  - the raw manifest digest;
  - the archive-form file digests;
  - the box-log and corroboration digests;
  - the cohort file digest.

  It has the same fresh-context review rule as protocol §3.3.

## 4. Cohort and denominator

**The expected denominator.**
- Box-log regular-season games (`002` prefix), using Bill Mill `team_game_logs` season 2027, `game_id` and `game_date` only. The cohort rule is the same as `scripts/v3_r4_cohort.py` with the regular-season margin of one day and a minimum of 300 games.
- A cohort game the route did not capture stays in the cohort, quarantines and counts against coverage.
- The 2026–27 regular season has 1,230 games, from 30 teams × 82 games ÷ 2 (Documented schedule format). A 300-game cohort is about 4 weeks of games (Inferred).
- **Independence of the denominator.**
  - If the V3 route is the Bill Mill mirror, the box logs and the V3 bytes share a publisher.
  - The registration then also requires a cross-check of the cohort's game IDs against the Bentes `pbp` `game_id` set, reading that field only before run 2. A difference fails closed.
  - **Option I.** Reading Bentes `game_id` before run 2, for games inside Stage R's eventual cohort, is itself part of that option's §3.3 deviation (below).

**Cohort options. The maintainer chooses one before registration.**

- **Option E (recommended; disjoint by construction).**
  - **When.** Stage D waits until Stage R's run 9 is complete and its verdict is recorded, not merely until its pin commit fixes Stage R's cutoff `C_R`.
    - That keeps Stage R's §3.3 read restriction intact: no other 2026–27 field is read by anyone before Stage R's run 2.
    - It also keeps any Stage D activity out of Stage R's runs.
  - **The cohort.** Every box-log regular-season game dated after `C_R` and on or before `C_D`. As in `scripts/v3_r4_cohort.py`:
    - `C_D` is the latest box-log date of any game the route has captured, minus one day.
    - Every box-log game in the window stays in the cohort. An uncaptured game quarantines and counts against coverage.
    - The cohort needs at least 300 games.
  - **Exposure.** These games are Stage R's unexposed remainder, so no game is read by both stages.
  - **If Stage R passes,** Stage D's pass qualifies the direct route for the §6 batch operation of later games (#167). That removes archive dependence for daily refresh.
  - **If Stage R fails,** the remainder is also what a new adapter registration would want. The maintainer must then rank the two uses before either reads it. **Absent a recorded maintainer ranking, Stage D does not start.**
  - **What it does not remove.** Dependence for the *first* qualification.
- **Option I (archive-independent; an explicit deviation from frozen r4 §3.3).**
  - **When.** Stage D runs as soon as Gate 0 passes.
  - **The cohort.** The first 300 or more regular-season games under the cohort rule, with `C_D` defined as above.
  - **Why it is a deviation.** Frozen r4 §3.3 says that before run 2 no other field of any 2026–27 file is read. That covers every 2026–27 file, not only Stage R's own.
    - Stage D's runs 2–9 would read, for games that will very likely fall inside Stage R's eventual cohort:
      - the direct-captured V3, liveData and shot values;
      - the Bill Mill 2027 box logs, beyond `game_id` and `game_date`;
      - C1 `game_rotations` 2027;
      - C2 Bentes `pbp_regular_2027`.
    - Its denominator check would also read Bentes `game_id` before Stage R's run 2.
    - All of that would happen before Stage R's run 2.
  - **What it requires.** This option is admissible only if the maintainer approves it **as a deviation from the frozen Stage R protocol**, recorded in an ADR before any read. The deviation must be reported with Stage R's result.
  - **What the ADR must record.**
    1. **The deviation itself.** The exact 2026–27 files and fields Stage D reads, and the dates read, relative to Stage R's run 2.
    2. **Stage R otherwise stays frozen and mechanical.** It keeps its trigger, cohort, pins, single shot, limits and outcome rules. Neither stage may change the adapter or its limits.
    3. **Both verdicts are reported.** If they disagree on a shared game, the disagreement is reported as source evidence and neither verdict is revised.
    4. **The residual risk.** Stage R's cohort is no longer unexposed: the project will have read its values before Stage R's run 2.
  - **Dropping it.** If the maintainer does not accept this deviation, Option I is dropped and only Option E remains.
- **Rejected: a calendar split.** Such as: Stage D takes games from date S onward. Stage R's cohort is every game up to an archive cutoff that is not yet known, so no fixed date keeps the two disjoint (Inferred).

## 5. Strata and reporting

- Every game carries a source stratum, `direct_maintainer_capture` or `mirror_billmill`, in addition to the protocol §1 strata.
- Report:
  - coverage and quarantine reasons by stratum;
  - capture failures by endpoint;
  - games where liveData was missing (`no_livedata`);
  - **the lineage note.**
    - **The Bill Mill mirror.** Bill Mill's `rotations.py` builds C1 from the same raw bundles. So if V3 comes from the mirror, V3, box, denominator and C1 all come from one pipeline, and C1 is a separate implementation over the *same* bytes.
    - **CDN liveData.** CDN-captured liveData shares its upstream with C2, since Bentes's 2025–26+ columns derive from the CDN feed.
    - **Independent corroboration.** ADR-0049 excludes C1 from independent R5/R8 corroboration for any game whose V3 or box bytes came from the Bill Mill mirror. The registration must identify eligible evidence for those gates and state the remaining shared lineage. If that evidence is missing, the gate fails closed.
- Every quarantined possession is listed with its digest, as in Stage R.

## 6. Outcome rules

- **Pass.** Stage D's T2 games, minus quarantined possessions, are admitted to the conditional research pipeline at `conditional_t2`, with direct-route provenance.
  - Under Option E, later batches may then be admitted under §6 batch gates on direct captures.
  - Admission semantics for batches follow the approved choice between `provisional` and `qualified_daily` ([feasibility §4](direct-capture-feasibility.md#4-corroboration-latency-and-admission-semantics)).
- **Fail.**
  - Nothing is admitted from Stage D, and the adapter is not retuned on its cohort.
  - Stage R, and any admission it makes, is unaffected.
- **Playoffs.** Excluded. Stage P stays as frozen.
- **Unchanged.** #42, #44, canonical promotion and #166's `development_exposed` admission conditions under ADR-0047.

## 7. Open items to settle before freezing

- **Gate 0.** The decisions of Gate 0 and the choice between Options E and I.
- **Crosswalk validation.** The exact equivalence test for liveData once a route exists. Its list and boolean text forms are Inferred from archive values.
- **Shot input.** Native `shotchartdetail`, or a separately developed V3 mapping.
- **Snapshot module and entry points.**
  - The new snapshot module's manifest fields. They must mirror `pilot_sources.Snapshot`, with the publisher set to the approved route.
  - The non-frozen build and check entry points.
  - Their byte-for-byte equivalence with the frozen build on exposed 2023–26 snapshots.
- **Recurring collection.** Approval of any capture schedule.


## Gate 0 status, 2026-12-01

The ten verified hourly #255 receipts from 20:00 UTC on November 30 to 05:00 UTC on December 1 contained no target errors or registered NBA archive filenames. The untruncated public Shufinskiy datasets tree `6a5103760a38c19bb4413c9b616e46fe7288f8f2` independently showed none of Stage R's three registered regular-season archives. These are publisher metadata observations. The monitor remains scheduled through December 13 UTC.

| Checkpoint | Evidence needed to proceed |
| --- | --- |
| Capture and normalization | Approved byte route for V3 and mandatory liveData, measured metadata coverage of at least 97%, a pinned shot-input choice and the exposed-season normalization and build-equivalence checks in §2. |
| Registration and immutable pin | Record the approved cohort option and source lineage, resolve R5/R8 corroboration under ADR-0049, independently review and merge the registration, then make the separate immutable input pin with clocks and digests. |
| Validation and handoff | Run the frozen applicable R1–R8 gates once on the registered cohort. Publish the exact eligible rows and source scope if it passes. #166's 2025–26 admission remains governed by its separate ADR-0047 conditions. |

The monitor measures publisher timing and archive presence. It provides neither the approved liveData byte route nor evidence that the route covers the required games. Stage D remains a draft.
