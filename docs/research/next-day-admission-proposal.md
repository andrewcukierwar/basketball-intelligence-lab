# DRAFT — NOT REGISTERED: next-day admission tiers for current-season possession data

> **Status: DRAFT for [#255](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/255). Not registered, not frozen, not approved.** It authorizes no capture, no recurring collection, no read of a 2026–27 value and no model use. Registration needs, in this order:
> 1. the maintainer decisions in §8;
> 2. an accepted ADR amending ADR-0040's `strict_rolling` finality rule and ADR-0041 for versioned, non-final data (§8 item 0). ADR-0048's implementation notes require it before any use of a preliminary next-day tier;
> 3. an independent review of a frozen version of this file, consistent with that ADR;
> 4. merge of that version, which is the registration commit.

**Basis.** [ADR-0048](../DECISIONS.md) did not adopt a universal 48-hour finality rule. Under it, a prospective forecast may use the data version available at prediction time if that version passes its registered gates and is stored immutably. Later corrections create new revisions and never rewrite earlier forecasts. ADR-0048 names three tiers: preliminary-versioned, reconciled and finalized. This draft defines them from the measurements in [possession revision behavior](possession-revision-behavior.md), not from an assumed 48 h.

**Conflict with accepted ADRs (Inferred).** Tier 1 is not consistent with ADR-0040 and ADR-0041 as accepted:
- **ADR-0040.** Under `strict_rolling`, a live capture counts only if the source marks its content final. Tier 1 admits a version that is explicitly non-final, on a 3 h capture floor and V1 instead (§4.1), and it can reach forecasts after V1.
- **ADR-0041.** It defines refuse-and-record for whole refresh artifacts. This draft adds per-game versions, a game-level `revisions.jsonl`, re-gating of new versions and withdrawal from `conditional_t2` (§3, §5), which ADR-0041 does not cover.
- **So** ADR-0048's implementation note applies: a future ADR amending ADR-0040's `strict_rolling` finality rule and ADR-0041 must be accepted before any use. That ADR is a precondition of registration (§8 item 0). Tier 2 is also non-final, and tier 3 becomes final only through F-a or F-b, so the amendment must cover tiers 1 and 2 and the F-a/F-b finality rule.

**Evidence class.** Original (policy design). Its numeric choices are Inferred from Experimental measurements on exposed 2025–26 data.

## 1. What does not change

This draft adds tiers *on top of* the existing quality gates and relaxes none of the gates listed below. It does change the finality and revision rules of ADR-0040 `strict_rolling` and ADR-0041, which is why the amending ADR is a precondition (§8 item 0).

- **The r4 protocol.**
  - The frozen [revision-4 protocol](v3-event-path-protocol-r4.md), with its Stage R, Stage P, cohort, pins and outcome rules, is unchanged.
  - Its R1–R8 limits are unchanged. So is the 97% coverage floor of R2 and R8.
  - So are its §6 batch gates and suspension rules.
- **ADR-0044.** The tiers T1–T4, quarantine and hard requirements are unchanged.
- **ADR-0047** and the order of qualification.
  - No tier here applies to a byte route that has not qualified. Qualification means Stage R passing, or a separately registered and passed alternative such as Stage D.
  - No tier applies to a season type that has not qualified.
- **ADR-0048.** No agent requests an NBA host. A byte route is the one the maintainer approved.
- **Other work.** The #44 box-only shadow (registration, denominator and receipts), the #42 holdout, and every frozen protocol and verdict are unchanged.

## 2. Evidence the tiers are built on (from the measurement report)

| Finding | Value | Class | Used for |
| --- | --- | --- | --- |
| liveData edits after the last action | at most 2.04 h, in 1,230 games, including 902 games captured a week or more later | Experimental | Tier 1 capture floor (§4.1 P1) |
| V3 and box, a capture about 1 h after the game vs one 8 h to 84 days later (archive mtimes, upper bounds) | 0 of 22 games changed; 95% upper bound about 14% | Experimental | Tier 1 is allowed, but only after prospective validation (V1) |
| Shot detail, substantive changes after an early (< 24 h) capture | 4 of 52 game pairs (7.7%); 1 row added | Experimental | Shot-derived fields are provisional in tier 1 (P5) |
| Shot detail, substantive changes when the earlier capture was 1–4 weeks old; at least 30 days old | 3 of 1,070; 0 of 2,529 (display names changed only) | Experimental | Finalization horizon (§4.3) |
| Latest substantive change | between about 617 h and 975 h (26–41 days) | Experimental | Finalization horizon of 45 days |
| Score changes, any comparison | 0 | Experimental | |
| liveData archive vs Bentes copy | 60 of 555,376 non-substitution actions differ, in 27 games; no score field | Experimental, undated | Tier 2 corroboration, not tier 1 |

**Falsification (from #255).** If revisions that change possession, lineup or score outcomes are common after the next-day point, tier 1 stays provisional. These data do not show that. But the V3 sample is small, so tier 1 needs its own prospective validation gate (V1) before any forecast may use it.

## 3. Versions, revisions and the availability clock

1. **Capture.**
   - **What is stored.** One retrieval of one feed for one game or batch: raw bytes stored once, never overwritten, with its retrieval UTC instant, URL or route, HTTP status, SHA-256 and byte count. A failed retrieval is logged too.
   - **Where.** In a new private directory per registration, never committed.
2. **Version.**
   - **Definition.** A game's version is the tuple of content digests, after the frozen crosswalk, of every input the build reads for that game:
     - V3 rows;
     - liveData rows, where present;
     - shot rows;
     - team-box and player-box rows.
   - **The rule.** Two captures with equal digests are the same version. A capture with any different digest starts a **new version**.
3. **Availability.**
   - **When a version becomes available.** At the retrieval instant of the capture that completes it. A version is visible to an origin only if it was available strictly before the origin's cutoff. That keeps `strict_rolling`'s strict-before-cutoff timing but drops its requirement that the source mark the content final. As accepted, ADR-0040 would refuse a tier-1 version, so this rule takes effect only through the amending ADR (§8 item 0).
   - **What a forecast uses.** The latest version visible at its cutoff whose tier the model's registration admits.
4. **Revision record.**
   - **When.** Every new version of an already-versioned game appends a record to an append-only `revisions.jsonl`, as in ADR-0041.
   - **Contents:**
     - game;
     - old and new version digests;
     - the old version's tier;
     - the fields changed, by feed and column;
     - whether the change touches a possession boundary, offense ownership, a lineup, a period or final score, minutes or plus-minus. Those are ADR-0044's hard requirements.
5. **Earlier forecasts are never rewritten.**
   - **The rule.** A forecast or refresh artifact records the version digest and tier of every game it used, in its resolution digest (ADR-0040). A later version never changes that artifact.
   - **What a later version affects.** Only origins whose cutoff follows its availability. A different artifact for an already-published origin is refused and recorded (ADR-0041).

## 4. The three tiers

Each game version carries exactly one tier label. A version can be promoted, from 1 to 2 to 3, without changing its digest. A new version starts again at tier 1 and must pass every gate again.

### 4.1 Tier 1 — `preliminary_versioned` (next-day forecasting, after separate validation)

A version is tier 1 when all of P0–P5 hold:

- **P0. Qualified route.** The byte route and season type have qualified (§1). Otherwise no game is tier 1.
- **P1. Capture timing.** The version's capture was retrieved at least **3 h** after the game's last action. That is the final liveData `timeActual` where present, or else the box's game end.
  - **Why 3 h (Inferred).** It is 1.47 times the longest measured liveData edit lag (2.04 h), and later than every sampled early V3 capture that matched later captures (0.3–2.2 h). The 3 h value itself is a design choice, not a measurement.
  - **And the box must be final.** The publisher's box logs list the game as final: it has a team game-log row with points for both teams.
- **P2. Batch gates without corroboration.**
  - The version, built in its batch exactly as r4 §6 runs 1–9, passes R1, R2 (including the unresolved-possession limit), R3 and R4, each exactly as registered.
  - It reconciles with the box on final and period scores, player minutes and plus-minus. These are ADR-0044's hard requirements.
- **P3. Tier cap.** R5, R6 and R8 need corroboration that is not yet available. So a tier-1 version is at most ADR-0044 **T3**, and is labelled `preliminary_t3`. It is **not admitted** to the conditional research pipeline at `conditional_t2`.
- **P4. Quarantine.** Possessions quarantined by R2 or R3 stay quarantined. Tier 1 never un-quarantines anything.
- **P5. Shot fields provisional.** Fields derived from shot detail (location, distance) carry `shot_provisional = true` until tier 2, because 7.7% of early shot captures later changed. Possession rows come from V3 and are not affected by this flag.

**V1. Prospective validation before any use (the "separate validation" of ADR-0048).** No forecast may use a tier-1 version until V1 passes.

- **The measurement.**
  - **The cohort.** The first 300 or more tier-1 games of the season, in date order, the same size as the r4 cohort minimum.
  - **The re-capture.** Each game is captured again through the same route at its tier-2 point and again at about 7 days. That needs the recurring capture approval in §8.
  - **What is compared.** Each re-capture's version with the tier-1 version.
- **The limits.** V1 passes if, among the cohort:
  - **Scores.** No game changes a period or final score. Limit: 0.
  - **Possession outcomes.** At most 1.0% of games change a possession boundary, offense ownership, a lineup, minutes or plus-minus.
  - **Re-built gates.** No game's re-built version fails a gate its tier-1 version passed.
- **If V1 fails.** Tier 1 stays provisional. Versions are still recorded, but no forecast uses them, and the failure is reported. Re-validation needs a new registration.
- **Ongoing check.** After V1 passes, the revision record is summarized weekly. If the trailing 4-week share of tier-1 games with a possession-relevant later change exceeds 1.0%, or any score changes, tier-1 use stops pending a reviewed report, like the r4 §6 suspension.

**Permitted uses after V1.**
- Only a model registration that names tier 1, registered before its outcomes (for example #167's possession-informed shadow), may read tier-1 versions. It must record the version digests it used.
- Never #44's box-only denominator.
- Never the training or calibration data of a reported model (§4.3).

### 4.2 Tier 2 — `reconciled` (higher-confidence model updates)

A version is tier 2 when it is tier 1 (V1 not required) and all of R-a to R-c hold:

- **R-a. Every r4 §6 batch gate.** R1–R4, R5 and R6 with the corroboration files covering the batch, R7 applied cumulatively, and R8 at ADR-0044 T2. Each is exactly as registered.
- **R-b. Corroboration postdates the version.** That keeps the check independent of the version's own timing.
  - **C1.** The Bill Mill version comes from a full run (12:43 or 16:43 UTC) that started after the version's capture.
  - **C2.** The Bentes asset's `updated_at` is later than the capture.
  - Both versions are pinned by digest.
  - **If V3 or box bytes come from the Bill Mill mirror,** the lineage rule of the [measurement report §6](possession-revision-behavior.md#6-bill-mill-raw-mirror-permitted-use-and-shared-lineage-limits-adr-0048-item) applies: C1 does not count as independent, and T2 needs C2 plus box reconciliation from outside the mirror.
- **R-c. The version is current.** No later version of the game was available when the gates ran.

**What tier 2 gives.**
- **Admission.** The version is admitted at `conditional_t2` (ADR-0047, r4 §6).
- **Shot fields.** `shot_provisional` is cleared only if a capture at least 24 h after the last action has the same shot digest. All 5 early build-field shot changes were seen in captures of 37.6 h or less.

**Expected latency (Inferred).**
- **The timeline.**
  - The night's last games end around 05:00–06:00 UTC on D+1, so their tier-1 captures fall from about 08:00–09:00 UTC.
  - Bill Mill's full runs at 12:43 and 16:43 UTC on D+1 both start after those captures.
  - Bentes updated at 12:48 UTC on 2026-11-30 and at 14:08 UTC on 2026-11-29.
- **So** a game can be tier 2 from about 13:00–17:00 UTC on D+1. That is about 7–12 h after the night's last game, against D+3 under the 48-hour draft of #214.
- **That assumes the D+1 Bentes update already includes the night's games.** That is not measured (#214 §4), and it could be D+2.
- **The monitor (§5 of the report) measures the update times.** If C2 lags a day, tier 2 waits; the batch rule "wait until corroboration covers it" is unchanged.

### 4.3 Tier 3 — `finalized` (training and research archives)

A version is tier 3 when it is tier 2 and either F-a or F-b holds:

- **F-a. Quiet horizon.**
  - A re-capture made at least **45 days** after the game's last action has the same version digest.
  - **Why 45 days (Inferred).** The latest substantive change measured was between 26 and 41 days. There was no substantive change when the earlier capture was at least 30 days old; only display names changed. So 45 days covers the observed range with a margin.
- **F-b. Season archive.**
  - The game's version equals its content in a pinned post-season snapshot of the same feeds, such as the archive's season-final release, and that snapshot is at least 45 days after the game.
  - That snapshot is then the version's retrospective pin (ADR-0040 `retrospective`).

**If a later version differs.**
- The new version re-enters at tier 1 and must pass every gate again.
- The old version keeps its record. Forecasts made with it stand.
- **Training.**
  - The training and calibration sets of any reported model use only tier-3 versions, or the season's retrospective pins.
  - A registration may use tier 2 only if it says so before its outcomes and reports that its inputs could still change.

## 5. Tier transitions when a later version arrives

| Later version changes… | Effect |
| --- | --- |
| No compared field (same digest) | None; the version can be promoted |
| Only shot display names or shot action type | New version at tier 1; the old version keeps its tier for forecasts already made |
| Shot location, a shooter, or a shot row | As above, and the change is counted in V1 and in the weekly summary |
| A possession boundary, ownership, lineup, minutes, plus-minus, or a score | As above. A tier-2 game is withdrawn from `conditional_t2` until its new version passes. The change is counted in V1 and the weekly check, and can suspend tier-1 use (§4.1) |

Nothing is deleted or overwritten in any row.

## 6. Comparison with the #214 draft semantics

| | #214 draft (`provisional`, `qualified_daily`) | This draft |
| --- | --- | --- |
| Finality | 48 h after the last action, assumed | Not final. Tier 1 needs a 3 h capture floor (Inferred from the measured liveData ≤ 2.04 h), V1 prospective validation and the amending ADR |
| Next-day status | `provisional`: counts only, never used | Tier 1: usable by a pre-registered model only after V1 passes |
| Admission | D+3, at about 57–60 h | Tier 2 from about D+1 13:00–17:00 UTC, if C1 and C2 cover the batch |
| Revisions | quarantine and readmit | New version, re-gated. Old forecasts never rewritten. Tier-2 withdrawal on hard-field change |
| Gates | r4 §6 unchanged | r4 §6 unchanged |

## 7. Registration-level code (to be written and reviewed with the registration)

- **A version store.**
  - Immutable captures and per-game version digests.
  - The `revisions.jsonl` append, extending `bil.refresh_sources` captures.
- **A tier resolver.** Implements P0–P5, R-a to R-c and F-a or F-b. Its unit tests include synthetic late revisions in each class of §5.
- **The V1 job.** It recaptures through the approved route, writes a V1 report against the registered limits, and produces a weekly revision summary.
- **No changes to frozen files.** It uses the non-frozen build entry point of [#214 §2.1 (b)](direct-capture-feasibility.md#21-the-frozen-build-path).

## 8. Decisions needed before registration

0. **An ADR amending ADR-0040 and ADR-0041.** Required by ADR-0048's implementation notes before any use of a preliminary next-day tier. It must:
   - define how a non-final, versioned game resolves for an origin, replacing `strict_rolling`'s finality requirement for registrations that admit tiers 1–3 (§3 item 3);
   - extend refuse-and-record to per-game versions, the game-level `revisions.jsonl` and tier-2 withdrawal (§3 items 4–5, §5);
   - leave `strict_rolling` unchanged for every registration that does not name these tiers, including #44.
   This draft cannot be registered until that ADR is accepted.
1. **The byte route.** An ADR-0048 decision, and the Bill Mill mirror recommendation of [report §6](possession-revision-behavior.md#6-bill-mill-raw-mirror-permitted-use-and-shared-lineage-limits-adr-0048-item). Without an approved route, no tier exists.
2. **Recurring capture for V1 and finalization.** Re-captures at the tier-2 point, at about 7 days and at 45 days. This is recurring collection and needs its own approval, which the metadata monitor does not grant.
3. **The numeric limits.**
   - The 3 h floor.
   - V1's 300 games, its 0 score changes and its 1.0% possession-change limit. That limit is loose: a cohort at the limit, 3 of 300 games, has a 95% upper bound of about 2.9% on the true rate. Whether that is acceptable, or whether V1 needs a larger cohort or a lower limit, is a maintainer decision.
   - The 45-day horizon.
   - The 24 h shot check.
4. **Tier-1 use.** Whether any registration (for example #167's possession-informed shadow) will use tier 1 at all, or start at tier 2.
5. **The monitor's 14-day schedule** in [report §5](possession-revision-behavior.md#monitor-schedule-proposal-not-installed), to measure C1 and C2 latency before the tier-2 latency claims are registered.
