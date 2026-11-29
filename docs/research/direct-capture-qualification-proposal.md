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
  - The build and its checks are byte-identical to the Stage R registration commit `a0070cf`, or to its pin commit.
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
     - a permitted mirror of native bytes. Bill Mill's raw bundles carry V3 and box only.
2. **liveData coverage.**
   - **Why it is required.** Without liveData the frozen fallback accepted about 86–87% of games in development, below R2's 97% ([feasibility §verdict](direct-capture-feasibility.md#verdict)).
   - **The check.** A metadata-only check (HTTP status and byte counts, no values) must show the approved route returning liveData for at least 97% of the expected cohort.
   - **Otherwise** Stage D does not start.
3. **The shot input.**
   - **Default.** Native `shotchartdetail` result sets.
   - **Alternative.** A V3-derived mapping, but only through a separate, earlier development record on exposed seasons; the 2025–26 rehearsal was inexact.
4. **The crosswalk.**
   - `scripts/direct_capture_crosswalk.py` is frozen at registration. It is extended, before freezing, to write archive-form `tar.xz` files from native bytes.
   - The frozen build then reads them through a **new** snapshot module. `pilot_sources.py` and the other Stage R frozen files are not edited.
   - **Equivalence test.** Before freezing, the extended writer must reproduce, field for field, the pinned 2025–26 archive rows for every exposed game whose native bytes the approved route can supply.
     - For V3 that was already shown on 3 games (1,530 / 1,530 rows).
     - liveData is unverified.

## 3. Sources and pins

- **Raw captures.**
  - **What is kept.** Every native response, stored immutably with its retrieval UTC instant, URL, HTTP status, response headers, SHA-256 and byte count.
  - **The log.** A capture log of every request, including failures.
  - **Location.** `data/raw/2026-27/issue-219-direct-v1/`, gitignored.
- **Finality.** A game is captured only when:
  - its liveData box `gameStatus` is final, where the route provides it;
  - at least 6 hours have passed since its last `timeActual`. In development no liveData edit came later than 2.04 h ([feasibility §1.4](direct-capture-feasibility.md#14-availability-and-finality)).
  - The capture used is the last one made at least 48 hours after the game's date, so that it covers Bill Mill's documented two-day correction window.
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

**Cohort options. The maintainer chooses one before registration.**

- **Option E (recommended; disjoint by construction).**
  - **When.** Stage D waits for Stage R's pin commit, which fixes Stage R's cutoff `C_R`.
  - **The cohort.** Every box-log regular-season game dated after `C_R` and on or before `C_D`. `C_D` is the latest date for which the route has captured every game, minus one day. The cohort needs at least 300 games.
  - **Exposure.** These games are Stage R's unexposed remainder, so no game is read by both stages.
  - **If Stage R passes,** Stage D's pass qualifies the direct route for the §6 batch operation of later games (#167). That removes archive dependence for daily refresh.
  - **If Stage R fails,** the remainder is also what a new adapter registration would want. The maintainer must then rank the two uses before either reads it.
  - **What it does not remove.** Dependence for the *first* qualification.
- **Option I (archive-independent; overlap explicitly justified).**
  - **When.** Stage D runs as soon as Gate 0 passes.
  - **The cohort.** The first 300 or more regular-season games under the cohort rule, with `C_D` defined as above.
  - **The overlap.** These games will very likely fall inside Stage R's eventual cohort. This option is admissible only with an ADR that the maintainer approves before any read.
  - **What the ADR must record.**
    1. Direct-capture files are not Stage R inputs. Stage R's §3.3 read restriction covers its own archive, box and corroboration files, and Stage R still reads none of them before its run 2.
    2. Stage R remains frozen and mechanical, and keeps its trigger, cohort, single shot and outcome rules. Neither stage may change the adapter or its limits.
    3. Both verdicts are reported. If they disagree on a shared game, the disagreement is reported as source evidence and neither verdict is revised.
    4. The residual risk is stated: Stage R's cohort is no longer unexposed in the literal sense of "never read by this project", only by Stage R.
- **Rejected: a calendar split.** Such as: Stage D takes games from date S onward. Stage R's cohort is every game up to an archive cutoff that is not yet known, so no fixed date keeps the two disjoint (Inferred).

## 5. Strata and reporting

- Every game carries a source stratum, `direct_maintainer_capture` or `mirror_billmill`, in addition to the protocol §1 strata.
- Report:
  - coverage and quarantine reasons by stratum;
  - capture failures by endpoint;
  - games where liveData was missing (`no_livedata`);
  - the lineage note: if V3 comes from the Bill Mill mirror, C1 (Bill Mill rotations) is a separate implementation over the *same* bytes. That still meets ADR-0044 T2 (separate implementations, shared lineage), but it is weaker than for Stage R.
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
- **Snapshot module.** The new snapshot module's manifest fields. They must mirror `pilot_sources.Snapshot`, with the publisher set to the approved route.
- **Recurring collection.** Approval of any capture schedule.
