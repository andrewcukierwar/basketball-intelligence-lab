# Architecture and Research Decisions

Maintain append-only decision records. Each entry should identify the date, status, alternatives, justification, implementation link and validation evidence.

Additional record: [ADR-0014, prior-centered RAPM](decisions/0014-prior-centered-rapm.md).

Additional record: [ADR-0015, dated RAPM clock and decay](decisions/0015-dated-rapm-clock-and-decay.md).

## ADR-0001 — Methodology replication rather than output imitation

**Date:** 2026-11-22  
**Status:** Accepted

**Decision:** Recreate EPM-like components using basketball data and independent RAPM; never fit models or tune hyperparameters to Dunks & Threes EPM ratings.

**Why:** This project is research into the methodology, including strengths and weaknesses, rather than reverse-regression to a commercial output.

**Consequence:** Achieving numeric agreement is secondary to method fidelity and generalization. External benchmarks are diagnostic only and subject to usage permissions.

## ADR-0002 — Start with data quality and ordinary RAPM

**Date:** 2026-11-22  
**Status:** Accepted

**Decision:** Complete a reliable one-season possession/lineup dataset and independently validated zero-prior RAPM before implementing SPM/Estimated Skills or applications.

**Why:** Possession reconstruction and regression signs/constraints can silently corrupt advanced models.

**Consequence:** The initial repo contains no speculative production ratings, API or frontend.

## ADR-0003 — Local-first, modular Python

**Date:** 2026-11-22  
**Status:** Provisional

**Decision:** Python 3.11+, uv, Parquet, DuckDB, Polars and SciPy sparse modeling; simple tests and CI first.

**Why:** Broad scientific ecosystem and efficient local experimentation.

**Revisit when:** Benchmarking demonstrates a concrete computational or storage bottleneck.

## ADR-0004 — 2022–23 source and reconciliation candidates

- **Date:** 2026-11-23
- **Status:** Provisional
- **Evidence class:** Original BIL decision based on published source metadata.

**Decision:** Use Bentes event Parquet as the leading source-of-record candidate for the 2022–23 pilot. Use official NBA box scores as the score and minutes reference. Compare lineup and possession reconstruction with `pbpstats` on permitted, compatible per-game NBA JSON. Compare events separately with the pinned Shufinskiy NBA Stats V3 CSVs. Consider ESPN-derived events for a separate feed comparison if use is permitted.

**Evidence:** Regular-season and playoff assets exist for the Bentes event, stint and possession tables. GitHub supplies release asset IDs, sizes and digests. A pinned Shufinskiy revision contains separate NBA variants for the same season. Bentes's full field dictionary and exact upstream endpoint lineage are unavailable in its documentation. [Source audit](data-sources.md)

**Alternatives:** A Shufinskiy event archive supplies clearer feed-specific provenance and is the fallback candidate. Direct `nba_api` access requires endpoint-by-endpoint validation and repeatable capture. The Bentes companion tables can measure agreement with its own processing.

**Consequences:** Confirm acquisition and intended use, then verify file contents and reconcile the pilot before accepting a source of record. Score agreement and parser agreement measure different failure modes. Independent parser agreement can still share upstream data defects. [Issue #2](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/2) [Issue #5](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/5)

## ADR-0005 — Use archived player IDs for the 2022–23 event pilot

- **Date:** 2026-11-23
- **Status:** Provisional pilot selection. Supersedes ADR-0004's choice of leading event source.
- **Evidence class:** Original BIL decision based on file-level checks and observed parser behavior.

**Decision:** Use the pinned Shufinskiy NBA Stats V2 event archive for the 2022–23 pilot when permitted for the intended use. Reconcile to NBA.com box scores with Bill Mill's game logs as the machine-readable candidate and archived NBA Stats V3 final-period scores as a separate event-feed check. Cross-check BIL parsing with `pbpstats` using locally wrapped V2 events and matching shot charts. Use Bentes's processed data to investigate disagreements.

**Evidence:** The V2 archive covers the observed 1,230 regular-season and 84 playoff games and carries both participant IDs on substitution rows. Bentes lineups contain names and its possession scores fall short of event totals in 218 games. V3 final-period scores agree with Bentes event finals across the pilot. The offline stats parser loaded game samples for both season types after native CDN requests returned 403 in this environment. [Source validation](research/nba-source-validation.md)

**Consequences:** Define stable identity, chronology and duplicate handling in [issue #3](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/3). Official box-score and lineup reconciliation, ambiguous events, full parser coverage and intended-use permissions remain pilot acceptance work in [issue #5](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/5).

## ADR-0006 — Versioned game streams and evidenced availability

- **Date:** 2026-11-23
- **Status:** Proposed with the canonical data contract.
- **Evidence class:** Original BIL design.

**Decision:** Build stable provider-independent keys around verified NBA identities and use immutable game stream revisions for event, lineup and possession facts. Keep a scoring allocation ledger that can preserve accepted points outside possession totals. Use timestamped evidence for as-of availability and use NBA Eastern played dates for the daily game-agnostic EPM input boundary.

**Evidence:** The source audit found repeated event identifiers, differences in terminal score selection, Bentes possession totals below final scores, and recent archive timestamps that do not establish historical availability. [Source validation](research/nba-source-validation.md) [Canonical data contracts](data-contracts.md)

**Consequences:** The pilot must validate corrections and provenance before accepting a coherent game stream. Data used for historical reconstruction can be checked independently of a claim that an output was published at that time. [Issue #3](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/3) [Issue #5](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/5)

## ADR-0007 — Freeze R1 evaluation windows and score immutable forecasts

- **Date:** 2026-11-23
- **Status:** Proposed with the evaluation contract.
- **Evidence class:** Original BIL design.

**Decision:** Develop on history through 2022–23, validate on 2023–24 and 2024–25, and reserve 2025–26 for a registered historical holdout. Predict at the Eastern midnight origin using eligible revisions and transitive fit cutoffs. Freeze the update policy for the holdout and record separately timestamped prediction receipts for prospective claims. Scoring runs reference immutable forecast manifests by digest.

**Evidence:** The published EPM SPM windows end in 2022–23. The pilot uses recent archive snapshots whose timestamps do not establish historical publication of earlier revisions. The canonical contract provides explicit source visibility rules. [EPM methodology](research/epm-methodology.md) [Source validation](research/nba-source-validation.md) [Canonical data contracts](data-contracts.md)

**Consequences:** A strict rolling-origin result depends on dated source evidence. Retrospective replays state their availability limits, and registration protects holdout scores from model selection. Independent basketball outcomes, method fidelity and external EPM agreement remain separate claims. [Validation contract](validation-strategy.md) [Run manifest](run-manifest.md) [Issue #4](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/4)

## ADR-0008 — Archived V3 action order as the offline event-order fallback

- **Date:** 2026-11-23
- **Status:** Provisional pilot decision.
- **Evidence class:** Original BIL decision. The fallback point is documented parser behavior. The substitution of V3 order for data.nba.com order is inferred to be equivalent evidence, not documented as such.

**Decision:** When pbpstats 1.3.11 cannot repair rebound order and would request data.nba.com event order, use the pinned NBA Stats V3 action order of the same game. V3 `actionNumber` equals the V2 `EVENTNUM`. Order by `actionId` and keep the first occurrence of each event number. Apply it only when the V3 and V2 event-number sets are identical, recheck rebound order, and record a warning and a stratum for the game. Keep V2 file order as the primary order.

**Evidence:** The 79 games quarantined as `unresolved_event_order` all reached the parser's live fallback. With V3 order, 70 passed every existing check, including exact player plus-minus and minutes within 2,000 ms against the pinned boxes and V3 period scores. Nine stayed quarantined for other reasons. The 1,131 previously accepted games were unchanged in every output table. Using V3 order from the start instead of V2 recovered only 4 of 22 parser errors and 2 of 4 unsupported reorders, so it was not adopted. [Pilot guide](data-pilot.md) [Experiment log](experiment-log.md)

**Alternatives:** Keep the games quarantined. Request live data.nba.com order, which is unavailable in this environment and would break the offline, pinned build. Hand-edit event order, which the pilot does not allow.

**Consequences:** V3 and data.nba.com order may differ on same-clock ties. Cross-clock moves still quarantine the game, and reconciliation catches errors that change minutes, plus-minus or scores. An ordering error that changes none of those cannot be ruled out, so analyses should be able to report the `v3_event_order` stratum separately. [Issue #5](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/5)

## ADR-0009 — Resolve pilot anomalies at the narrowest evidenced scope

- **Date:** 2026-11-23
- **Status:** Provisional pilot decision.
- **Evidence class:** Original BIL design. The parser behaviors these rules replace are documented in pbpstats 1.3.11, and the clock truncation is observed in the pinned feeds.

**Context:** After ADR-0008, 113 of 1,314 games were quarantined. Most of those games had one local anomaly in an otherwise reconcilable game, and quarantining the whole game removed the most anomaly-prone games: overtime (53 of 79 regular-season games accepted), technical free throws, and same-clock substitutions. A whole-game quarantine was needed only when lineups, scores or minutes could not be established.

**Decision:** Keep every whole-game check, and resolve each anomaly only as far as the evidence allows:
1. **Period starters.** When events do not give five starters, try every candidate set and accept only one that alone passes all checks, or a set of candidates that all give an identical reconstruction. This replaces the parser's live box-score request.
2. **Possession labels.** Back-to-back possessions for one team, or a score that contradicts the recorded offense, mark those possessions `unresolved`. They leave the counted possessions, and their points stay in the ledger with the `unresolved` reason. This uses the contract's existing statuses.
3. **Credited lineups.** When only plus-minus fails, choose among the lineup states at the scoring event's clock. Accept the unique smallest set of up to three changes that reproduces the official box, or several that are indistinguishable at that clock. Actual lineups and minutes do not change.
4. **Clock precision.** The minutes tolerance adds 1,000 ms per player substitution at a truncated final-minute clock to the 2,000 ms base.
5. **Last-resort order.** Parse a failed game in archived V3 action order, keeping the cross-clock guard against V2.

**Evidence:**
- The accepted games rose from 1,201 to 1,290. All 84 playoff games are accepted, as are 78 of 79 regular-season overtime games.
- The 1,201 games accepted before are row-for-row unchanged.
- The independent output check passes.
- Marking a V3 substitution disagreement non-blocking, when V2 otherwise reconciles, recovered no games, so it was not adopted. [EXP-0002](experiment-log.md)

**Consequences:**
- Box minutes or plus-minus served as selection evidence in 49 accepted games: 31 starter inferences and 18 credit changes. For those games, the box checks confirm uniqueness rather than independent agreement. V3 period scores, the substitution signature and the structural invariants still apply.
- 54 possessions are unresolved.
- Every rule leaves a warning and a stratum, so analyses can exclude or compare these games.
- The remaining 24 quarantines are source conflicts that only manual adjudication could settle, which the pilot does not allow. [Pilot guide](data-pilot.md) [Issue #5](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/5)

## ADR-0010 — Pinned evidence feeds verify builds but do not feed them

- **Date:** 2026-11-23
- **Status:** Accepted for the pilot. The adjudication rules listed below are proposals.
- **Evidence class:** Original BIL design.

**Decision:** Pin archived data.nba.com, NBA liveData and pbpstats.com play-by-play, together with Bentes lineup stints, as a separate evidence snapshot, and compare every build with them. None of them changes acceptance or output.

**Evidence:**
- Lineups agree with Bentes on 99.97% of court time. The two disagreements longer than 2 seconds favor BIL against the official box.
- Possession offense agrees with data.nba on 99.99% of live-ball events in accepted possessions.
- Counted possessions equal pbpstats.com's in 1,257 of 1,290 games.
- V3 order equals data.nba order in all 87 games that used it.
- Every inferred starter set matches both Bentes and liveData's between-period substitutions.
- liveData and data.nba identify two games where V3's period score, and not V2, is wrong.

[External verification](data-pilot.md#external-verification)

**Caveat:** All the feeds derive from the NBA's event log, so agreement shows consistent archiving and parsing rather than external truth.

**Alternatives:** Use the feeds as build inputs immediately. That would turn independent checks into dependencies before their own defects were measured. data.nba and liveData share order numbers and so do not form two independent votes, and Bentes appears to correct lineups with box-derived data.

**Proposals for a later decision:**
1. Accept a V2 reconstruction when V3 alone disagrees on period scores and liveData and data.nba agree with V2. This recovers 2 games.
2. Label unresolved possessions from data.nba when every live-ball event in them agrees. This resolves 28 of the 54 possessions.
3. Derive period starters from liveData's between-period substitutions rather than inferring them from box minutes. That would restore the box as an independent check in the 31 inferred-starter games.

The 10 play-by-play substitution defects are not recoverable without a box-consistent source of record.

**Consequences:** The verification itself can be reproduced. A change to build acceptance needs its own decision and must report the evidence comparison again.

## ADR-0011 — Use archived liveData and data.nba evidence for three narrow decisions

- **Date:** 2026-11-23
- **Status:** Accepted for the pilot. Adopts the three ADR-0010 proposals.
- **Evidence class:** Original BIL design based on the measured agreement in ADR-0010.

**Decision:** The pinned liveData and data.nba archives become build inputs (snapshot `issue-5-v2`), but only for these decisions:
1. **Period starters after the first period.** When events do not give five starters, carry the previous period's closing lineup through liveData's between-period substitutions. Accept the result only when it is consistent with the event-derived starters. The box-value search remains the fallback.
2. **V3 period-score defects.** Accept V2 when V3 alone disputes period scores and both feeds agree with V2 on every disputed period.
3. **Unresolved possession labels.** Label an unresolved possession from data.nba when its offense is unanimous over the possession's live-ball events and does not repeat an adjacent possession's offense.

V2 remains the event source of record.

**Evidence:** See EXP-0004 for the full build.
- liveData settled 33 starter team-periods in 29 games. Their lineups are identical to the box-selected ones, and all 33 match Bentes. Box values now choose the reconstruction in 20 games rather than 49.
- Two V3 period-score defect games are accepted.
- Only 3 of the 54 unresolved possessions could be relabeled. Where data.nba is unanimous, it usually agrees with the parser's label, which already repeats a neighbor's offense, so that possession needs a boundary, not a label. ADR-0010 estimated 28 by counting unanimity alone, which overstated the effect.

**Consequences:**
- For the affected games, the evidence comparisons with liveData and data.nba are no longer independent: starters in `livedata_starters` games, the relabeled possessions, and period scores in `v3_period_defect` games. Bentes and pbpstats.com remain verification-only.
- Earlier builds stay reproducible from snapshot `issue-5-v1` at their recorded commits.

## ADR-0012 — Center the zero-prior RAPM player blocks separately

- **Date:** 2026-11-23
- **Status:** Accepted for the synthetic reference.
- **Context:** Fixed five-player lineups allow uniform shifts in either player block to be absorbed by the intercept. The public EPM methodology leaves player centering and the penalty scale open.
- **Decision:** Regress scaled offensive points on an intercept, five positive offense indicators and five negative defense indicators. Penalize both player blocks equally toward zero and leave the intercept free. Center each block on the unweighted mean over the fitted player universe. Keep observation weights unnormalized and specify the penalty explicitly for each run.
- **Evidence:** The two block-level shifts preserve every prediction. The ridge penalty is minimized within that equivalence class by setting each block mean to zero. The synthetic fixture verifies signs, intercept, recovery and dense agreement.
- **Consequences:** The intercept is the expected rate for zero-effect lineups. Ratings depend on the fitted player universe and the weight-to-penalty scale. Ridge assigns a unique numerical solution even when individual contributions are weakly identified by the lineups.
- **Links:** [Synthetic RAPM specification](research/rapm-synthetic.md), [EPM uncertainty register](research/epm-uncertainties.md), [Issue #6](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/6)

## ADR-0013 — Limit the first historical RAPM fit to stable-lineup possessions

- **Date:** 2026-11-23
- **Status:** **Accepted** (maintainer decision 2026-11-24) as the initial stable-lineup RAPM convention. The excluded multiple-lineup possessions are materially nonrandom. Alternative representations, such as stint-level or fractional exposure, are a bounded future research question ([#110](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/110)), and it does not block current work.
- **Decision:** Use one unit-weight row per pilot-accepted possession with a single actual lineup pair. Take offensive points from the canonical control ledger. Preserve multiple-lineup intervals and unassigned scores in the reconciliation artifacts.
- **Evidence:** The #19 pilot has 224,039 stable-lineup and 32,417 multiple-lineup accepted possessions. Control scoring rates differ materially between those groups. The contract fixture checks same-clock lineup changes, official score credit and retained-ball allocations.
- **Consequences:** All fitted opportunities have exactly one five-on-five design vector. The cohort excludes 12.64% of accepted possessions. The baseline estimates stable-lineup scoring, and future comparisons can test broader representations.
- **Links:** [Historical row contract](research/rapm-historical-rows.md), [Issue #20](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/20)

## ADR-0016 — Fixed-constant baselines and season-type-keyed history for skill targets

- **Date:** 2026-11-23
- **Status:** Accepted for the #31 baselines.
- **Context:** Estimated Skills needs next-game targets and reference forecasters before any decay or shrinkage is fitted ([EPM-U05](research/epm-uncertainties.md)).
- **Decision:** Target is each player-game's own observed rate. Predictors use only appearances dated strictly before the game, keyed by player and season type. Baselines are career, season, last 10 covered games, 30- and 90-day decay and a league reference, all untuned. Scoring is exposure-weighted MSE and likelihood loss in chronological order on a common cohort.
- **Evidence:** 2022–23 build reconciles against independent SQL. Unshrunk player percentages lose to the league baseline on several shooting statistics.
- **Consequences:** Playoff debuts have no player history until a pooling convention is registered. Career equals season-to-date while one season is loaded. Strict baselines are unavailable with this source.
- **Links:** [Skill histories](research/skill-histories.md), [Issue #31](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/31)

## ADR-0017 — Season-pinned builds and V2 home designation for unflagged box games

- **Date:** 2026-11-23
- **Status:** Accepted for the 2023–24 and 2024–25 outer-validation builds ([#52](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/52)).
- **Evidence class:** Original BIL design.
- **Context:** The pilot pipeline named 2022–23 inputs directly. The 2024–25 Bill Mill team log leaves `home` null for both teams in five neutral-site regular-season games, which stopped the build.
- **Decision:**
  - Pin each season's build and evidence inputs in code from the #51 audit register. Read the season from the snapshot or manifest. Refuse the 2025–26 holdout and any unpinned season. `capture --from-local` may copy verified audit bytes instead of downloading them.
  - When both box home flags are null, take the home team from V2. Every event with a PLAYER1 team and only one of the home or visitor descriptions must place each team on a single, opposite side. The existing V3 terminal-score check must then match the box points under that designation. Mark accepted games `v2_home_designation`. Otherwise quarantine them as `unresolved_home_designation`.
- **Evidence:** V2 designated all five games unanimously, with 173 to 236 attributed events per team. V3 confirmed all five finals. All five games are accepted, and their lineups agree with Bentes on at least 99.93% of court time. The 2022–23 rebuild is unchanged.
- **Consequences:** `neutral_site` stays null because a missing flag does not establish a neutral site. For these games, V2 and V3 set the home/away orientation and the box confirms it. `v2_home_designation` is a lower-trust stratum in `evidence`.
- **Links:** [Outer-validation seasons](data-pilot.md#outer-validation-seasons-202324-and-202425), [Feed coverage audit](research/nba-feed-coverage.md)

## ADR-0018 — League-shrunk exponential skill decay with inner-fold clock choice

- **Date:** 2026-11-23
- **Status:** Proposed for the #32 Estimated Skills reference.
- **Context:** EPM documents per-stat exponential decay tuned by Differential Evolution with day or possession ages, but not the loss, bounds, shrinkage, cold start or playoff handling ([EPM-U05, EPM-U06](research/epm-uncertainties.md)).
- **Decision:** Predict `(N + k m) / (D + k)` from exponentially discounted earlier counts and exposures, shrunk toward the league-to-date rate with per-statistic strength `k`. Fit `(log10 h, log10 k)` per statistic and clock by DE on the #31 likelihood with frozen bounds and seeds. Choose day, games or estimated-possession clock per statistic in inner folds only. Pool regular-season and earlier playoff history (and the league reference) for playoff targets, never fitting on playoffs.
- **Evidence:** Frozen [protocol](research/skill-decay-protocol.md) and [2022–23 results](research/skill-decay-2022-23.md). Synthetic tests check the recursion against a brute-force oracle and fold isolation.
- **Consequences:** Players with no history get the league rate. Single-season retrospective evidence; outer seasons must confirm before any default is fixed.
- **Links:** [Issue #32](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/32), [ADR-0016](#adr-0016--fixed-constant-baselines-and-season-type-keyed-history-for-skill-targets)

## ADR-0019 — Keep run-outs in RAPM model rows and exclude only verified pseudo-possessions

- **Date:** 2026-11-23
- **Status:** **Accepted. Maintainer decision 2026-11-23, principle B:** exclude only verified pseudo-possessions that offer no live-ball opportunity, keep run-outs, and never condition eligibility on later actions or realized outcomes. Applies to the historical RAPM row set ([#82](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/82)). **Departure from the literal option:** the maintainer selected option (b), excluding the 962 possessions that start on `period_end`, conditional on verifying that the start event is sufficient evidence and that no legitimate live-ball possession is removed. Verification failed, because all 962 had 3–24 s of live-ball clock after a change of control. Applying the maintainer's stated principle, the canonical set therefore departs from literal option (b) and adds no exclusion beyond the pilot's under-3 s rule. Literal (b) is kept as the `period_end_start` sensitivity variant. A focused independent re-review approved this canonical revision (abed529) before PR #91 merged. **Maintainer confirmation 2026-11-24:** the maintainer explicitly approved the departure from literal option (b). The original authorization was conditional, and the evidence shows those possessions are legitimate playing opportunities. Keep the current canonical row set, retain genuine run-outs and held balls, and preserve both alternative exclusion definitions as sensitivity variants. The pilot's under-3 s pseudo-possession convention stays for now, with its limitations documented. Eligibility rules are never chosen by which one gives the most favorable model comparison.
- **Evidence class:** Original BIL design.
- **Context:** The review of #24 found that possessions starting near a period's end drive most of the measured time-of-period effect. Many are run-outs that score 0. The first implementation excluded every possession with no action event. Independent review judged that a material change, because it filters rows by how each possession turned out.
- **Decision:**
  - The canonical row set adds no exclusion beyond the pilot's. The pilot already marks genuine pseudo-possessions as `excluded`. The canonical rows are the pilot-eligible set (accepted, stable lineup), identical to `issue-59-v1`. The registered #23 and #24 results stand.
  - Two sensitivity alternatives are versioned and selectable with `--variant`: `period_end_start` drops accepted possessions whose first event is `period_end`, and `no_action` drops accepted possessions with no shot, free throw, turnover, foul or violation event.
  - The rule was not chosen by whether player RAPM beats the context-only comparator.
- **Verification (2022–23, `scripts/audit_period_end_possessions.py`):** The condition that a `period_end` start shows no live-ball opportunity fails.
  - All 962 accepted `period_end`-first possessions begin after a change of control (312 defensive rebounds, 297 made shots, 260 turnovers and 93 final free throws) with 3 to 24 s on the clock (median 9 s). 729 are in the final period.
  - The first audit measured duration over the possession's own events, which is zero for a one-event possession, so it showed nothing about the clock.
  - The pilot's 1,567 excluded `period_end` starts all have under 3 s left, and 1 unresolved start has 1 s. The pilot rule covers the real pseudo-possessions.
- **Consequences:** The baseline keeps run-outs. Sensitivity runs show small differences: RAPM versus league −14.09 (canonical), −13.16 (`period_end_start`) and −13.17 (`no_action`), but a larger fall in the time-block gain (−25.7 against about −5). A model fit on canonical rows scores 1.7 to 1.9 MSE worse than fits on the sensitivity rows on canonical held-out rows. These describe the sample and do not select the rule.
- **Links:** [Row contract](research/rapm-historical-rows.md), [Report](research/rapm-no-action-2022-23.md), [Protocol v3](research/rapm-no-action-protocol-v3.md)

## ADR-0020 — Build without liveData where the archive lacks it, as a weaker-verification stratum

- **Date:** 2026-11-23
- **Status:** Accepted for the 2017–18 through 2021–22 builds ([#25](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/25)).
- **Evidence class:** Original BIL design.
- **Context:** The #51 register records NBA liveData (`cdnnba`) as absent from the pinned Shufinskiy inventory for 2017–18, 2018–19 and 2019–20. The pilot read liveData as a required build input under ADR-0011, so those seasons could not be built.
- **Decision:**
  - Pin every other feed for these seasons. The snapshot omits liveData, and the build passes no liveData to the cross-feed reader.
  - Without liveData, ADR-0011's starter rule falls back to the box-guided search. Its V3 period-defect rule cannot be met, so those games stay quarantined. The data.nba relabel rule still applies.
  - Label every game without liveData evidence `no_livedata`, a lower-trust stratum in `evidence`.
  - `evidence` stages an empty liveData table for such a season and adds a V3 versus data.nba period comparison.
  - Acceptance thresholds do not change.
- **Evidence:** 2019–20 meets every M1 threshold without liveData. Its lineups agree with Bentes on 99.97% of court time, and all 20 box-inferred starter team-periods match Bentes. Its 3 V3 period-score quarantines are exactly the 3 games where V3 and data.nba disagree. The 2022–23 rebuild is row-identical to `issue-19-v6` apart from `ingested_at`.
- **Consequences:**
  - Seasons before 2020–21 have weaker verification for starters and period scores. Downstream fits should treat `no_livedata` as a sensitivity stratum.
  - Any other missing feed is still an error.
- **Links:** [Development seasons](data-pilot.md#development-seasons-201718-through-202122), [Feed coverage audit](research/nba-feed-coverage.md)

## ADR-0021 — Pregame context as a fitted link-scale adjustment of the frozen skill forecast

- **Date:** 2026-11-23
- **Status:** Proposed for the #33 context experiment. Nothing is adopted as a default.
- **Context:** EPM describes context families and a game-agnostic versus game-optimized split but not their forms, covariates or inputs ([EPM-U07](research/epm-uncertainties.md)). #32 froze the game-agnostic skill.
- **Decision:** Keep the #32 forecast frozen as the game-agnostic skill, including for the SPM prior (#30) through `bil.features.skill_snapshot.skill_snapshot`. Test context only as a link-scale adjustment (log for per-36 rates, logit for fractions) with an intercept and ridge-penalized standardized terms for home, team rest, opponent allowed rates, own-team rate and league trend, fitted only on earlier blocks. Every input must come from the schedule or from strictly earlier games, with the source date audited. Aging is untested because the pinned sources have no birthdates. Retain a factor only when it beats both the agnostic forecast and an intercept-only control under game and player clustering and in every outer block.
- **Evidence:** Frozen [protocol](research/skill-context-protocol.md) and [2022–23 results](research/skill-context-2022-23.md). Opponent allowed rates passed the rule for 9 of 13 statistics. Home, rest, team and trend terms did not beat recalibration. Context did not transfer to the playoffs.
- **Consequences:** Gains are small (median 0.29% MSE) and single-season. The snapshot excludes context by design. Outer seasons must confirm before any context is adopted.
- **Links:** [Issue #33](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/33), [ADR-0018](#adr-0018--league-shrunk-exponential-skill-decay-with-inner-fold-clock-choice)

## ADR-0022 — Revise the M1 quality policy: hard correctness, dataset eligibility and representativeness

- **Date:** 2026-11-24
- **Status:** Accepted (maintainer decision of 2026-11-23, [#89](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/89)). Supersedes the stratum and season-type reading of the M1 table in [data-pilot.md](data-pilot.md#m1-acceptance-for-the-202223-pilot). Does not change any check in code.
- **Evidence class:** Original BIL design.
- **Context:** The M1 table was written after 2022–23 was observed and treated every row as a pass/fail gate for the whole season. The 2017–18 through 2021–22 builds ([#25](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/25)) and the outer-validation builds ([#52](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/52)) showed what that reading does in practice. Two seasons (2018–19 and 2021–22) were recorded unavailable only because the regular-season overtime stratum, with 67 and 58 games, fell below 95%. 2021–22 missed by part of one game. The 2024–25 playoffs have an unresolved-possession share of 0.135% while the season is at 0.070%. The revision follows those observed data-quality findings. It is not a way to rescue a result, and it was decided after the original results were recorded.
- **Decision:** Separate three questions that the original table mixed.
  - **Hard correctness (unchanged, never relaxed to raise coverage).** Every `check` invariant (structural, identity, chronology, scoring, lineup, minutes, plus-minus reconciliation) must pass for every accepted game. A violation cannot be waived by this policy.
  - **Dataset eligibility (hard limits kept).** At least 97% of expected games accepted for each season type, and at most 0.1% unresolved possessions over the full season. A season that misses either is not eligible as built.
  - **Representativeness (target and warning, not a gate).**
    - The 95% stratum coverage target (overtime, technical free throw, same-clock substitution) is kept as a target. A miss is a quality warning that needs investigation and sensitivity analysis, not automatic rejection of the season.
    - Unresolved-possession shares are reported separately for each season type. A season type above 0.1% while the full season is within the limit is a warning to document.
    - Material systematic missingness or demonstrated bias can still disqualify a dataset for a particular use. The diagnostic `scripts/season_quality.py` ([report](research/season-quality-2017-2025.md)) tests for it with a documented rule.
  - **Application.** The policy applies to every season in the same way, retroactively as a classification. The original pass/fail results stay in `data-pilot.md` and the experiment log next to the revised ones.
- **Season decisions (maintainer):**
  - 2018–19 and 2021–22: conditionally authorized for primary retrospective training, subject to the missingness analysis.
  - All individual game quarantines are retained.
  - 2017–18: stays outside the primary cohort pending remediation ([#53](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/53) feasibility). It fails two hard limits.
  - 2024–25: accepted as an outer-validation season, playoffs included, with the elevated playoff unresolved rate documented.
- **Evidence:** [Season quality report](research/season-quality-2017-2025.md) and [EXP-0012](experiment-log.md). Data-level only: no model was fitted or scored.
- **Revision note:** The diagnostic's unresolved-possession flag rule was revised after its first run, because cells with 3 events gave infinite rate ratios: it now needs at least 5 events per cell and a Bonferroni adjustment. A later review found the 1,000-replicate bootstrap could not reach its own flag thresholds, so the run uses 20,000 replicates and refuses a floor above 1%. Neither revision touches any eligibility threshold, and the conclusions on 2018–19, 2021–22 and the 2024–25 playoffs did not change. Details are in the report's revision history.
- **Consequences:** Eligibility is now a per-use judgment backed by the diagnostic, so a later change in a build or snapshot needs the diagnostic rerun. A conditionally authorized season whose analysis shows material bias for its use would be reported to the maintainer, who decides. The thresholds themselves were not changed.
- **Links:** [Issue #89](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/89), [ADR-0020](#adr-0020--build-without-livedata-where-the-archive-lacks-it-as-a-weaker-verification-stratum), [ADR-0017](#adr-0017--season-pinned-builds-and-v2-home-designation-for-unflagged-box-games), [Development seasons](data-pilot.md#development-seasons-201718-through-202122)

## ADR-0023 — Repair late-entered event order from data.nba entry order (opt-in)

- **Date:** 2026-11-23
- **Status:** Proposed for [#90](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/90). Implemented behind `build --order-repair`, off by default. No default build changes. **Maintainer decision 2026-11-24:** further development and evaluation are authorized under the conditions below ([#99](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/99)). Canonical use is approved only after an independent review validates these safeguards. Until then, repaired outputs are experimental. The maintainer conditions are implemented as [ADR-0029](#adr-0029--safeguarded-event-order-repair-order-repair-v2). The "second use" was removed from the code ([#99](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/99)).
- **Maintainer conditions (2026-11-24):**
  - Raw source records and original timestamps stay immutable.
  - Ordering must be supported by evidence. Corrected clocks are constrained to valid neighboring clocks where justified.
  - Substantive events may shift by at most 24 s at first. A larger correction is rejected, never silently truncated. Staying under the ceiling does not by itself make a correction valid.
  - Instant replays and non-substantive metadata are handled separately and must not distort basketball event chronology.
  - Changes to shots, free throws, turnovers, rebounds and substitutions need stronger corroboration, especially where possession attribution or lineup exposure could change.
  - Every modification is recorded: original and corrected clock, signed shift, event type, justification and source evidence.
  - The hard reconciliation checks stay unchanged, with added verification of possession and lineup attribution. The report must say which checks become less informative because repaired clocks are monotone by construction.
  - Repaired games form a separately identifiable lower-trust stratum.
  - The repair applies to failed games first. It never replaces an accepted game merely because it leaves fewer unresolved possessions, which withdraws the "second use" above. It is not applied to seasons that already pass by default.
  - 2017–18 stays outside the primary cohort unless it meets every ADR-0022 hard requirement.
- **Evidence class:** Original BIL design, applying ADR-0010's rule that evidence feeds may adjudicate only narrow, checkable decisions.
- **Context:** V2 sorts events by clock. A late stat correction keeps its original clock, so V2 can place it before an event that preceded it. 168 of 180 2017–18 quarantines are event-order failures (166 of 178 in the regular season), and their rate follows the rate of such events, which is highest from October to mid-November. V3 order equals V2 order in 37% of them. data.nba `ord` records entry order and is present from 2017–18.
- **Decision (proposed):** After the V2 attempt and the V3-primary retry both fail, retry in data.nba entry order. Require `ord` for every event, distinct and period-monotone. Within each period keep the longest non-increasing run of clocks (earliest-entered on ties) and give every other event its predecessor's clock. Never re-clock period boundaries. Run every unchanged check on the new stream, label it `datanba_event_order` (lower trust), and record the largest shift. A second use offers the repair to accepted games with unresolved possessions and keeps it only when it leaves fewer. That selection optimizes the hard-gate metric (unresolved possessions), so a reduction in 2017–18's 0.283% is partly selected, not independently found.
- **What the repair changes:** it gives each displaced event its predecessor's clock, so repaired clocks are monotone by construction. `unsupported_reorder` and `unresolved_clock_reset` cannot fire on those events. No check is relaxed, but those two lose discriminating power on repaired games. In the 225 games of scratch build `-v2`, 384 events were re-clocked, 160 (42%) of them earlier in game time. They include 44 made field goals, 8 free throws and 21 substitutions. Shifts range from -47 s to +518 s: a dunk at -41 s, free throws at +47 s, a turnover at +156 s, a jump ball at +208 s. The largest are replays (+518, +498, +289 s). 41 events moved more than 24 s and 17 games have a shift above 60 s.
- **Safeguard options for the maintainer (none implemented):**
  - (i) clamp each displaced event to its nearest kept neighbor's clock, not only its predecessor's;
  - (ii) cap the shift at about 24 s for events with actors and refuse the repair above that;
  - (iii) handle replays (type 18) separately, since they carry the largest shifts and no lineup or score effect;
  - (iv) report signed shifts in the per-game warning and the manifest. `scripts/event_order_diagnostics.py --shifts` already reports them for any repaired build.
- **Not decided:** which of those safeguards to adopt, and whether to apply the repair to seasons that already pass.
- **Evidence:** [Backfill feasibility](research/backfill-feasibility.md). On 2017–18, 137 of 168 order-class quarantines recover, `check` passes 26 of 26, and Bentes agreement stays at 99.97%. Coverage reaches 96.6% (5 games short) and unresolved possessions fall from 0.391% to 0.283%, so 2017–18 still fails the hard limits.
- **Consequences:** data.nba shares upstream lineage with V2 and V3, so the box and Bentes reconciliation carries the verification burden. Not adopting it leaves 2017–18 outside the primary cohort.
- **Links:** [Issue #90](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/90), [ADR-0010](#adr-0010--pinned-evidence-feeds-verify-builds-but-do-not-feed-them), [ADR-0011](#adr-0011--use-archived-livedata-and-datanba-evidence-for-three-narrow-decisions), [ADR-0020](#adr-0020--build-without-livedata-where-the-archive-lacks-it-as-a-weaker-verification-stratum)

## ADR-0025 — Two-season unit-weight window with split penalties for the multi-season RAPM baseline

- **Date:** 2026-11-24
- **Status:** **Accepted** (maintainer decision 2026-11-24) as the frozen multi-season zero-prior RAPM reference ([#26](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/26)). Independently reviewed (approved). The near-tie findings and alternative configurations are preserved. No further resources go to distinguishing near-identical candidates without a concrete research hypothesis.
- **Evidence class:** Original BIL design, Experimental evidence.
- **Context:** Multi-season RAPM needs a temporal weighting and penalties chosen without outer-season or EPM information. #77's split penalties are not merged. ADR-0015 leaves the half-life free and the weights unnormalized.
- **Decision:**
  - The multi-season zero-prior baseline uses `W2`: rows played 1 to 730 days before the cutoff, unit weight, with $\lambda_o$ = 4,000 and $\lambda_d$ = 8,000.
  - It refits on a fixed calendar schedule (1 October, 1 December, 1 February, 1 April and the first playoff date).
  - The choice was made on 2021–22 and 2022–23 development folds, by a two-phase procedure. The development protocol was committed before any fit. A frozen addendum was committed before any outer read. The outer runner refuses to run without that committed addendum on a clean tree.
- **Evidence:**
  - Development: lowest pooled MSE of eight candidates (windows of 1, 2, 3 and 5 seasons; decays with 90- to 730-day half-lives). Four candidates are within 0.3 units. The choice is unchanged when 2018–19, 2021–22, overtime or `no_livedata` games are excluded.
  - Outer seasons: −23.4 (−26.5 to −20.3) against the league mean and +8.8 (+4.1 to +13.7) against the context-only comparator, regular season. Player RAPM with a context offset beats context by 24.7. [Report](research/rapm-multiseason.md)
- **Consequences:**
  - The defense penalty is twice the offense penalty, and defense-only predictions still do not beat the league mean.
  - Player RAPM alone is not better than context-only possession scoring on the canonical rows. Proposal, informed by outer-validation evidence: later informed-RAPM work could compare against the context offset model rather than plain RAPM.
  - The selection is a near-tie, so `W3`, `H365` and `H730` are acceptable alternatives on this evidence.
- **Links:** [Protocol](research/rapm-multiseason-protocol.md), [Addendum](research/rapm-multiseason-outer-addendum.md), [ADR-0015](decisions/0015-dated-rapm-clock-and-decay.md), [ADR-0019](#adr-0019--keep-run-outs-in-rapm-model-rows-and-exclude-only-verified-pseudo-possessions)

## ADR-0026 — Maintainer decisions of 2026-11-24: M2 acceptance, informed-RAPM comparators and partial-history SPM targets

- **Date:** 2026-11-24
- **Status:** Accepted (maintainer decision).
- **Evidence class:** Maintainer decision on Experimental evidence ([M2 report](research/rapm-m2-report.md)).
- **Decisions:**
  - **M2.** M2 is accepted as sufficient for downstream model development, and its empirical limitations are documented. [#27](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/27) closes after an independent reproducibility replay of the ADR-0025 configuration. The replay compares output artifacts and aggregate results under documented tolerances and is not used for further model selection. The record keeps numerical correctness, demonstrated predictive validity and unresolved limitations distinct.
  - **Comparators for informed RAPM.** Context-adjusted zero-prior RAPM (RAPM with the context offset) becomes an additional primary comparator. Standalone RAPM, context-only and league-average comparators are kept. Evaluation covers both possession-level and team-level performance, and the same configuration is not assumed to win every objective.
  - **SPM targets ([#28](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/28)).** Provisional independent long-window RAPM training targets are authorized on the currently eligible seasons: 2005–06 through 2007–08, 2015–16, 2016–17, and 2018–19 through 2022–23. Two references are evaluated: a contiguous 2018–19 through 2022–23 reference and an extended eligible-history reference.
    - The target objective, weighting, regularization and reliability are specified separately from ADR-0025's two-season predictive configuration.
    - Historical gaps, real elapsed time, player exposure, era differences, roster changes and verification strata are handled explicitly. A missing season never counts as time not elapsed.
    - Earlier targets never use future games or revisions.
    - Offensive and defensive targets stay separate, and their reliability, stability and exposure effects are quantified.
    - Chronological evaluation and common comparison cohorts are registered.
    - Every artifact is labelled a **partial-history methodology replication**, not a full historical EPM replication.
  - **Same-clock rule ([#111](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/111)).** A bounded investigation and implementation of a generalized same-clock shot, tip and rebound ordering rule is authorized. The rule is derived from basketball event semantics and source evidence, never from permutation search to satisfy reconciliation. It is validated with hand-adjudicated examples, synthetic edge cases, deterministic reconstruction, regression on previously valid seasons and independent verification. Ambiguous sequences are quarantined. The rule is applied to 2008–09 through 2011–12 and other relevant seasons, and eligibility is reassessed under ADR-0022.
  - **#53.** SPM development does not wait for #53. Newly eligible seasons enter through versioned datasets and controlled incremental experiments, and existing targets are never silently changed.
  - **Holdout.** The 2025–26 confirmatory holdout is not accessed or scored. It stays reserved for the registered R1 release protocol.
  - **Autonomy.** Agents may make reversible, bounded engineering and experimental decisions within the existing research standards. They escalate changes to:
    - hard correctness requirements;
    - material model estimands;
    - confirmatory holdout boundaries;
    - source authorization;
    - irreversible or inadequately validated methodology.
    A negative experimental result is an acceptable outcome.
- **Links:** [ADR-0013](#adr-0013--limit-the-first-historical-rapm-fit-to-stable-lineup-possessions), [ADR-0019](#adr-0019--keep-run-outs-in-rapm-model-rows-and-exclude-only-verified-pseudo-possessions), [ADR-0023](#adr-0023--repair-late-entered-event-order-from-datanba-entry-order-opt-in), [ADR-0025](#adr-0025--two-season-unit-weight-window-with-split-penalties-for-the-multi-season-rapm-baseline), [#110](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/110), [#111](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/111)

## ADR-0027 — Season-centred, jointly context-adjusted long-window RAPM as provisional SPM training targets

- **Date:** 2026-11-24
- **Status:** **Accepted as provisional partial-history targets** for [#28](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/28) under the maintainer's authorization in ADR-0026. The protocol was independently reviewed (revision 2 approved), and the results were independently reviewed and approved against the run artifacts (PR #118). New seasons from #53 enter only as new target versions.
- **Evidence class:** Original BIL design on Experimental evidence. These targets are a **partial-history methodology replication**, not a full historical EPM replication.
- **Context:** EPM trains box-score SPM on long-window independent RAPM (Documented), but its target construction, reliability weights and era handling are not public (EPM-U02, EPM-U03). BIL has 10 eligible seasons with a seven-season gap. ADR-0025 is a forward-predictive configuration and is not a label.
- **Decision:**
  - Each label belongs to a player and a season and is fitted by its own ridge fit. Weight is 1 inside the target season and `0.5 ** (gap_days / 365)` up to 730 days outside it, so a missing season counts as real elapsed time.
  - Each fit also has unpenalized home, score-state, game-time and season-by-season-type columns, fitted jointly with the players, and two player penalties chosen per origin by five-fold game-grouped CV inside the eligible rows.
  - Labels are possession-weighted to zero within each season. Offense and defense are separate, in points per 100.
  - There are two references: contiguous (2018–19 to 2022–23) and extended (all 10 seasons). One frozen, digest-pinned target set closes each eligible season.
  - #30 evaluation labels are season-only fits.
- **Evidence:** [Protocol](research/rapm-targets-protocol.md) (SHA-256 `5fade9a4…4ed2c`) and [results](research/rapm-targets.md), EXP-0017.
  - Every origin was fitted, and all 8,828 fits converged.
  - Split-half full-sample reliability is 0.66–0.69 for offense and 0.63–0.64 for defense. It is about 0.4 below 2,000 possessions in a season.
  - Year-to-year persistence of season-only labels is r 0.2–0.4.
  - The joint and two-stage fits agree at r 0.998.
- **Consequences:**
  - Low-exposure and team-changing players carry noisy labels. #30 must register its reliability weighting and its treatment of one-sided labels.
  - The extended reference changes only the 2018–19 labels among the modern seasons. It mainly adds the 2005–08 and 2015–17 player-seasons.
  - Newly eligible seasons (#53, #99) enter as a new target version.
- **Links:** [ADR-0026](#adr-0026--maintainer-decisions-of-2026-11-24-m2-acceptance-informed-rapm-comparators-and-partial-history-spm-targets), [ADR-0025](#adr-0025--two-season-unit-weight-window-with-split-penalties-for-the-multi-season-rapm-baseline), [ADR-0012](#adr-0012--center-the-zero-prior-rapm-player-blocks-separately), [ADR-0015](decisions/0015-dated-rapm-clock-and-decay.md)

## ADR-0028 — Opt-in same-clock rebound ordering rule `same-clock-v1`

- **Date:** 2026-11-24
- **Status:** **Accepted** (2026-11-24) as an opt-in, versioned rule, under maintainer authorization item 4. An independent Opus review replayed it on real data and approved code commit 1055a39f. It confirmed determinism, zero regression in accepted games across 17 seasons and the eligibility classes. Earlier review history: Implemented behind `build --same-clock-rule`. The default build is unchanged. A first subagent review read the code and builds but did not replay the rule on real data. The second review found one blocker (a possession-inconsistent move in 2015–16 game `0021500061`), which this version fixes. Authorized by the maintainer decision of 2026-11-24, item 4 ([#111](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/111)).
- **Evidence class:** Original BIL rule derived from basketball event semantics. The failure mechanism is Inferred from measured feed differences. Verification is Documented.
- **Context:** In 2008–09 through 2011–12 and in older seasons V2 lists events at one clock in a tie order that is not event order. A tip or putback attempt entered late lands after the rebound that follows it, so the pinned parser meets a rebound with no missed shot before it. V3 order equals V2 order in these eras and no `ord` exists, so no archived feed adjudicates the order.
- **Decision:** After the V2 and V3-primary attempts both fail, offer a stream in which each orphan rebound in a clock group gets the missed field goal it belongs to. Rules: a rebound follows a missed field goal or free throw (subs, timeouts and one jump ball may intervene, as the parser allows); an orphan takes a later missed field goal of the same clock group; that shot's team must hold the ball (a rebound gives the ball to its team, a made field goal or turnover to the other team, through subs and timeouts); no event crosses a period boundary event; exactly one candidate must remain, otherwise the whole game is declined and keeps its original quarantine. Rows and clocks are never edited, only the order within one clock. Every check runs unchanged. Accepted games get stratum `same_clock_order` and a warning that names each move, and the manifest logs every applied, declined and rejected game. Rule results are written to new output directories. ADR-0022 thresholds, the hard reconciliation checks and ADR-0023's `--order-repair` are unchanged.
- **Evidence:** [Report](research/same-clock-rebound-order.md), [EXP-0018](experiment-log.md). 17 synthetic and integration tests; seven hand-adjudicated games. Across 17 rebuilds at `1055a39f` every previously accepted game is row-identical in six output tables (`ingested_at` excluded), and 2018–19 is entirely unchanged. All builds pass 26 of 26 checks. 47 of 48 moves in the four target seasons agree with Bentes' order, and the one that does not is a tie. Bentes processes the same V2 rows, so this is supporting evidence and not independent proof.
- **Alternatives:** Pull the earliest or lowest-numbered candidate when several remain (rejected: Bentes sided with the other choice in the one game that arose, so the choice is not supported). Search permutations until reconciliation passes (forbidden). Apply the rule before the V3 retry (rejected: would change games accepted today). Treat a free throw without `MISS ` as missed from the unchanged score (not in this rule; follow-up).
- **Consequences:** Newly eligible under ADR-0022 with the rule: 2010–11, 2004–05 and 2014–15, as versioned datasets that name the rule. 2008–09 and 2009–10 meet by default and gain games. 2011–12 (playoffs 81 of 84) and 2012–13 (regular 1,192 of 1,229, one short) stay unavailable, and so do 2001–02 to 2003–04 and 2013–14. Games the rule touches are a lower-trust stratum. Ordering errors that change no minutes, plus-minus, scores or possession alternation cannot be ruled out. Most remaining quarantines in these seasons are team rebounds after a free throw whose text lacks `MISS `, which needs its own rule.
- **Links:** [Issue #111](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/111), [#53](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/53), [ADR-0008](#adr-0008--archived-v3-action-order-as-the-offline-event-order-fallback), [ADR-0022](#adr-0022--revise-the-m1-quality-policy-hard-correctness-dataset-eligibility-and-representativeness), [ADR-0023](#adr-0023--repair-late-entered-event-order-from-datanba-entry-order-opt-in)

## Decision template

### ADR-XXXX — Title

**Date:** YYYY-MM-DD  
**Status:** Proposed / Accepted / Superseded  
**Context:** Why needed  
**Options:** Alternatives considered  
**Decision:** Selected approach  
**Evidence:** Primary source, tests, ablation and evaluation  
**Consequences:** Tradeoffs and limitations  
**Links:** Relevant issues, PRs and research reports

## ADR-0029 — Safeguarded event-order repair `order-repair-v2`

- **Date:** 2026-11-24
- **Status:** Proposed ([#99](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/99)). **Not validated for canonical use.** An independent review of the first version found that the rebound tier accepted corrections that in-feed evidence contradicts, and that the verification was aggregate only. The safeguarded version addresses both findings. Independent re-review approved its merge in [PR #119](https://github.com/andrewcukierwar/basketball-intelligence-lab/pull/119) as an experimental option. Opt-in with `build --order-repair-v2`, off by default.
- **Evidence class:** Experimental, Original BIL design.
- **Decision (proposed):** Implement the ADR-0023 maintainer conditions as a new versioned repair and leave `--order-repair` (v1) reproducible for failed games. Raw records are never mutated. Replays and timeouts are excluded from the order solve and never re-clocked. Substantive events are placed in data.nba `ord` order and re-clocked to the nearest valid neighboring clock. A shift above 24 s rejects the repair and keeps the quarantine, never truncating. Moved shots, free throws, turnovers, rebounds, substitutions and jump balls need corroboration (V3 action order between the same unmoved neighbors, or for rebounds a preceding missed shot), otherwise the game is declined. Printed Off/Def rebound, PTS and foul counters must stay monotone, and an unresolved possession touching a moved event rejects the repair. Every modification is logged to `order_repair_v2_log.csv` and summarized in the manifest. Hard reconciliation is unchanged. Repaired games carry the lower-trust stratum `datanba_event_order_v2`. The repair is offered only to games that fail all other attempts. v1's second use (accepted games with unresolved possessions) is removed.
- **The 24 s ceiling does not by itself validate a correction.** It bounds the harm of a wrong one.
- **Evidence:** [Report](research/order-repair-v2-2017-18.md), [EXP-0019](experiment-log.md). 2017–18 recovers 15 of 172 offered games (v1 recovered 138 in total, 137 of them order-class), with 118 declined for lack of corroboration, 14 for counter inversion, 4 above the ceiling and 7 without a complete `ord`, and 14 rejected. The largest applied shift is 4 s. Repaired games agree with Bentes on 99.978% of lineup seconds, though lineup seconds are not independent of rewritten substitution clocks. 26 of 26 checks pass. Event-local checks find no unresolved possession at a moved event.
- **Consequences:** 2017–18 stays outside the primary cohort: regular coverage is 86.7% and unresolved possessions 0.388%. Not applying the repair to passing seasons is a procedural rule. In code it only touches games that fail the V2, V3-primary and order-repair attempts. **Retry order when several opt-in flags are set:** v2 runs before the free-throw-miss retry merged from main. A game v2 recovers is therefore never offered that later retry. The 2017–18 results above were built without the free-throw-miss flag. The foul-counter check also matches turnover `(P#.T#)` counters, so some `counter_inversion` declines may be turnover-counter inversions. This can only cause extra declines, never wrong acceptances. The scratch build `issue-90-order-repair-v2` (v1's removed second use) can be rebuilt only at its old commit. The repair cannot reach the hard limits, and most residual unresolved possessions are in accepted games. `unsupported_reorder` and `unresolved_clock_reset` lose discriminating power on repaired games because clocks are monotone by construction. The corroboration tiers are a proposal for the reviewer.
- **Links:** [Issue #99](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/99), [#53](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/53), [ADR-0022](#adr-0022--revise-the-m1-quality-policy-hard-correctness-dataset-eligibility-and-representativeness), [ADR-0023](#adr-0023--repair-late-entered-event-order-from-datanba-entry-order-opt-in), [ADR-0028](#adr-0028--opt-in-same-clock-rebound-ordering-rule-same-clock-v1)

## ADR-0030 — Close #30 with mixed side-level evidence and use its frozen fits as a provisional SPM prior for Expected impact v1

- **Date:** 2026-11-25
- **Status:** Accepted (maintainer approval, 2026-11-26). It was first proposed as an agent decision under ADR-0026's autonomy clause. It is reversible: v1 artifacts are versioned and #36 tests the prior's contribution.
- **Evidence class:** Original BIL design on Experimental evidence ([#30 results](research/box-spm-results.md)).
- **Context:**
  - #35 lists "frozen, validated offensive and defensive SPM priors" as its #30 dependency.
  - #30's registered K0 criterion did not pass on either side.
  - On court, context plus Full SPM beat context alone, interval excluding zero. It tied context-offset RAPM on the contiguous reference and beat it on the extended one (descriptive).
  - The #32 Estimated Skills fit uses 2022–23 outcomes. The SPM was trained on raw season box rates.
- **Decision:**
  - #30 is complete. "Validated" means evaluated under its registered protocol with the evidence reported, not that every criterion passed.
  - #35 v1 centers walk-forward RAPM on #30's out-of-fold chronological Full fits. Its inputs are #120 §5's dated prior-only box snapshots. The prior is labelled **provisional**.
  - Estimated Skills as SPM inputs are deferred to a follow-up. The inner folds are marked unavailable for that path.
  - The [protocol](research/expected-impact-protocol.md) reports the prior's value through SPM-only and zero-prior comparators. It does not presume it.
- **Alternatives:**
  - Block #35 until a better SPM exists. Rejected: ADR-0026 accepts negative results, and the on-court evidence is positive against context.
  - Feed Estimated Skills now. Rejected: leakage at the inner cutoffs, and an untested shift in input distribution.
- **Consequences:**
  - The M5 integration is a three-part chain without the skills link.
  - If #36 finds no outer-fold gain over context-offset RAPM, the prior is a documented negative component, not a silent default.
- **Links:** [#30](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/30), [#35](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/35), [#36](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/36), [ADR-0025](#adr-0025--two-season-unit-weight-window-with-split-penalties-for-the-multi-season-rapm-baseline), [ADR-0026](#adr-0026--maintainer-decisions-of-2026-11-24-m2-acceptance-informed-rapm-comparators-and-partial-history-spm-targets)

## ADR-0031 — Expected impact v1 as the M5 integrated reference

- **Date:** 2026-11-26
- **Status:** Accepted (maintainer approval, 2026-11-26). It is the frozen reference set for the #42 R1 confirmatory protocol.
- **Evidence class:** Original BIL design, Experimental evidence ([inner](research/expected-impact-v1.md), [outer](research/expected-impact-outer.md)).
- **Decision:** The M5 integrated model is #35 v1:
  - ADR-0025 `W2` walk-forward refits with the context offset;
  - a residual ridge centered on #30's dated SPM prior, λ_O = λ_D = 8,000;
  - the locked pre-window SPM `final_contiguous_fit.json` for seasons after 2022–23.
  Rating = prior + on-court deviation, in points per 100, with positive defense preventing points.
- **Evidence:**
  - **Outer folds, regular season.** EI beats all four ADR-0026 comparators and the ablations, with intervals excluding 0 in both seasons. Against context-offset RAPM it is −4.59 MSE. Against the zero prior at equal penalties it is −6.41.
  - **Stability.** Ratings are stable within a season (r ≥ 0.94).
- **Consequences:**
  - **Team-level ranking.** Plain RAPM keeps the best regular-season team-game RMSE, so team-level ranking remains open for #39.
  - **Not confirmatory.** The outer seasons were already seen by M2.
  - **Missing link.** The Estimated Skills link is still missing (#125).
  - **Unblocked work.** This unblocks #38, #39 and #41.
- **Links:** [#35](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/35), [#36](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/36), [ADR-0025](#adr-0025--two-season-unit-weight-window-with-split-penalties-for-the-multi-season-rapm-baseline), [ADR-0030](#adr-0030--close-30-with-mixed-side-level-evidence-and-use-its-frozen-fits-as-a-provisional-spm-prior-for-expected-impact-v1)

## ADR-0032 — Keep Expected impact v1 box-only after the #38 tracking comparison

- **Date:** 2026-11-26
- **Status:** Accepted (maintainer approval, 2026-11-26).
- **Evidence class:** Original BIL design, Experimental evidence ([#38 results](research/tracking-spm.md)).
- **Decision:** The M5 reference (ADR-0031) keeps the box-only SPM prior. The #38 tracking comparison is frozen as recorded and is not part of the #42 confirmatory reference set.
- **Evidence:**
  - **On court.** Tracking-enhanced defense lowers realized-lineup MSE (−0.000247 [−0.000311, −0.000185]).
  - **K0.** It worsens equal-player K0 defense agreement (+0.089 [+0.047, +0.145]), mainly for low-minute players.
  - **Coverage.** No pinned matchup tracking exists for 2023–24 or later, so the prior could not be applied to the outer or confirmatory seasons.
- **Consequences:**
  - **Reopening.** This needs a registered capture of later-season matchup data, plus an exposure-aware tracking specification registered before any fit.
  - **#40.** It reads #38 as "tracking unavailable for M7".
- **Links:** [#38](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/38), [#37](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/37), [ADR-0031](#adr-0031--expected-impact-v1-as-the-m5-integrated-reference)

## ADR-0033 — Do not adopt the V3-event path after its registered validations failed

- **Date:** 2026-11-26
- **Status:** Accepted (registered outcome rule of #133).
- **Evidence class:** Inferred ([validation](research/v3-event-path-validation.md), [protocol](research/v3-event-path-protocol.md)).
- **Decision:** `pilot build --event-source v3` is not adopted for seasons without V2, in either version. The opt-in code on main is revision 2 (`v3-live-events-2`, with the flopping rule and the fallback), and no canonical build uses it.
- **Evidence:**
  - **Coverage.** Regular-season V3 coverage is 93.2% (2023–24) and 96.0% (2024–25), below the ADR-0022 97% floor.
  - **Cause.** The NBA's new flopping technical, `('Foul', 'Flopping')`, is unmapped by the 2020–23 type table. It quarantines 74 and 17 games.
  - **Fidelity.** In accepted games every fidelity limit and the #36 rerun pass.
  - **Revision 2.** The maintainer-approved revision, `v3-live-events-2`, adds a documented flopping rule and a class-preserving fallback. It restores coverage and passes L1–L7, but fails its registered L8: V2 codes flopping as foul action 32, which pbpstats does not classify, while revision 2 coded it as a technical. Neither version is adopted.
- **Consequences:**
  - **#42.** Still blocked: R1 has no registered way to build 2025–26 events. Revision 2's outcome rule allows no further revision on 2023–25.
  - **Reuse.** Any revised adapter would be developed with 2023–25 exposed, so it could not be validated independently on V2-paired seasons.
- **Links:** [#133](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/133), [#42](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/42), [ADR-0022](#adr-0022--revise-the-m1-quality-policy-hard-correctness-dataset-eligibility-and-representativeness)


## ADR-0034 — Opt-in control-ownership rule and independent ownership checks

- **Date:** 2026-11-27
- **Status:** Accepted for checks. Normalizer rule is opt-in.
- **Evidence class:** Original (rule), Inferred (development-build assessment). [Report](research/possession-ownership.md).
- **Decision:**
  - **Evidence.** A field-goal attempt, or a turnover outside a clock at which the other team shoots free throws, is decisive evidence of the team in control.
  - **Checks.** `pilot check` counts accepted possessions that such an event contradicts, and the RAPM row builder counts eligible ones. Both enforce zero only for builds that declare the rule. For older builds they report the count, so ADR-0022 classifications stay as recorded.
  - **Rule.** `pilot build --control-ownership` (`control-ownership-issue-138-v1`) leaves those possessions unresolved. Row builds from a rule pilot must have zero conflicts.
- **Why opt-in:**
  - **Precedent.** The same-clock and free-throw-miss rules are opt-in (ADR-0028, ADR-0030).
  - **Frozen pilots.** Frozen pilot builds must still rebuild their published row sets.
  - **Recording.** For those builds the row builder records conflicts in its manifest instead of failing.
- **Evidence:** Flagged possessions in the canonical 2018–25 builds range from 0 to 23 per season, under 0.01% of accepted possessions. Every reviewed flag was a genuine merge (12 of 12). Each pre-exemption false positive found was a dead-ball turnover in an and-one cluster.
- **Consequences:**
  - **Possession builds.** New possession-source builds, including any future registered #133 validation, should use the rule.
  - **Frozen results.** Published results stay as recorded. Re-estimating them without the flagged possessions would be a new registered comparison.
- **Links:** [#138](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/138), [#133](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/133), [ADR-0033](#adr-0033--do-not-adopt-the-v3-event-path-after-its-registered-validations-failed)

## ADR-0035 — Versioned as-of Expected Impact rating artifact with explicit cold priors

- **Date:** 2026-11-27
- **Status:** Accepted.
- **Evidence class:** Original (artifact contract), Inferred (frozen-artifact check). [Note](research/expected-impact-v1.md#as-of-rating-artifact-135).
- **Decision:**
  - **Contract.** New Expected Impact rating consumers use `ei-ratings-as-of-v2`. Its roster is the players eligible at the cutoff, those with completed box history or fit-window exposure. It also states per-side cold priors that the normal loader and team scorer use.
  - **Frozen runners.** The frozen #35/#36/#39/#42 runners keep `ei-ratings-v1` and its inferred cold total, so their artifacts reproduce.
- **Evidence:**
  - **Synthetic regression.** Later identities change the v1 roster, digest and inferred cold total. They change nothing in v2.
  - **Frozen artifacts.** In the frozen artifacts every non-eligible exported player carries the inferred cold total. Published margins are therefore unaffected, and only coverage reporting is.
- **Links:** [#135](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/135), [#43](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/43), [ADR-0031](#adr-0031--expected-impact-v1-as-the-m5-integrated-reference)

## ADR-0036 — Post-freeze margin calibration with checked lineage

- **Date:** 2026-11-27
- **Status:** Accepted (registered construction of #136).
- **Evidence class:** Original (construction), development evidence (comparison). [Protocol](research/calibration-lineage-protocol.md), [results](research/calibration-lineage.md).
- **Decision:**
  - **Eligible examples.** A margin calibration claiming strict chronological lineage uses only examples whose parent fit and selection read outcomes strictly before the example's snapshot. The game must also be final before the calibration's fit cutoff.
  - **Loading.** Consumers load calibrations through `load_calibration`, which re-checks parents, examples, digest and coefficients against the forecast origin.
- **Evidence:**
  - **#39 calibration.** None of the #39 calibration's examples are eligible.
  - **First eligible calibration.** The first eligible calibration (2023–24, cutoff 2024-07-01) changes 2024–25 EI scores by −0.014 RMSE and −0.0010 log loss, with intervals spanning zero. The EI-minus-team conclusion is unchanged.
- **Consequences:**
  - **Frozen results.** #39 and #42 results stand as recorded. Their calibration is not chronologically eligible.
  - **Earlier origins.** Origins before 2024-07-01 have no eligible calibration under this construction.
- **Links:** [#136](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/136), [#129](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/129), [#43](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/43)

## ADR-0037 — Keep the raw-box SPM input; chronological Skills prior is inconclusive

- **Date:** 2026-11-27
- **Status:** Accepted (registered outcome of #125).
- **Evidence class:**
  - **Original:** the chronological Skills bundle and its consumer checks.
  - **Experimental:** the development evidence. See the [protocol](research/skill-prior-protocol.md) and [results](research/skill-prior.md).
- **Decision:**
  - **Bundle.** Estimated Skills for scoring season `S` come from a versioned bundle (`skills-bundle-issue-125-v1`). It is fit on seasons `S-3` to `S-1`, with inner clock choice, and refused at both the snapshot and SPM consumers when it is late, misdated, for another season, or inconsistent with its source rows.
  - **EI v1 prior input.** The raw dated box snapshot is kept. Applying the #30 SPM unchanged to as-of Skills is not adopted.
- **Evidence:**
  - **Primary contrast.** Skills-prior minus raw-prior EI on the outer pooled regular season is +0.38 [−0.52, +1.23] possession MSE, which is inconclusive. The sign favors the raw prior in both seasons.
  - **Mechanism.** The applied Skills prior has about half the spread of the raw prior. The registered recent-history ablation puts the loss on shrunk inputs to an SPM trained on raw rates, not on history length.
- **Consequences:**
  - **R1.** The R1 Skills link exists and is chronological.
  - **Retraining.** An SPM retrained on as-of Skills inputs is the open follow-up and needs its own registration.
  - **Frozen results.** #35, #36, #39 and #42 results stand.
- **Links:** [#125](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/125), ADR-0018, ADR-0030

## ADR-0038 — Refresh EI at least weekly; on-court refresh removes the detectable team-level gap

- **Date:** 2026-11-27
- **Status:** Accepted (registered outcome of #129). This is development evidence, not a confirmatory claim.
- **Evidence class:** Experimental. See the [protocol](research/refresh-cadence-protocol.md) and [results](research/refresh-cadence.md).
- **Decision:** Operational EI refreshes the full model (window, context, prior and on-court ridge) at least weekly. Daily refresh is preferred. #43 should target a daily cadence.
- **Evidence:**
  - **Cadence effect.** With minutes and calibration matched on 2023–25, daily refresh improves pooled regular-season margin RMSE by −0.142 [−0.191, −0.091] against block refresh. Weekly refresh improves it by −0.127.
  - **Gap to the team rating.** The gap to the daily team rating moves from +0.142 to −0.000 [−0.104, +0.098]. That is no longer detectably worse, but equivalence is not shown.
  - **Box versus on-court refresh.** Box-only refresh of the prior contributes 0.000 at game level.
  - **Strict calibration.** The #136 post-freeze calibrations on 2024–25 agree.
- **Consequences:**
  - **#39 and #42.** #39's EI-versus-team gap is attributed to cadence. #42's 2025–26 result stands as recorded: its on-court input ended with 2024–25.
  - **Confirmatory evidence.** It needs an eligible holdout or prospective test (#44), and a validated in-season possession source (#133).
- **Links:** [#129](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/129), [#43](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/43), ADR-0036

## ADR-0039 — Content-addressed, atomically published origin refresh artifacts

- **Date:** 2026-11-27
- **Status:** Accepted (#142, part of #43).
- **Evidence class:** Original engineering. See the [refresh guide](refresh.md).
- **Decision:**
  - **Identity.** A local refresh artifact is identified by the SHA-256 of its origin, input digests, parent fit and selection IDs, and configuration. The code commit is recorded but is not part of the identity.
  - **Publication.** Artifacts are published by renaming a staging directory into `ROOT/<origin>/<id>/`.
  - **Existing artifacts.** A consistent existing artifact makes a rerun a no-op. An inconsistent one is refused, never overwritten.
- **Evidence:** The #36 block snapshots rebuild with zero rating gap.
- **Consequences:** #143 to #145 extend this artifact rather than replace it: per-origin revisions, checkpoints and failure drills.
- **Links:** [#142](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/142), [#43](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/43), ADR-0035

## ADR-0040 — Per-origin source revisions: strict for live captures, official-date rule for retrospective pins

- **Date:** 2026-11-27
- **Status:** Accepted (#143, part of #43).
- **Evidence class:** Original engineering. See [refresh guide](refresh.md#source-revisions-per-origin-143).
- **Decision:**
  - **Resolution.** Every refresh records one revision per game, in `sources.json`, and the resolution digest is part of the artifact identity.
  - **Live captures** use `strict_rolling`:
    - a revision counts only if the source marks its content final and its capture was retrieved strictly before midnight Eastern of the origin;
    - the finish time is bounded by the first capture that showed the game's content;
    - a missing or ambiguous time, date or finality refuses the game.
  - **Pinned 2023–25 replay snapshots** use `retrospective` resolution: one capture per source, and official date before the origin.
- **Evidence:** All 10 #36 block snapshots rebuild with zero gap under the resolution.
- **Consequences:**
  - Retrospective pins cannot exclude corrections published before their post-season capture. This limit applies to all replay results.
  - Confirmatory refresh claims need strictly resolved live captures.
  - Multi-capture input assembly arrives with live capture.
- **Links:** [#143](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/143), [#43](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/43), ADR-0039

## ADR-0041 — Exact checkpoints and refuse-and-record for late revisions; daily refresh compute is supported

- **Date:** 2026-11-27
- **Status:** Accepted (#144, part of #43).
- **Evidence class:** Original engineering, measured against a budget registered before the run. See [refresh guide](refresh.md#checkpoints-late-revisions-and-capacity-144).
- **Decision:**
  - **Checkpoints.** Each origin's refresh checkpoints its exact fitted state, keyed by the full artifact identity and reused only on an exact match. Retention covers 14 origins.
  - **Incremental updates.** Approximate incremental solver updates are not used, because they could not give warm/cold-identical artifacts.
  - **Late revisions.** A different artifact for an already-published origin is recorded in `revisions.jsonl` and refused unless explicitly accepted. Nothing is overwritten. An accepted revision is logged only after it is published, and an inconsistent existing artifact is recorded and refused.
- **Evidence:**
  - Warm and cold builds agree on all 65 origins of the registered workload (January 2025 daily, plus the 2024–25 weekly plan).
  - In the `-v2` run, a cold daily job takes 3.9 s at 1.8 GiB, and checkpoints use 9.9 MB at retention 14.
  - The late-revision drill was refused and recorded.
- **Consequences:** The #44 shadow test can run a daily refresh. Only compute freshness is measured, so #44 must measure live capture latency.
- **Links:** [#144](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/144), [#43](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/43), ADR-0038, ADR-0039, ADR-0040

## ADR-0042 — Every refresh records an auditable outcome; refusals are staged, rollback retires

- **Date:** 2026-11-27
- **Status:** Accepted (#145, part of #43).
- **Evidence class:** Original engineering. See the [refresh runbook](refresh.md#failure-outcomes-drills-and-recovery-runbook-145).
- **Decision:**
  - **Outcomes.** The audit log records publications, unchanged artifacts, refusals, unconfirmed publications, skipped origins after an interrupt, and retirements. A refusal records its stage, reason and inputs. A post-rename sync failure or revision-log failure records the artifact ID for recovery.
  - **Pre-fit checks.** Parents are checked before fitting. An optional #136 calibration is re-checked by `load_calibration` and becomes a parent.
  - **Rollback.** Rollback moves an artifact to `ROOT/_retired/` with a record. Nothing is deleted.
  - **Fail closed.** `current()` refuses when an inconsistent or unrecorded artifact is present, and interrupts are recorded before the run stops.
- **Evidence:** In `refresh-drills-issue-145-v3`, seven failure and recovery drills plus the cold rebuild and the baseline all pass on the pinned inputs:
  - mismatched pin;
  - missing pin;
  - late parent;
  - row-set check;
  - ineligible calibration;
  - interrupted publish with resume;
  - rollback.
- **Consequences:** #44 consumes `current()` and the manifests. Live capture, finality and the prospective season remain #44 work, under its own registration.
- **Links:** [#145](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/145), [#43](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/43), [#44](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/44), ADR-0039, ADR-0040, ADR-0041

## ADR-0043 — Retain raw-box EI after retraining the SPM on Estimated Skills

- **Date:** 2026-11-27
- **Status:** Accepted for the #148 retrospective comparison.
- **Decision:** Keep the raw-box prior as the EI baseline. Archive the chronological Skills-trained fits and adopt the retraining method only within this experiment.
- **Evidence:** The registered 2023–25 regular-season comparison against raw-box EI yielded −0.561 MSE [−1.520, +0.331] across 418,479 possessions. The interval crossed zero. The descriptive comparison against applied Skills yielded −0.939 [−1.362, −0.505]. The offense K0 diagnostic passed the registered comparison to Zero and One-stat. The defense diagnostic did not meet that rule.
- **Scope:** The experiment uses already examined seasons with retrospective source captures. The Skills-trained fit remains a research artifact. Production or prospective model changes require their own registration.
- **Links:** [Results](research/skills-spm-retraining.md), [Protocol](research/skills-spm-retraining-protocol.md), [#148](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/148), ADR-0037

## ADR-0044 — Tiered evidence policy and semantic validation for V2-free sources

- **Date:** 2026-11-28
- **Status:** Accepted (maintainer decision on #133). The validation protocol it calls for is registered separately. It must be independently reviewed before it is frozen, and it must pass before any adoption.
- **Evidence class:** Original (policy). The basis is Inferred from the #160 audit and the two failed #133 runs.
- **Decision:**
  - **Correctness standard.** Validate V2-free event paths for basketball-semantic correctness, not for exact agreement with legacy V2 parser classes. The revision-2 L8 disagreement is an example. V2 codes flopping as foul action 32, which pbpstats leaves unclassified. That is a limitation of the legacy parser, not evidence of incorrect semantics. A new protocol evaluates the documented NBA rule, score allocation, possession retention and lineup effects explicitly.
  - **Evidence tiers.** Each game or possession set carries one tier:
    - **T1, independently verified.** Corroborated by a source with independently established event capture.
    - **T2, reconciled and corroborated.** Every hard check passes, and separate implementations agree even though they share upstream NBA lineage, for example Bill Mill's V3 reconstruction and Bentes's CDN-derived tables.
    - **T3, insufficiently verified.** Hard checks pass, but corroboration is missing or too weak to meet the registered requirements.
    - **T4, failed.** Any hard check fails.
  - **Quarantine.** Ambiguous or contradictory observations are quarantined in every tier.
  - **Hard requirements.** Every tier keeps the hard requirements unchanged: final and period scores, player minutes, plus-minus, lineup identity, possession boundaries, offense ownership, and #138's negative controls.
  - **Full-game reference no longer required.** A completely independently observed full-game event stream is not a prerequisite for *conditional research* use. If the registered protocol passes, the path may be adopted into a separately versioned conditional research pipeline. The protocol states which tiers that pipeline admits.
  - **Canonical promotion.** Requires independent review and demonstrated compatibility with the canonical V2 builds.
- **Unchanged:**
  - ADR-0033 and both failed #133 verdicts stand and are not reclassified.
  - Previously examined data remain development evidence, including 2023–24 and 2024–25 for V3 paths.
  - Quantitative limits are registered before any new evaluation cohort is opened.
  - The box-only prospective shadow protocol (#44) is untouched.
  - Free sources come first. Paid samples, such as BigDataBall, may be investigated, but any purchase needs separate approval with its cost.
- **Links:** [#133](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/133), [#160 audit](research/machine-only-possession-source-audit.md), ADR-0022, ADR-0033, ADR-0034

## ADR-0045 — Regular-season-only training sensitivity for near-threshold seasons

- **Date:** 2026-11-28
- **Status:** Accepted (maintainer decision on #162). Experimental cohort only.
- **Decision:**
  - **What is approved.** A separately registered experimental training cohort may include the fully reconciled regular-season games of the four near-threshold seasons and exclude their playoff data.
  - **Requirements.** The existing regular-season coverage and correctness requirements still apply. Missingness and player exposure are assessed, and the cohort is compared against matched frozen references.
  - **2002–03.** Restricted to the longer RAPM history where appropriate.
- **Unchanged:**
  - Canonical season eligibility (ADR-0022) is not changed silently.
  - Targeted recovery of missing playoff games may continue where useful, but it must not block the regular-season experiment.
- **Links:** [#162](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/162), [#161 cohort](research/expanded-rapm-cohort.md), [playoff audit](research/historical-playoff-recovery-audit.md)

## ADR-0046 — Durable replay tags for squash-merged experiment commits

- **Date:** 2026-11-28
- **Status:** Accepted (maintainer direction).
- **Decision:** Any backticked commit hash in `docs/` that resolves in this repository but is not reachable from `main` gets a `replay/<12-hex>` tag on the remote. This matters because archived receipts and run manifests bind exact commits; the #182 scorer, for example, binds its `head_commit`. `scripts/replay_tags.py --create` finds those commits and creates local tags. Pushing them is a separate step: `git push origin 'refs/tags/replay/*'`. 75 tags were pushed on 2026-11-28. Rerun both after each squash merge that cites new commits.
- **Consequence:** A feature branch can be deleted once every commit cited from it is tagged. The script does not cover commits cited without backticks, or commits from other clones that were never pushed. The archived #148 run commit `8fe3528` is one such commit; its tree is preserved as `a8c6f16`.
- **Links:** [#171 audit note 1](research/data-quality-v2-audit.md#non-blocking-notes)

## ADR-0047 — Staged qualification of in-season V2-free sources by season type

- **Date:** 2026-11-29
- **Status:** Accepted (maintainer decisions on #191, 2026-11-29). The [revision-4 protocol](research/v3-event-path-protocol-r4.md) applies it. That protocol is independently reviewed before it is frozen.
- **Evidence class:** Original (policy).
- **Decision:**
  - **Stages.** An in-season V2-free source qualifies separately for each season type. Each stage has its own registered cohort, runs and verdict, with unchanged limits.
    - **Regular-season stage.** Runs on early-season games, so regular-season acceptance need not wait for the playoffs.
    - **Playoff stage.** Stays pending until the season's playoffs are complete and archived. Until it passes, no playoff game from a V3-only season is admitted.
    - Neither stage's result changes the other's.
  - **Mechanical cohorts.** A cohort is fixed from inventory alone, before any event value is read: the box log's game dates and the archive's game IDs (`scripts/v3_r4_cohort.py`). A cohort smaller than the registered minimum waits for a later archive, with no other choice.
  - **Pin-only commit.** Pins for files that do not exist at registration are added afterwards in one commit. That commit may change only data tables and run records, it must land before the first run, and it is not a deviation.
  - **Unexposed remainder.** Games after a stage's cutoff are not read by that stage. They stay unexposed for a later registration if the stage fails.
  - **Acceptance scope.** A passing stage admits that season type's games to the separately versioned conditional research pipeline (ADR-0044, tier `conditional_t2`). It admits them through the frozen adapter, under the operating gates the protocol registers.
    - **Earlier exposed seasons.** Rebuilding an earlier exposed season with the accepted adapter needs maintainer sign-off. Each such season must pass every stage limit, and its rows carry `development_exposed` provenance. They are applications of an accepted source, not evidence for it.
      - **2025–26 regular season: approved 2026-11-29**, for #166, after registration (`a0070cf`) and before any Stage R input was published or read. It resolves the sign-off that protocol §5 leaves pending; the frozen protocol file is not edited. It takes effect only if Stage R passes. It admits only games that pass, from the 1,215-game cohort of §3.4, and needs every R1–R8 limit as a regular-season stage at the registration commit; if any limit fails, 2025–26 is not admitted and Stage R's verdict is unchanged. No other season, and no playoff game, is approved.
  - **Separation from model outcomes.** Source validation reads events, possessions and corroborating feeds to test reconstruction. It computes no model output and is not a model-outcome holdout.
    - Model use of these rows needs its own registration before its outcomes.
    - A game that has already been played cannot be counted as prospective for any model registered afterwards.
- **Unchanged:**
  - ADR-0044's tiers, hard requirements and quantitative limits.
  - The failed verdicts of ADR-0033 and #133 revisions 1–3.
  - The 97% coverage floor per season type.
  - The #42 holdout and the #44 box-only prospective shadow protocol, with its denominator and receipts.
- **Links:** [#191](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/191), [#133](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/133), [#166](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/166), [#167](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/167), ADR-0022, ADR-0044

## ADR-0048 — Maintainer decisions on direct capture, next-day admission and mirror captures

- **Date:** 2026-11-30
- **Status:** Accepted (maintainer decisions on the #214, #216 and #217 approval requests, 2026-11-30). Each approved item still needs its own registration or review where noted. Nothing here changes a frozen protocol or verdict.
- **Evidence class:** Original (policy).
- **Decisions (as given by the maintainer):**
  - **Direct NBA agent access.** Do not bypass crawler restrictions or access controls.
  - **Direct NBA transaction capture.** Deferred until permitted access is established.
  - **Original Stage R** (ADR-0047). Preserved unchanged while awaiting Shufinskiy.
  - **Alternative qualification.** To be registered separately, explicitly accounting for overlapping exposure.
  - **liveData requirement.** Develop a bounded V3-only alternative, using exposed seasons only, to raise coverage above 97% through additional event semantics, player substitution information, box-score reconciliation and permitted corroborating feeds.
  - **V3-derived shot detail.** Development and validation approved.
  - **Bill Mill raw mirror.** Investigate permitted use and shared-lineage limitations before approval.
  - **Universal 48-hour finality requirement.** Not adopted yet; measure actual revision behavior. A prospective forecast may use the data version available at prediction time, provided that version passes its registered quality requirements and remains immutable for reproducibility; subsequent corrections create new revisions and do not rewrite old forecasts. Tiers:
    - preliminary, versioned data: potential next-day forecasting after separate validation;
    - independently reconciled data: higher-confidence model updates;
    - finalized historical data: training and research archives.
    Investigate and register a safe next-day admission path. Existing source gates are not relaxed silently.
  - **Metadata-only latency monitoring.** Approved.
  - **Weekly tracking mirror captures.** Approved subject to permitted private research use.
  - **Weekly birthdate/roster mirror captures.** Approved subject to permitted use.
  - **Prospective roster census.** Prioritized.
  - **Retrospective tracking experiment** (#221). Approved.
  - **Commit-dated tracking sensitivity.** Approved with retrospective labeling.
  - **Additional rebounding and speed/distance tracking.** Audit after higher-priority work.
- **Implementation notes (lead session; not additional maintainer decisions):**
  - Evidence for the access decision: `www.nba.com/robots.txt` disallows `anthropic-ai`, `ClaudeBot` and `Claude-Web` ([feasibility](research/direct-capture-feasibility.md)). While that policy stands, agents make no requests to NBA hosts for data.
  - The V3-only alternative is a new, separately registered path. It is not a revision of #133 revisions 1–3, whose ADR-0033 outcome rule stands. Its starting point is the frozen V3-native fallback's acceptance of about 86–87% of 2023–25 games (r4 §2, as reported in the feasibility doc); the 97% floor and R1–R8 are unchanged. Shot-detail validation likewise uses exposed seasons.
  - An alternative qualification states, before any value is read, how its cohort relates to Stage R's cohort and unexposed remainder. The [Stage D draft](research/direct-capture-qualification-proposal.md) remains unregistered.
  - A preliminary next-day tier would need a future ADR amending ADR-0040's `strict_rolling` finality rule and ADR-0041 before any use.
  - Latency monitoring is read as recording dataset names, update times, sizes and digests only, with no values from unexposed seasons. The census uses permitted sources only.
  - The shared-lineage concern for Bill Mill is that its `rotations.py` builds C1 from the same raw bundles (feasibility §2.2; to be verified in #255).
- **Unchanged:** ADR-0033, ADR-0044 and ADR-0047, all registered protocols and every failed verdict; the 97% coverage floor and R1–R8 limits; the #42 holdout and the #44 shadow protocol.
- **Follow-up issues:** #253 (V3-only failure diagnosis), #254 (V3-derived shot detail), #255 (revision measurement, next-day admission, latency monitor, Bill Mill permitted use), #256 (weekly mirror captures and roster census), #257 (rebounding and speed/distance audit).
- **Links:** [#214](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/214), [#216](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/216), [#217](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/217), [#219](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/219), [feasibility](research/direct-capture-feasibility.md), [tracking audit](research/defensive-tracking-refresh-audit.md), [age and roster inputs](research/player-age-roster-inputs.md), ADR-0040, ADR-0041, ADR-0047

## ADR-0049 — Maintainer rulings on V3 shot equivalence, V3 fallback ceiling, latency monitoring, Bill Mill mirror and weekly mirror captures

- **Date:** 2026-11-30
- **Status:** Accepted (maintainer rulings on #259/PR #264, #253/PR #265, #255/PR #263 and #256/PR #262, 2026-11-30). Nothing here changes a frozen protocol, frozen adapter or prior failed verdict.
- **Evidence class:** Original (policy).
- **Decisions (as given by the maintainer):**
  - **V3-derived shots (#254, #259, PR #264).** Merge PR #264 and rule the six unexplained both-located shot coordinate disagreements acceptable for future separately registered, non-frozen paths, given byte-for-byte pilot and RAPM build equivalence across all 151 tested exposed games (including all 31 games with shot-input differences). This ruling holds only while build outputs do not depend on shot coordinates; any future path or feature reading `LOC_X`, `LOC_Y`, shot type or heave flags must re-validate. Frozen `shotdetail`-backed paths remain unchanged.
  - **V3-only (`liveData`-free) fallback ceiling (#253, PR #265).** Merge #253, keep Stage R (ADR-0047) waiting on the Shufinskiy `liveData` release without relaxing R2's 97% floor or C2 independence, and defer implementing the bounded `v3-native-2` fallback slot repairs as an optional follow-up issue (#266).
  - **14-day metadata-only latency monitor (#255, PR #263).** Approve installation and operation of the staged hourly metadata-only latency monitor (`com.basketball-intelligence-lab.latency-monitor`) for 14 UTC dates.
  - **Bill Mill raw mirror (#255, PR #263).** Adopt the report's recommendation: retain read-only private research use on exposed seasons (≤ 2025–26) with NBA.com and Bill Mill attribution and no redistribution; do not approve the mirror as a standing 2026–27 byte source unless (a) the IP-block routing posture is explicitly accepted, (b) written permission or terms are obtained from the publisher, and (c) C1 is excluded from counting toward R5/R8 independent corroboration on any game whose V3 or box bytes come from the mirror.
  - **Next-day admission tiers and ADR-0040/0041 amendment (#255, PR #263).** Defer any ADR amending ADR-0040's `strict_rolling` finality rule and ADR-0041 until the 14-day latency monitor completes and a qualified byte route is established. The [next-day admission draft](research/next-day-admission-proposal.md) remains unregistered.
  - **Weekly mirror captures and prospective roster census (#256, PR #262).** Accept the prospective roster census contract ([mirror captures §3–4](research/mirror-captures-and-roster-census.md), including that lag-window events and disagreements leave players and affected teams unknown rather than guessed) and approve installation and operation of the two weekly `launchd` jobs (`com.basketball-intelligence-lab.mirror-roster` and `com.basketball-intelligence-lab.mirror-tracking`). Keep the weekly cadence; do not enable the optional 14-day daily roster trial.
- **Implementation notes (lead session; not additional maintainer decisions):**
  - PR #264 (#259) merged as `7cc6412`. Any future non-frozen entry point adopting V3-derived shots still requires its own protocol registration and validation check.
  - PR #265 (#253) merged as `5e65de3` after fresh-context independent review and blocker fixes (`a533d71`). Deferred optional child issue filed as #266 (`scope: optional`).
  - Live verification on 2026-11-30 confirmed all three `launchd` jobs (`latency-monitor`, `mirror-roster`, `mirror-tracking`) were already installed from the reviewed `origin/main` commits (`dac2afe` / `c83a4b6`), loaded in `launchctl` with exit status `0` and empty stderr, and had completed initial live captures (`latency-monitor`: `2026-11-30/20Z` and `21Z`, window through `2026-12-13` UTC; `mirror-roster`: 529 rows, 0 failures; `mirror-tracking`: 8 requests, 0 failures).
- **Unchanged:** ADR-0022, ADR-0033, ADR-0040, ADR-0041, ADR-0044, ADR-0047 and ADR-0048; all frozen protocols, frozen adapters and failed verdicts; the 97% coverage floor and R1–R8 limits; the #42 holdout and the #44/#55 live protocols.
- **Links:** [#253](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/253), [#254](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/254), [#255](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/255), [#256](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/256), [#259](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/259), [#266](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/266), [V3 shot mapping](research/v3-shot-mapping.md), [V3 fallback diagnosis](research/v3-fallback-failure-diagnosis.md), [possession revision behavior](research/possession-revision-behavior.md), [next-day admission draft](research/next-day-admission-proposal.md), [mirror captures and roster census](research/mirror-captures-and-roster-census.md), ADR-0040, ADR-0041, ADR-0047, ADR-0048

## ADR-0050 — Use the public Bill Mill archive for bounded source research

- **Date:** 2026-12-01.
- **Status:** Accepted maintainer instruction for the current EPM follow-up.
- **Decision:** Additional Bill Mill publisher permission is no longer a project prerequisite. Proceed with the public archive directly for offline development and observation-clock checks.
- **Limits:** This decision authorizes source research. Standing 2026–27 data capture, upstream IP-routing decisions, R5/R8 source independence, and admission to frozen or prospective evaluation remain governed by their existing approvals. Direct NBA access restrictions and the #44/#55/#256 collection schedules continue to apply.
- **Evidence:** [Roster investigation and replay](research/epm-roster-source-follow-up.md) · [#282](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/282)

## ADR-0051 — User-operated local data collection, tiered modern admission, pragmatic roster reconciliation, and scoped R2 authorization

- **Date:** 2026-12-01.
- **Status:** Accepted (maintainer decisions on data foundation reset, issue reconciliation, and `#228` Option B). Supersedes operational bottlenecks in ADR-0040, ADR-0041, ADR-0044, ADR-0047, ADR-0048, and ADR-0049 while preserving all scientific integrity rules and frozen baselines.
- **Evidence class:** Original (policy).
- **Decisions (as authorized by the maintainer):**
  - **User-operated Mac mini local data collection.** Authorize polite, rate-limited, user-run `launchd` collector jobs on the maintainer's Mac mini to store public JSON/PDF/Parquet datasets into private local storage (`data/raw/local-captures/`) with immutable SHA-256 receipts, observed UTC retrieval clocks, and zero redistribution:
    - **Official NBA public CDN (`cdn.nba.com`):** nightly `liveData` play-by-play, box scores, and `scheduleLeagueV2` / `todaysScoreboard_00` JSONs.
    - **Official NBA Stats (`stats.nba.com`):** daily `NBA_Player_Movement.json` snapshots and periodic tracking/shot/hustle/combine tables.
    - **Open GitHub mirrors:** SportsDataverse (`V3`, `GameRotation`, box, matchups, hustle, rim defense, rosters) and Bentes (corroboration).
    - **Official NBA Injury Reports (`#55`):** continue existing pregame PDF capture.
    - **Optional ESPN public JSON (`site.api.espn.com`):** authorized as a private-research corroborator for injuries, pregame starting lineups, and evaluation-only market spreads (no redistribution).
    - **Exclusions:** Do not scrape sites that explicitly prohibit automated crawling or enforce anti-bot blocks (e.g., Basketball-Reference / Sports Reference). AI agents never bypass `robots.txt` or access controls; agents author and offline-test collector scripts and `launchd` templates, and the maintainer installs and runs them locally.
  - **Tiered warehouse admission (`gold` / `silver`) and decoupling from `#191`.**
    - **`gold`:** Multi-source corroborated historical seasons passing all 26 per-game accounting checks (`≥ 97%` coverage; the existing 16 verified seasons).
    - **`silver`:** Modern seasons (2025–26, 2026–27+) built from `cdn.nba.com` `liveData` + `V3` and/or SportsDataverse `V3` + `GameRotation` (with `v3-native-2` fallback where needed), where every admitted game still passes all 26 hard per-game accounting checks, with a pragmatic **`≥ 95%` regular-season coverage floor** and explicit quarantine/missingness reporting.
    - Deterministic data parsers/adapters are verified by accounting invariants, unit/fixture tests, and coverage reports rather than unexposed-cohort ceremonies; strict unexposed/prospective holdouts remain mandatory for predictive models.
    - Decouple `#166` (2025–26 regular-season backfill) from `#191` Stage R; close `#191`, `#162`, and `#163` as `not planned` while preserving all prior results and ADRs.
  - **Immediate 3-tier next-day finality (amends ADR-0040 / ADR-0041 / ADR-0049).** Activate the ADR-0048 3-tier finality policy immediately (`preliminary` versioned next-day → `reconciled` → `finalized` historical) without waiting for the 14-day `#255` mirror latency monitor (`2026-12-13` UTC). Late upstream corrections create new immutable revisions without rewriting prior forecast receipts.
  - **Pragmatic contemporaneous roster and availability contract (`#282` → `#170` → `#240`).** Add daily pre-tip Mac mini captures of `NBA_Player_Movement.json` + active rosters alongside `#55` injury reports, approve the reviewed 5-player spelling/alias ledger from PR `#286`, and handle rare same-day transactions between the morning snapshot and tip-off via a documented fallback with explicit unmatched-rate reporting rather than marking entire teams unknown (`0/33`).
  - **Scoped Maintainer Waiver for R2 (`#228` Option B).** Authorize historical R2 development for DARKO (`#45`) and LEBRON (`#46`) on the already-audited 2004–25 canonical warehouse while live 2026–27 on-court refresh (`#167`) and prospective shadow accumulation (`#44`/`#55`) run in parallel.
- **OpenRAPM historical replay extension (2026-12-04).** The maintainer authorized M10d to use the same played-date clock as the DARKO and LEBRON historical studies on the pinned 2004–26 gold and silver warehouse. Every game-derived fit input requires `game_date < cutoff`. The November 2026 capture dates are provenance. The 2023–25 gold folds were previously inspected and the 2025–26 silver fold was development-exposed. Season roster height/weight and documented possession-attribution proxies are acceptable. Missing game-level hustle remains missing in the daily model. [#340](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/340) · [OpenRAPM clock](research/openrapm-methodology.md#clock-contracts)
- **Unchanged:** ADR-0001 (zero EPM-label training), zero temporal leakage, zero oracle minutes in pregame forecasts, all 26 per-game accounting invariants for every admitted game (`gold` and `silver`), immutable SHA-256 receipts, preserved negative verdicts (including ADR-0033), and untouched frozen baselines (`ei-v1-daily-r1pp-frozen`, `#42`, `#44`).
- **Links:** [#45](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/45), [#46](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/46), [#162](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/162), [#163](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/163), [#166](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/166), [#167](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/167), [#170](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/170), [#191](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/191), [#212](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/212), [#219](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/219), [#228](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/228), [#240](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/240), [#282](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/282)

## ADR-0052 — LEBRON reference versions and use of published LEBRON values

- **Date:** 2026-12-03.
- **Status:** Accepted. The maintainer decided to replicate both versions and to store published values. The details follow the [LEBRON specification](research/lebron-methodology.md).
- **Evidence class:** Original (policy). The methodology claims carry their own labels in the specification.
- **Decisions:**
  - **Two reference configurations on one pipeline.** BIL replicates two configurations:
    - `lebron-classic`: the NBA writeups of 2020–22. It uses boxPIPM weights, per-archetype padding (S9) toward archetype means, 12 roles, and single-season luck-adjusted RAPM regularized toward the box prior.
    - `lebron-2026`: the WNBA methodology page as displayed on 2026-12-03, applied to the NBA. That means 10-year decay-weighted RAPM and soft GMM archetypes, both undated page text, plus the box-prior formula change dated 2026-06-30, which fits offense and defense separately.

    Both are references and neither is an innovation arm. Whether the NBA product adopted the 2026 configuration is Inferred. Both are reported, and neither is ranked as "the" reference. Neither may be chosen or relabeled based on agreement with published LEBRON.
  - **Published method inputs are not LEBRON outputs.** The boxPIPM coefficients (Goldstein, 2018) and Medvedovsky's padding constants (2020) are documented method inputs and may be used directly.
  - **Role inputs are a proxy.** Synergy play types and drive tracking are unavailable. The play-by-play role proxy (#315) is Original/Experimental, and reports must say so.
  - **Published LEBRON values.** These rules supersede the first version of this ADR, which allowed only manual maintainer exports. The maintainer directed a broad search for snapshots on 2026-12-03 (#322).
    - **Purpose:** storage is for post-freeze agreement diagnostics only. The values never enter training, selection, tuning, calibration or the choice of configuration.
    - **Capture routes:**
      - (a) Agents may capture archived BBall Index pages from public archives such as the Internet Archive with `scripts/capture_lebron_wayback.py`.
      - (b) Agents may capture public third-party GitHub copies, with their git history, using `scripts/capture_lebron_github.py`. A commit time is an upper bound on publication time. These copies are a secondary provenance tier and must be labeled so in any diagnostic. A third-party repository's license cannot grant rights to BBall Index data.
      - (c) The maintainer may run `scripts/capture_lebron_live.py` locally against the live site, since agents must not fetch `bball-index.com/api/`, which its robots.txt disallows.
      - (d) Agents may run `scripts/capture_lebron_static.py`, which requests the per-season files the app loads from `/data/nba/lebron/<season>.json`. The maintainer's live run of 2026-12-04 found these files, and robots.txt allows `/data/`. Agents must not decode or decrypt `/api/` responses, some of which are encrypted, and must not use signed-in access.

      Other mirrors whose robots.txt disallows the path, such as `nbarapm.com/load/`, are not captured.
    - **Terms:** nobody has reviewed the BBall Index terms text, because the page is client-rendered. The original decision required that review before any capture. On 2026-12-03 the maintainer instead directed agents to look for LEBRON data in the Internet Archive and other public copies, and offered to run the live-site script locally. Routes (a) to (c) rely on that direction. Route (d) was added by an agent on 2026-12-04, after the maintainer's live run found the `/data/` files: the maintainer's stated concern in offering local runs was robots.txt, which allows `/data/`. The maintainer approved route (d) on 2026-12-04 (PR #326). Use stays private and noncommercial, with no redistribution.
    - **Storage:** raw files and per-snapshot receipts go under `data/raw/external/bball-index/{wayback,github,live/<date>}/`. Each capture is a dated snapshot.
    - **Reading before the freeze:** no agent or BIL code reads raw files under `data/raw/external/bball-index/` until #318 commits a freeze record. There is one exception: the capture scripts may parse them to write schema-only outputs (column or field names or counts, row and season counts, receipts) under `data/interim/bball-index-schema/`. Agents may read those outputs, and the live script's `endpoints.json`, which holds URLs and shapes.
    - **Commits:** nothing from these files is committed except aggregate agreement statistics, attributed to BBall Index.
  - **Expected LEBRON is out of scope** for M10, as are the age-curve forecasting tools.
- **Unchanged:** ADR-0001, ADR-0051, the project plan's rules 1–8 (now applied to LEBRON outputs as well as EPM), zero temporal leakage, and all frozen baselines.
- **Links:** [#46](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/46), [#313](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/313), [#315](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/315), [#318](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/318), [specification](research/lebron-methodology.md), ADR-0001, ADR-0051

## ADR-0053 — LEBRON v2 reference: fixed α, recent level and model-row p̂

- **Date:** 2026-12-05.
- **Status:** Accepted. #392 records the maintainer's authorization to consolidate and freeze a v2 reference.
- **Evidence class:** Experimental. Every selection was made on development folds (before 2023-07-01). The outer results are in [lebron-validation-v2.md](research/lebron-validation-v2.md).
- **Decisions:**
  - **v2 replaces v1 as the LEBRON reference entering M11.** Both configurations (`lebron-classic`, `lebron-2026`) use:
    - a fixed ridge α, independent of the window's size, selected as 3,000 for both
    - a recent possession level: `recent:30` for `classic`, `recent:90` for `2026`
    - variant A's offense target from model-row p̂ (`lebron-luck-v4`)

    Build `lebron-rapm-v3`, freeze record `docs/research/lebron-freeze-v2.json`. S8's α = λ·n/2 is kept only for v1 comparison arms and v1's next-season label.
  - **Promotion rule.** A change enters the reference only if it beats the current reference on development folds, with game-clustered 95% intervals below 0. v2's gate required that for `classic` overall and in days 0–14, and for `2026` overall, on all development folds and on the held-out 2020–23 seasons. It passed. Under the same rule the smoothed box-prior candidate was not promoted; `lebron-box-prior-v3` stays.
  - **Excluded:**
    - dropping `pts` from the box-prior offense ridge
    - weights normalized to sum 1
    - team-level opponent-shooting X
    - a scaled boxPIPM for `classic` (#382, #384)
  - **Provenance.** The v1 records stay unchanged. v1 code runs at `96a711e`, and the retired #381, #382 and #384 study modules at `c4cdc94`.
  - This amends ADR-0052's two-configuration scope only in method version. The rules on published LEBRON values are unchanged: the v2 agreement diagnostic ran after the v2 freeze.
- **Known costs:**
  - `2026` is worse in the first two weeks (Gold +2.6).
  - `2026` next-season weighted RMSE is higher (+0.07).
  - `classic` year-to-year stability is lower (−0.07).
- **Links:** [#392](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/392), [#381](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/381), [#382](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/382), [#384](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/384), [#376](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/376), ADR-0052

## ADR-0054 — PIPM reference and use of published PIPM values

- **Date:** 2026-12-06.
- **Status:** Accepted. On 2026-12-06 the maintainer assigned M10b (#328) to Claude in parallel with Codex's M11 work. The decisions are recorded on #329 and follow the [PIPM specification](research/pipm-methodology.md).
- **Evidence class:** Original (policy). The methodology claims carry their own labels in the specification.
- **Decisions:**
  - **One pipeline, two coefficient sets.** `pipm-classic` applies Goldstein's 2018 published box and second-stage coefficients, both shrinkage steps and a BPM-style team adjustment, and is the documented reference. `pipm-refit` refits both coefficient sets on BIL's independent RAPM targets (#28) with dated parents, using data before 2023-07-01 for the evaluation seasons. It is Experimental. Both are reported, and neither may be chosen or relabeled by agreement with published PIPM.
  - **Published method inputs are not PIPM outputs.** The boxPIPM and combination coefficients, the shrinkage constants (3936 minutes; 350 minutes at −1.7; 450 minutes at −0.3), the Wins Added constants (13.98, 0.426) and S7's padding constants may be used directly.
  - **Zero PIPM labels.** No published PIPM value enters training, selection, shrinkage, re-centering, team-adjustment choice, calibration or the choice of configuration. That covers Goldstein's spreadsheets, BBall Index tables, archived snapshots and in-text examples. Published values may be used only for an aggregate agreement diagnostic after #332 commits its freeze record. The repository holds only aggregate statistics, with attribution. Agreement is not evidence of accuracy (project plan rule 5).
  - **No capture is authorized here.** Any capture of published PIPM (#333) needs its own route and data-rights check under ADR-0051, with raw files stored privately and unread before the freeze. #333 stays blocked until that route is approved. *(Superseded for #333 by the 2026-12-06 amendment below.)*
  - **Forecasting estimand.** The as-of rating regresses toward the player's prior-season PIPM instead of S5's replacement level (Original). The literal current-season-only form is a preregistered ablation.
  - **Capture route for #333 (amendment, 2026-12-06).** The maintainer asked an agent to carry out #333 after the #332 freeze record (`94f426e`) was committed. That request is recorded as approval of the two agent routes #333 names, which are ADR-0052's routes (a) and (b) applied to PIPM: Internet Archive snapshots of BBall Index and Goldstein-hosted PIPM pages, and public third-party GitHub copies as a labeled secondary tier. Apart from reading robots.txt, requests go only to the Internet Archive and GitHub, never to the origin sites. Archived paths that the origin's robots.txt disallows, the live site, `/api/` endpoints and signed-in access are excluded. `scripts/capture_pipm_archive.py` stores raw files and receipts under `data/raw/external/pipm/` and schema-only manifests under `data/interim/pipm-schema/`. Published values remain agreement-only, and the repository holds only aggregate statistics with attribution. The data-rights position is the one ADR-0052 recorded: the BBall Index terms text has not been reviewed, and use stays private and noncommercial.
  - **Frozen LEBRON code is read-only.** PIPM may import `bil.models.lebron` helpers and read its artifacts but must not edit `src/bil/models/lebron/`, because `lebron-freeze-v2.json` hashes its modules and artifacts.
- **Unchanged:** ADR-0001, ADR-0051, ADR-0052, ADR-0053, the project plan's rules 1–8 (now applied to PIPM outputs as well), zero temporal leakage, and all frozen baselines.
- **Links:** [#328](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/328), [#329](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/329), [#332](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/332), [#333](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/333), [specification](research/pipm-methodology.md), ADR-0051, ADR-0052, ADR-0053

## ADR-0055 — BPM 2.0 reference and use of published BPM values

- **Date:** 2026-12-06.
- **Status:** Accepted. On 2026-12-06 the maintainer asked Claude to work through M10c (#335) autonomously. The decisions are recorded on #336 and follow the [BPM 2.0 specification](research/bpm-methodology.md).
- **Evidence class:** Original (policy). The methodology claims carry their own labels in the specification.
- **Decisions:**
  - **One reference configuration.** `bpm2` applies Myers's 2020 published position, role, BPM and OBPM coefficients, the team-context points adjustment, the team adjustment with lead correction, and VORP. It is never refit; refitting box coefficients on BIL's RAPM is the M3 box SPM's role. Readings S8 leaves open are fixed in the specification and tested as preregistered ablations, never chosen by agreement with published BPM.
  - **Published method inputs are not BPM outputs.** S8's coefficients, the 0.33 threshold, the 50-minute position and role shrinkage, the team-adjustment and lead-correction rule (0.35 per point of lead, half applied), the small-sample rule (−4.75 + 0.175 · ReMPG, (450 − MP)/3 minutes) and the −2.0 replacement level may be used directly. S8's LeBron 2017 arithmetic is a unit-test fixture only.
  - **Zero BPM labels.** No published BPM, OBPM, DBPM or VORP value enters fitting, the points-context baseline, the team target, variant choice, calibration or shrinkage. That covers Basketball-Reference tables, S8's player lists and its linked spreadsheet. Published values may be used only for #339's aggregate agreement audit after #338 commits its freeze record.
  - **Sports Reference data use.** Agents read only the S8 methodology page (allowed by robots.txt, one read on 2026-12-06) and fetch no Basketball-Reference data pages. #339 uses a small manually checked or maintainer-supplied table, stored privately; the repository holds only aggregate statistics with attribution. This follows ADR-0051's exclusion of automated Sports Reference collection.
  - **Forecasting estimand.** The as-of rating applies S8's small-sample weight toward the player's prior-season BPM, itself regressed with S8's small-sample rule at his prior-season MP and G, where one exists (Original). Amended 2026-12-06 before the #338 freeze, after #337's build showed unregressed cameo targets above 100 (Original). S8's ReMPG estimate for everyone is a preregistered ablation.
  - **Amended at #414 (2026-12-08), after the v1 freeze and scoring.**
    - What changed: `bpm-rating-v4` makes L̄ two-sided, so its league mean is 0, and adds a post-season as-of cutoff. Both are implementation corrections from a cross-model review. Nothing was tuned to published values.
    - One more read of S8 (robots-checked) confirmed that BPM 2.0 has no 120% team multiplier and that B is unpublished.
    - `bpm-freeze-v1` and `xpm-freeze-v1` are now historical. They are verified against their freeze commits, and rescoring needs a replay or `bpm-freeze-v2`, which comes after #403.
    - `bpm-freeze-v2` was committed at `eef948c`, after #403 (ADR-0058), and v4 was rescored under it. No verdict changed ([v2 rescore](research/bpm-validation.md#v2-rescore-on-bpm-rating-v4-414)). The #339 published-BPM audit changed no constant; its implied ΔB is not adopted.
  - **Frozen code is read-only.** BPM may import `bil.models.lebron` and `bil.models.pipm` helpers and read their artifacts but must not edit those packages, because their freeze records hash them.
- **Unchanged:** ADR-0001, ADR-0051, ADR-0052, ADR-0053, ADR-0054, the project plan's rules 1–8 (now applied to BPM outputs as well), zero temporal leakage (the fixed fit-era constants, S8's coefficients and the `pts-fit` baseline, are labeled as overlapping pre-2016 development seasons; specification §3.5 and §4), and all frozen baselines.
- **Links:** [#335](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/335), [#336](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/336), [#337](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/337), [#338](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/338), [#339](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/339), [specification](research/bpm-methodology.md), ADR-0051, ADR-0054

## ADR-0056 — xPM architectural reference and use of published xPM values

- **Date:** 2026-12-07.
- **Status:** Accepted. On 2026-12-06 the maintainer asked Claude to work through M11a (#350) autonomously; decisions follow the [xPM specification](research/xpm-methodology.md).
- **Evidence class:** Original (policy). The methodology claims carry their own labels in the specification.
- **Decisions:**
  - **Architectural replication, not constant recovery.** `xpm` implements xpmhoops.com's five published steps on BIL's canonical possessions: luck adjustment, game-state time-decayed ridge RAPM, the box and demographic prior, the future-margin-tuned stack, and the team-game layer. Every undisclosed form gets one Original or Inferred rule and at most one preregistered alternative. BIL does not chase undisclosed constants, and no form is searched on 2023+ outcomes or against published xPM values (specification §5, exit gate).
  - **Zero xPM labels and zero game lines.** No published xPM rating, forecast, game-odds value, frozen layer (including the live test's −3.82 fill), live-test snapshot or betting line enters training, selection, tuning, calibration, centering, the choice of overlap or B2B form, or arm choice.
  - **Published method inputs are not xPM outputs.** The 100% FT, 100% 3PA and 25% 2PA luck weights, the −2 per 100 replacement level, the 6- and 38-minute redistribution caps, and the live-test protocol's back-to-back coefficient (−1.70 per 100) may be used directly. The B2B constant was fit on 2016–17 to 2025–26, which overlaps BIL's 2023–26 evaluation seasons. It enters only the forecast layer of the arms that use it, which carry that label, and no fit. The stack, home edge, overlap penalty and native game-view margin head all use b̂, which is fit jointly on games before 2023-07-01. `b2b-refit` replaces the forecast-layer −1.70 with b̂, and `b2b-off` with 0; neither retunes anything. The protocol's 0.0197 home edge, averaged over 2021–26, is not used.
  - **Data period.** Every parameter BIL fits uses only data before 2023-07-01, through dated parents as for PIPM and the LEBRON box prior. The only post-2023 information in any arm is the forecast-layer −1.70 in the arms that use it.
  - **Source access.** The lead read the method page once, via the site's JS bundle (`app.6fc66a52e5.js`, SHA-256 `6fc66a52e59c36e2e1f770c128de8d0a4a44da10cfd0069480a3d7099d4f2d91`), and the live-test protocol page (SHA-256 `16de7693b932530116f429a295ab3af249709ae521638232217f8a1e4e77bd6b`) on 2026-12-07. `xpmhoops.com/robots.txt` allows all agents. Published ratings and the site's downloadable data were not downloaded. Runtime values that live only in that data are recorded as Unknown.
  - **Post-freeze aggregate diagnostic permitted.** After #355 commits its freeze record, an agent may download the published rating files from the origin site. This is a deliberate departure from ADR-0054's archive-only route. It is justified by robots.txt (`User-agent: *` / `Allow: /`, read 2026-12-07) and the method page's statement "Every rating and forecast can be downloaded." They are stored privately under `data/raw/external/xpm/` with SHA-256 receipts. Only aggregate statistics with attribution to xpmhoops.com are committed. No terms-of-use page was found, so the terms are unverified. Use stays private and noncommercial. Agreement is not evidence of accuracy (project plan rule 5).
  - **p̂ league recentering (amended 2026-12-07, Original).** Before any #355 freeze, after #352's development-season falsification showed −0.5 to −0.8 per 100 drift inherited from #314's padded p̂ (no 2023+ outcome inspected), xPM's shooter p̂ is shifted by the as-of league gap between realized make rate and mean p̂, by shot class, with a 500-attempt minimum and clipping to [0.001, 0.999] (specification §3.2). It applies to every xPM arm. #314 and LEBRON are untouched.
  - **Per-season-month intercept (amended 2026-12-07, Original).** The xPM ridge fit includes one unpenalized intercept per season and calendar month (per side if separated), because the luck-adjusted target's drift varies within a season (#352, 2021-22 at w25: +1.40 in October to −2.62 per 100 in April). Within-month drift is not absorbed, and #355's `w2-0` arm tests whether it matters (specification §3.3).
  - **Game possessions Npos (amended 2026-12-07, Original, #354).** The stack's tuning target scales by the box-log mean possessions of the two teams for every season, not by the canonical-row count (spec §3.6). Canonical rows are only 0.85 to 0.86 of box-log possessions, which would put the 14 canonical seasons on a different scale from the three box-only seasons and from the frozen #39 pace. `stack_run --npos canonical` keeps the literal reading. No 2023+ outcome inspected.
  - **#355 freeze-time decisions (Original, 2026-12-07).** `gt-weight` and `foul-wide` are recorded as not run; xPM arms get a −2 shared-view game replacement through a wrapper of the canonical loader, with no harness edit; the native game view fits one margin head per scored layer on the b̂ layer (specification §7.1). No 2023+ outcome was inspected.
  - **Frozen code is read-only.** xPM code lives in `src/bil/models/xpm/`. It may import `bil.models.lebron`, `bil.models.pipm`, `bil.models.bpm` and `bil.models.darko` helpers and read their artifacts, but must not edit those packages, because their freeze records hash them. It also leaves `bil.features.box` (`box-v1`) and the #223 RAPM modules unchanged and adds its seven extra box rates in its own package.
- **Unchanged:** ADR-0001, ADR-0051, ADR-0052, ADR-0053, ADR-0054, ADR-0055, the project plan's rules 1–8 (now applied to xPM outputs as well), zero temporal leakage, and all frozen baselines.
- **Links:** [#350](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/350), [#351](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/351), [#352](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/352), [#353](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/353), [#354](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/354), [#355](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/355), [specification](research/xpm-methodology.md), ADR-0051, ADR-0054, ADR-0055

## ADR-0057 — PULSE architectural reference and use of published PULSE values

- **Date:** 2026-12-08.
- **Status:** Accepted. On 2026-12-06 the maintainer asked Claude to work through M11b (#357) autonomously after M11a. Decisions follow the [PULSE specification](research/pulse-methodology.md). Amended by [ADR-0064](#adr-0064--pulse-amendments-after-the-360-gate-failure-exact-block-filter-mle-and-season-pulse-v2) (#475): exact block-filter MLE for θ, uncapped drift and re-entry (the capped re-entry below is superseded), and the Season PULSE v2 fixes.
- **Evidence class:** Original (policy). Methodology claims carry their own labels in the specification.
- **Decisions:**
  - **Architectural replication, not constant recovery.** `season_pulse` and `current_pulse` implement CourtSignal's published mechanisms on BIL's canonical possessions, box logs and shot detail:
    - the regular-season stint design;
    - the walk-forward, player-grouped cross-fitted four-model prior (Ridge 0.4, LightGBM 0.2, XGBoost 0.2, CatBoost 0.2);
    - the REML prior-informed stint ridge;
    - the rolling three-season prior;
    - the stint-level Kalman filter with MLE drift.

    Every undisclosed form gets one Original or Inferred rule and at most one preregistered alternative. No form is searched on 2023+ outcomes or against published PULSE values (specification §5).
  - **Source precedence.** The current research write-up (`/data/research-page.md`, SHA-256 `35c8c154…`) governs. The catalog's older `methods` block (SHA-256 `7184e5a3…`) is used only for the input list and for the 3,000/4,500/300 penalties, which BIL uses as plain-RAPM penalties (Inferred).
  - **Zero PULSE labels.** No published PULSE rating, projection, leaderboard, findings or benchmark file, and none of the write-up's result tables (including its REML penalty ranges), enters training, selection, tuning, calibration, centering, feature choice or arm choice. The stated rules and constants are method inputs and may be used directly: stack weights, the two-season half-life, five groups, the 3,000/4,500/300 penalties (as plain-RAPM penalties, Inferred), the three-season window, and the earlier-seasons-only and MLE rules.
  - **Data period.** Every parameter BIL fits uses only data before 2023-07-01. Evaluation seasons use the 2023 parent, the 2020-23 REML penalties and the frozen Kalman θ. Rolling-prior and Kalman *state* updates on 2023+ games before each date are filtering, not fitting. The frozen 2023 parent departs from CourtSignal's season-by-season refit (Original).
  - **Kalman covariance.** Dense full-history covariance (about 4,518 states) fits in memory (163 MB) and one filtering pass would take 1 to 1.7 hours, but an MLE over it would take hundreds of hours.
    - The pinned design fits θ by MLE with the diagonal filter (`theta_source = "diag-mle"`, Original).
    - Ratings come from an active-cohort block-covariance filter: a cohort of 250 canonical game days, with eviction and capped re-entry.
    - `kalman-diag` (same θ) isolates covariance.
    - A runtime guard is preregistered, and a synthetic-recovery test must pass before any full-history fit (specification §3.7).
  - **Optional dependencies fail closed.** A `pulse` extra pins `lightgbm==4.7.0`, `xgboost==3.4.1` and `catboost==1.2.10`. The primary builds refuse to run without all three; there is no silent reweighting.
  - **Source access and diagnostic.** The lead read the research Markdown, the catalog, robots.txt and the sitemap once each on 2026-12-08. `courtsignal.net/robots.txt` is `User-agent: *` / `Allow: /`, and no terms-of-use page exists (404). No rating or data file was downloaded.
    - **Download timing.** Only after #361 commits its freeze record may an agent download published rating files from the origin site.
    - **Departure from ADR-0054.** This departs from ADR-0054's archive-only route, as ADR-0056 did. Unlike ADR-0056, it rests on robots.txt alone, because CourtSignal does not state that its ratings are downloadable.
    - **Capture limits.** One pass, at most 1 request per second, of named shards listed before the fetch (specification §6). They go privately under `data/raw/external/pulse/` with SHA-256 receipts. Only aggregate statistics with attribution are committed, use stays private and noncommercial, and agreement is not evidence of accuracy (project plan rule 5).
  - **Frozen code is read-only.** PULSE code lives in `src/bil/models/pulse/`. It may import other models' helpers and read their artifacts, but it must not edit packages hashed by existing freeze records: `bil.evaluation`, `lebron`, `pipm`, `bpm`, `darko`, `rapm`, `xpm` and `bil.features.box`.
- **Unchanged:** ADR-0001 and ADR-0051 to ADR-0056 (the post-freeze diagnostic departs from ADR-0054's archive-only route, as stated above), the project plan's rules 1 to 8 (now applied to PULSE outputs as well), zero temporal leakage, and all frozen baselines.
- **Links:** [#357](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/357), [#358](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/358), [#359](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/359), [#360](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/360), [#361](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/361), [specification](research/pulse-methodology.md), ADR-0054, ADR-0056

## ADR-0058 — M11 snapshot-centering bias: additive calibrated view (Option A)

- **Date:** 2026-12-08.
- **Status:** Accepted. On 2026-12-08 the maintainer asked Claude to tackle #403. #403 asked for a choice between Option A and Option B before #348's freeze.
- **Evidence class:** Original (protocol). The bias itself is Documented in #403 and in the #338 addendum.
- **Context.** M11's matched views subtract each role's unweighted snapshot mean. Asymmetric replacement priors and carried inactive players make mean O − mean D strongly negative. That adds the constant −5(mean O − mean D) to every prediction. In Gold regular-season scoring this bias² is 17.9 for PIPM and 28.6 for BPM 2.0, which is enough to invert rankings.
- **Decision: Option A, additive.**
  - The frozen `context_matched` and `context_free` views are unchanged.
  - Every possession score adds `mean_error`, `bias_sq` and `var_mse`.
  - A new `context_calibrated` view adds a per-arm intercept, fit as the arm's mean residual on the shared context head's 2021–23 regular development possessions, before 2023-07-01 ([protocol amendment](research/m11-benchmark-protocol.md#amendment-level-bias-and-the-calibrated-view-403-2026-12-08)).
  - `context_matched` stays the registered primary view, including for #348. `context_calibrated` and `var_mse` are secondary diagnostics.
- **Why not Option B.** Replacing the centering in place would change completed, frozen results: #332 PIPM, #338 BPM, xPM and the #347 parity tables. Option A keeps them reproducible. A minutes-weighted centering was rejected because a snapshot has no common, leakage-free exposure weight across all adapters.
- **Consequences.**
  - `bil.evaluation.m11` and `m11_run` change. So `pipm-freeze-v1`, which hashes them, becomes historical, like `bpm-freeze-v1` and `xpm-freeze-v1`: it is reproducible at its freeze commit.
  - New freezes (`bpm-freeze-v2` and #348) bind the amended code.
  - The M9.6 and #347 parity checks are untouched: native and projected-game parity do not use the matched views.
- **Limitation found on real data (Experimental).**
  - The development intercept does not remove level bias when the snapshot universe drifts between 2021–23 and the outer seasons.
  - In the four-model harness check it reordered Gold regular-season MSE, with leftover bias² up to 4.7.
  - Commit `ff83aae` reverted `c04a797`'s calibrated-primary rule after the Gold and Silver results were seen, on a structural review finding, and restored the original #346 primary. That reversion is outcome-informed.
  - Any further change to #348's primary possession view is also outcome-informed, because Gold and Silver results were seen. That choice is left to the maintainer, with the options listed in the protocol amendment.
- **Unchanged:**
  - ADR-0051 to ADR-0057. ADR-0057's read-only rule for `bil.evaluation` applies to PULSE code, and this change is #403's authorized harness change.
  - The frozen context head.
  - All completed validation results.


## ADR-0059 — LEBRON v2 stays the reference; no v3 for the #395 level

- **Date:** 2026-12-08.
- **Status:** Accepted. Decided by the maintainer after #395 (PR #439), following an outside review (Gemini) that they endorsed.
- **Context.** #395's season-start blend for the `2026` level (`start:90:10000`) passed its preregistered development rule:
  - days 0–14 against v2: −2.07 on development and −3.75 on test
  - overall: −0.16 and −0.35

  Adopting it would need a LEBRON v3: an as-of rebuild, a new freeze and evaluation, and a decision on which freeze M11 pins.
- **Decision.** No LEBRON v3. `lebron-freeze-v2.json` stays the reference, including for M11 (#348). The level is only an additive possession intercept:
  - It changes no player O, D or total rating, no stability or next-season result, and no published agreement.
  - Its gain is small, early-season only (about 9% of possessions), and its candidate set was designed after #392's days 0–14 cells were seen.
  - A v3 cycle would cost more than it returns while M11 is ready to run.
- **Carried forward (Experimental, for M12 #48).** Early-season NBA scoring runs below every backward-looking league mean we tried: mean residual −0.2 to −2 per 100 in days 0–14. Excluding playoffs alone does not fix it. A season-start blend that hands over to the season's own possessions within about a week (k ≈ 10,000 possessions) does. An original model's possession level should account for this. See [lebron-v2-followups.md](research/lebron-v2-followups.md).
- **Deferred with v3, not scheduled:**
  - the explicit `lebron-box-prior-hard-v1` manifest pin in `validation.py` (v2 already enforces it through `inputs_sha256`)
  - the `followups.py` docstring and `CODE` cleanups
- **Unchanged:** ADR-0052, ADR-0053 and every frozen record.

## ADR-0060 — ARC / LOKI replication contract and zero-label policy (M11c)

- **Date:** 2026-12-08.
- **Status:** Accepted (preregistered under #362 / #363 before any ARC or LOKI implementation or 2023+ scoring).
- **Evidence class:** Original (replication protocol and zero-label governance); LUMA's high-level ARC v3 and LOKI architecture is Documented in the public one-pagers and research notes audited on 2026-12-08.
- **Context.** M11c (#362–#367) builds a faithful architectural replication of LUMA Basketball Research's **ARC v3** (Expected Box Value prior Bayesian RAPM) and **LOKI** (covariant-subskill predictive ARC) on BIL's verified 2004–26 canonical warehouse. As of 2026-12-08, LUMA's full technical papers remain unpublished (`Full paper coming soon`), while published rating outputs are released under CC BY 4.0 (*"the model and its method are not open source"*).
- **Decision.**
  - **Zero-label discipline.** Published `lumahoops.org` ARC and LOKI ratings must never be read, downloaded, or used for training, hyperparameter tuning, credit-split selection, or model selection during `#363`–`#366`.
  - **Data-period boundary.** Every fitted parameter (pricing parents for forecasting clocks, RAPM penalties, prior scales, subskill decay half-lives, aging curves, team-context weights, and Ledoit-Wolf skill covariance) uses strictly data before `2023-07-01`. Evaluation seasons (`2023–25` Gold, `2025–26` Silver) freeze all fitted parents and perform strictly causal pre-cutoff filtering.
  - **Optional post-freeze agreement diagnostic.** Only strictly *after* `#367` commits its freeze record (`docs/research/arc-loki-freeze-v1.json`) may an agent fetch LUMA's CC BY 4.0 open-data outputs (at most 1 request/second, stored privately under `data/raw/external/arc_loki/` with SHA-256 receipts, never committed) for aggregate correlation/agreement diagnostics with attribution to LUMA Basketball Research. Agreement is never treated as evidence of accuracy (Project Plan Rule 5).
  - **Frozen code is read-only.** ARC/LOKI implementation lives in `src/bil/models/arc_loki/` and must not mutate packages hashed by existing freeze records (`lebron`, `pipm`, `bpm`, `darko`, `rapm`, `xpm`, `pulse`, `bil.features.box`).
  - **Recorded deviation — U1 assist-split ablation (`#468`, 2026-12-09):** Methodology §6 U1 preregistered an assist-split sensitivity check ($\alpha_{\text{ast}} \in \{0.0, 0.40\}$ vs. default `0.25`). Running that ablation requires two full 19-season `action_ev` rebuilds plus two 5-season ARC daily replays (~40 minutes compute) and is not expected to affect the primary M11c conclusions (ARC matches `arc_box_reg` on accuracy while adding 8-leaf explainability; LOKI does not advance). The U1 sensitivity ablation is formally waived and recorded as a preregistered deviation here and in [arc-loki-validation.md](research/arc-loki-validation.md).
- **Unchanged:** ADR-0001, ADR-0051 through ADR-0059, Project Plan Rules 1–8, zero temporal leakage, and all frozen M11 baselines.
- **Links:** [#362](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/362), [#363](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/363), [#364](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/364), [#365](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/365), [#366](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/366), [#367](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/367), [specification](research/arc-loki-methodology.md)

## ADR-0061 — xPM v2 amendments after v1 scoring (#425, #426, #427)

- **Date:** 2026-12-09.
- **Status:** Accepted (lead, under the maintainer's 2026-12-09 instruction to work through #425–#428). This decision binds `xpm-freeze-v2` (#428).
- **Evidence class:** Original (governance and methodology amendments).
- **Context.** `xpm-freeze-v1` was committed and scored on 2023–26 outcomes in #355, and its results are published in [xpm-validation.md](research/xpm-validation.md). Among other things, it reports `overlap-cos` helping in Silver, the stability ridge outcome, and B2B carrying most of the native game-view gain. An independent review of the **pre-2023** code and artifacts then found defects: demographics imputation, the daily schedule end, the returning-veteran universe, the RateBook weights, the non-causal stability anchor, the inner-fold report, and double counting in the p̂ recentering. These were filed as #425, #426 and #427.
- **Decisions.**
  - **The fixes are amendments made after v1 scoring, and are disclosed as such.** Each corrects a defect found in pre-2023 code or artifacts. Each replacement rule is either a direct correction of the defect or was chosen on development seasons only, and for #427 the selection criterion was declared before either candidate was built. No 2023+ outcome was read to design, select or tune any of them. The authors had, however, seen v1's 2023+ results, so the amendments are not blind to them.
  - **Evidence labels for v2.** Gold (2023–25) is *previously inspected* and Silver (2025–26) is *development-exposed* for every v2 comparison. v2 results are diagnostics of the corrected implementation, not a fresh holdout confirmation. `xpm-freeze-v1` remains the clean preregistered record and is never overwritten.
  - **Amended rules.**
    - Spec §3.2: trailing 30-day recentering (#427).
    - Spec §3.6: the stability ridge is anchored on the parent dated *t*−1 (#426).
    - Spec §3.8: the RateBook weights follow the league reference (#426).
    - #425: imputation and universe corrections; no spec rule changed.
    - No other preregistered rule, arm, threshold or decision metric changes.
  - **Reporting.** `xpm-validation-v2` reports v2 against v1 on every decision metric, including v1 findings that v2 reverses, and every null or negative mechanism result.
- **Unchanged:** ADR-0056, project plan rules 1–8, zero temporal leakage, and `xpm-freeze-v1` and its results.
- **Links:** [#425](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/425), [#426](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/426), [#427](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/427), [#428](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/428), [#355](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/355), ADR-0056, ADR-0058

## ADR-0062 — EPM v2 frozen: raw SPM prior, W5-H365 decay, 4000/4000 penalties, #218 cold proxy

- **Date:** 2026-12-09.
- **Numbering.** The protocol reserved ADR-0060, but ADR-0060 (ARC/LOKI) and ADR-0061 (xPM v2) merged first, so this record is ADR-0062.
- **Status:** Accepted, under the preregistered [EPM v2 protocol](research/epm-v2-protocol.md) and [addendum 1](research/epm-v2-addendum-1.md) (#438). Freeze record: [epm-freeze-v2.json](research/epm-freeze-v2.json).
- **Context.** The protocol registered a staged selection for v2 of the strictly documented EPM construction, run on pre-2023 development folds only (2021–22 and 2022–23, common #161/#138 row universe):
  - stage 1: block penalty screen over 70 configurations;
  - stage 2: daily finalists against the v1 replay;
  - stage 3: the isolated #218 cold-fallback toggle.
  No EPM output was used anywhere (ADR-0001).
- **Evidence (Experimental):**
  - **Input gates passed.** Raw parity covered all 35 cells (max gap 9.5e-11 vs #215). The #215 anchors are ≤ 1.4e-14 at every R cutoff. The Skills gate gap is 0.0. Every audited date is before 2023-07-01.
  - **Stage 2.** `raw × W5-H365 × (4000,4000)` against the v1 replay:
    - regular-season possession MSE −0.870 (game CI [−1.59, −0.18], week CI [−1.68, −0.12]);
    - negative in both seasons (−1.35 and −0.40);
    - playoffs −0.87 (week lower bound −3.31);
    - centered K0 total RMSE +0.003 (player lower bound −0.021).
  - **Stage 3.** The #218 peer replacement proxy against the stage-2 candidate:
    - the negative control is exact;
    - regular season −0.122 (game CI [−0.21, −0.04], week CI [−0.25, −0.02]), negative in both seasons;
    - playoffs −0.056;
    - K0 +0.003 (player lower bound −0.027);
    - no peer-support failures.
- **Decision.** `epm_v2` = the #35 dated raw SPM prior, five-year window with a 365-day half-life, 4000/4000 penalties, W2 context held fixed, and the #218 cold replacement proxy computed within the arm's own fit support. The same proxy pair is the M11 absent-player fallback.
  - `ei-v1-daily-r1pp-frozen` and every earlier freeze stay unchanged.
  - The Skills prior was screened but not selected.
- **Caveats.**
  - The stage-2 winner is the best of 10 finalists on the same folds, so its passing gate is optimistic by construction.
  - Stage 3 dropped #218's minimum-improvement and treated-games floors, a data-informed change registered in §5.3.
  - Effects are small relative to possession noise: about 0.9 and 0.1 points² per possession, on an MSE of about 14,074.
- **Next (not yet done):**
  - outer validation on 2023–25 Gold and 2025–26 Silver via the #347/#403 M11 harness (`epm-validation-v2.md`);
  - the M11 export for #348;
  - the post-freeze #225 diagnostic.
  Outer results are reported without retuning and do not reverse this freeze.
- **Outer outcome (2026-12-09, [epm-validation-v2.md](research/epm-validation-v2.md), [addendum 2](research/epm-v2-addendum-2.md)).** Gates were exact: archive parity was 0.0 at all 419 archived origins, and the outer v1 gate was 0.0 against #129's arrays. `epm_v1_replay` matches `ei_daily` within 0.01 MSE. Against `ei_daily`, `epm_v2` gives:
  - **Regular-season team games:** better in both cohorts and all minutes views. Projected margin RMSE −0.066 on Gold and −0.091 on Silver, with every interval below 0.
  - **Possessions:** native, `context_calibrated` and `var_mse` all better.
  - **Gold `context_matched`:** −0.43, inconclusive.
  - **Gold `context_free` and Gold playoffs:** worse in the shared views, a #403 level shift. Playoff `var_mse` is +0.20.
  - **Silver:** better in every view.
  - **Opening K0:** −0.017 [−0.036, −0.0004].

  The freeze stands. The canonical `epm_v2` export for #348 is private (`epm_v2/outer-v1/combined`). The §9 Expected EPM agreement was run afterwards (descriptive only): total r 0.884 for `epm_v2` vs 0.874 for v1.

## ADR-0063 — xPM stability ridge: recursive anchor, responsiveness bound and fallback (#462)

- **Date:** 2026-12-09.
- **Status:** Accepted (lead, under the maintainer's 2026-12-09 instruction to work through #462–#465). This decision binds the next xPM freeze version. `xpm-freeze-v1` and `xpm-freeze-v2` stay as recorded.
- **Evidence class:** Original (methodology amendment). The supporting numbers are Experimental and pre-2023 only.
- **Context.**
  - #426 (ADR-0061) shrank the parent dated *t* toward the unregularized parent dated *t*−1.
  - A review of `xpm-stack-v4.json` (#462) found that at the κ the inner folds picked (10 for `xpm`, chosen on a 0.01% MSE difference), the 2022–23 parent, which drives every 2023+ rating, was a copy of the unregularized 2021–22 parent.
  - No arm passed the stability rule after the ridge, and the ridge turned the stable `w2-0` family unstable.
  - Both v1 and v2 had been scored on 2023+ outcomes before this review. No 2023+ outcome was read for this decision.
- **Decision** (spec §3.6 amended):
  - The ridge anchor is recursive: the parent dated *t* is shrunk toward the regularized parent dated *t*−1.
  - A strength is admissible only if its parents pass the stability rule and its 2022–23 parent covers at least half the distance from its anchor to the unregularized 2022–23 parent (`stack.responsiveness` ≥ 0.5).
  - The inner folds pick the admissible strength with the lowest MSE.
  - A family that is already stable is never regularized.
  - If no strength is admissible, the unregularized parents are kept and the family is reported as unstable.
  - The grid, the folds and the stability rule are unchanged.
- **Alternatives considered on pre-2023 folds** (from an exploratory script over the same pre-2023 Grams; not committed, and the numbers are not in `xpm-stack-v5.json`):
  - **Lagged anchor with the new bound.** No stable strength reaches responsiveness 0.5 on any unstable arm (best: `raw` 0.43 at κ = 0.1; none stable for `xpm`, `ctx-base` or `prior-box`).
  - **Fixed equal weights (1/4 per component and side).** This is stable at κ = 0.1 on every unstable arm, with responsiveness 0.62–0.71 measured from that anchor. It was not adopted, for two reasons:
    - It changes the remedy's estimand. The preregistered remedy shrinks toward the stack's own weights, and the recursive anchor is the causal version of that; a fixed external prior on the weights is a different estimand.
    - At κ = 0.1 it raises the inner-fold MSE for `xpm` (+0.004), `w2-0` (+0.049) and `raw` (+0.107).
  - **Open for the maintainer.** This is a judgment call between two defensible designs, and #462 listed both as acceptable.
- **Disclosure.** The 0.5 bound was set after inspecting the pre-2023 grid (responsiveness and stability by κ). The outcome is the same for any bound above 0.36, because for every unstable margin arm the stable strengths have responsiveness ≤ 0.355. A bound of 0.355 or less would admit `w2-50` at κ = 0.1, and 0.128 or less would admit `xpm` at κ = 1. After #473's fix for seasons without games, these thresholds are 0.356 (`w2-50`, κ = 0.1) and 0.122 (`xpm`, κ = 1; `ctx-base` is 0.123), and the outcome is unchanged.
- **Outcome (`xpm-stack-v5`, the same inputs as v4, pre-2023 only):**
  - For `xpm`, `w2-50`, `raw`, `ctx-base` and `prior-box`, no strength is admissible. These arms keep their unregularized parents, and the stability falsification stands unremedied.
  - `w2-0` and `stack-poss` are stable and are not regularized.
  - Every arm now uses its unregularized parents. For `xpm`, the 2022–23 in-season weights are the plain fit: `P_D` 0.155 and `B90_D` 0.098, against v4's ridge values of 0.247 and 0.021.
- **Unchanged:** ADR-0056, ADR-0061's evidence labels, project plan rules 1–8, zero temporal leakage, and both earlier freezes and their results. `xpm-freeze-v2` was already historical at HEAD. The spec amendment here and the #464 `b2b_matched` change add record differences at HEAD (disclosed in `xpm-validation-v2.md`, Provenance).
- **Links:** [#462](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/462), [#426](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/426), [#428](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/428), ADR-0061, [xpm-stack.md](research/xpm-stack.md#v5-462-recursive-ridge-and-fallback)

## ADR-0064 — PULSE amendments after the #360 gate failure: exact block-filter MLE and Season PULSE v2

- **Date:** 2026-12-09.
- **Status:** Accepted; criterion 3 replaced by the preregistered three-seed joint-LR rule of ADR-0067, after its σ_0² tolerance was amended post hoc by [ADR-0066](#adr-0066--pulse-gate-criterion-3-σ_0²-by-profile-coverage-post-hoc-mle-bounds-and-as-of-fixes-360). The lead adopted it under the maintainer's 2026-12-09 instruction to work through the amended M11b issues autonomously. It amends ADR-0057 and the [PULSE specification](research/pulse-methodology.md), §3.2–§3.7 and §7. No real-data θ fit, Season PULSE v2 build or 2023+ scoring had been run when this was recorded.
- **Evidence class:** Original (methodology amendment). The supporting evidence is synthetic, or comes from pre-2023 build diagnostics of `pulse-season-v3`.
- **Context.**
  - The #360 synthetic gate failed criterion 3 ([pulse-kalman-gate.md](research/pulse-kalman-gate.md)). The diagonal-filter MLE's profile intervals excluded the true q_O and Q_off,O.
  - On five seeds, the diagonal likelihood preferred its own θ̂ over the truth by 6.6 to 15.1 units, while the exact likelihood preferred the truth by 2.6 to 9.1.
  - The M11b adversarial review (recorded on #360 and in #475 and #476) added further findings:
    - under NBA-like starter collinearity, the diagonal MLE shrinks every drift parameter 2.5 to 4.7 times, and the block filter with that θ̂ fails criterion 5 (0.978 < 0.98);
    - a date-batched real 3-season block pass takes about 12 s, and the real maximum cohort is 696;
    - criterion 2 was vacuous, because no evicted player re-entered;
    - the σ0² cap applied only at re-entry, which gave a variance drop at the 251st day of absence;
    - §3.5 contradicted the #359 context amendment;
    - `pulse-season-v3` had defects in target decay, training weights, era drift and centering.
- **Decision (Kalman, `current_pulse`).**
  - **θ estimation.** θ is fit by exact MLE with the active-cohort block filter (Option 1). Option 2, keeping the diagonal MLE and treating its θ as pseudo-parameters, is rejected: it fails criterion 5 under collinearity, and Wilks' theorem does not hold for its misspecified likelihood.
  - **MLE window.**
    - The 2018-19 season is burn-in, with a cold start.
    - The likelihood counts regular-season stints from 2019-20 to 2022-23.
    - The window has no missing seasons and no in-sample parents, and it ends before 2023-07-01.
    - `theta_source = "block-mle-2019-2022"`.
  - **Likelihood and optimizer.**
    - σ_ε² is concentrated out, an exact reparameterization.
    - L-BFGS-B with central differences: step 1e-3, at most 100 iterations, `ftol` 1e-10 and `gtol` 1e-3.
    - Two starts, which must agree within 1.0 log-likelihood unit. Otherwise the worse start is restarted from θ̂, and #360 stops if they still disagree.
  - **Filter mechanics.**
    - Observations are absorbed in date batches. This is exact.
    - Playoff stints update the state but are excluded from the likelihood by an `include_in_loglik` mask.
    - No variance cap: drift, the offseason jump and re-entry are uncapped in every filter. v1's re-entry-only cap is removed. The review measured that a uniform σ0² cap would bind on about 90% of synthetic player-dates, which would make the exact MLE misspecified. Issue #475 suggested a uniform cap; this deviation from that suggestion is deliberate.
    - The cohort capacity is 736 slots, growing by 25% when exceeded.
  - **Synthetic gate (§3.7), all fixed before any run.**
    - The gate uses the exact-MLE versions of criteria 3 and 5.
    - A third of retirees return; half of the returners miss two seasons, so criterion 2 is non-vacuous and needs at least one re-entry.
    - A second, NBA-collinear world (starter probability 0.7, q 0.001, Q_off 0.25, σ_0² 1.5) must pass criteria 2 and 5.
    - Seeds are 2023 (main world) and 2024 (stress world), with no reruns.
  - **`drift-season`** refits by the same block MLE. **`current-ridge-lgbm`** is registered.
- **Decision (rolling prior, §3.5).**
  - Inputs are regular-season box logs only, with a 365-day half-life, as ratios of weighted cumulative sums.
  - Shot zones come from per-game shot-detail counts.
  - Context comes from box-log co-appearance, using each teammate's and opponent's rolling rate as of the game date.
  - The possessions denominator is the average team's weighted games since max(s − 2, first season), with a floor of 20.
  - Features are centered on the league as of d.
  - The prior is centered both before and after the low-exposure blend with the centered rookie mean.
- **Decision (Season PULSE v2, §3.2–§3.4; build `pulse-season-v4`, #476).**
  - **Target decay.** Decay counts canonical seasons (j_k), not calendar years.
  - **Training rows.** Rows need E_i ≥ 1,000. Each player has one weight budget, min(E_i, 10,000), split over his rows by two-season-half-life recency.
  - **Features.**
    - Rate, share and context features are centered on the season's possession-weighted league mean.
    - The ridge α grid now runs to 100,000.
  - **Centering.**
    - Stack priors and rookie means are centered before the low-exposure blend.
    - `season_ratings.parquet` reports centered priors, so that o = o_prior_centered + o_update.
  - **Diagnostics.**
    - The prior RMSE is reported against the independent one-season plain RAPM R_season(t), alongside R⁽ᵗ⁺¹⁾.
    - Pre-2023 daily diagnostics exclude dates from 2004-05 to 2010-11.
- **Guardrails.**
  - Every fitted quantity still uses only data before 2023-07-01.
  - No amendment reads 2023+ outcomes or published PULSE values (ADR-0057).
  - The v4 build is compared with v3 only on pre-2023 diagnostics, never on Gold or Silver.
- **Unchanged.**
  - ADR-0057's zero-label and post-freeze-only rules.
  - The production pass from the 2004-05 opener.
  - The runtime guard for the production pass.
  - The #361 decision rules.
- **Links:** [#475](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/475), [#476](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/476), [#360](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/360), [#361](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/361), ADR-0057

## ADR-0065 — M11 v1 benchmark bindings: one reference arm per family, frozen game replacement, wrapper over the harness (#348)

- **Date:** 2026-12-10.
- **Status:** Accepted. The maintainer asked Claude to run #348 autonomously, after the 2026-12-09 decisions on #348 (possession view: option 1; EPM: `epm_v2` plus `ei_daily`). Recorded in the freeze manifest [`m11-v1-freeze.json`](research/m11-v1-freeze.json) (commit `c4c5ec0`) before any M11 v1 scoring.
- **Evidence class:** Original (benchmark protocol bindings). The results are Experimental ([m11-v1-benchmark.md](research/m11-v1-benchmark.md)).
- **Decision.**
  - **Arms.** One documented reference arm per family, plus the EPM v1 continuity arm: `epm_v2`, `ei_daily` (EPM v1 continuity), `darko_dpm`, `lebron` (v2 `classic_A`, lag 1), `openrapm` (v3), `pipm_classic` and `bpm_bpm2`. The baselines are `team_daily` and `hca`. `pipm_refit`, `epm_v1_replay`, `lebron-2026` and the ablation arms are excluded. Their own validations publish them.
  - **Game replacement.** `pipm_classic` and `bpm_bpm2` use their frozen replacement split (−1.7, −0.3) as the cold prior. Game predictions therefore use the frozen game replacement value, −2.0, as the protocol's rating-contract section requires. The #332 and #338 shared tables used 0, a registered known deviation of those freezes. This choice was made after those tables were seen. Projected-minutes cold-minute shares are at most 3.1e-6 (Gold) and 0 (Silver), so the choice matters mainly in the actual-minutes views.
  - **No harness edits.** `bil.evaluation.m11_v1` wraps `m11_run.run`:
    - `epm_v2` gets its native head and #218 cold proxy (`v2_validate.native_heads`);
    - PIPM and BPM get the cold prior above;
    - `REFERENCES` is widened to every arm, giving head-to-head intervals.
    A supplement adds week-clustered and paired `var_mse` intervals on the same keys, and it must reproduce the run's MSE within 1e-9.
  - **PIPM freeze.** `pipm-freeze-v1` is used as historical for the harness only (ADR-0058). The runner accepts drift in exactly `m11.py`, `m11_run.py` and the protocol, and refuses any other drift.
  - **Cohorts.** Gold 2023–25 and Silver 2025–26, regular season and held-checkpoint playoffs. 2026–27 is not admitted: it has no cohort pin and no daily exports for any model.
- **Consequences.** Phase 3 models (#349) are scored on the same keys, views and references, against the frozen `m11-v1-benchmark.json`. Any change to the primary possession view stays outcome-informed, unless it is preregistered for an untouched cohort (ADR-0058).
- **Links:** [#348](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/348), [#349](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/349), ADR-0058, ADR-0062

## ADR-0066 — PULSE gate criterion 3: σ_0² by profile coverage (post hoc); MLE bounds and as-of fixes (#360)

- **Date:** 2026-12-10.
- **Status:** Accepted. The maintainer approved option 2 on #360 (review of draft PR #479, 2026-12-10). It amends ADR-0064 and the [PULSE specification](research/pulse-methodology.md) §3.6–§3.7. **This is a post hoc change.** It was made after the v2 gate failed criterion 3 on σ̂_0,O² = 6.97 (truth 4.0, |log error| 0.556 > log 1.5). No real-data θ fit or Current PULSE build had been run.
- **Evidence class:** Experimental (gate diagnostics); Original (policy).
- **Decision (gate).**
  - Criterion 3 judges σ_0,O² and σ_0,D² by 95% profile-likelihood coverage (LR ≤ 3.84, best of two warm starts), as for q and Q_off.
  - The log 1.5 point error is reported but not binding.
  - The σ_ε² tolerance, the two-start agreement and every other criterion are unchanged.
  - The rerun resumes from the v2 checkpoint, and only the four σ_0² profile fits are new.
- **Why.**
  - The log 1.5 tolerance was set when the likelihood included season 0's 300 opening players. With season 0 masked as burn-in (#475), only 57 players enter during the scored seasons.
  - **Score diagnostics** on 48 independent seeds (`pulse-kalman-gate-v2-diagnostics/`):
    - The per-seed score SD of log σ_0² at the truth is 4.24 (pooled within-batch), so I(log σ_0²) ≈ 18.
    - The one-parameter Cramér–Rao SD is therefore ≥ 0.24. It is larger along the σ_0² / Q_off ridge that the seed-2023 fit followed (Q̂_off,O → 0).
    - So ±0.405 is at best a ±1.7σ test on each of two parameters, with a material false-failure rate for a correct exact MLE.
    - The review's figure was I ≈ 13 (SD ≥ 0.28), from a score SD of about 3.6. This ADR records the value recomputed from the stored outputs. The conclusion is the same.
  - **No bug.** The same diagnostics show an exactly mirror-symmetric filter, no effect of eviction on the scores (≤ 0.04), and no shared σ_0² score bias (mean +0.18 over 96 seed-sides).
- **Disclosed up front (stress world, seed 2024).** The non-binding exact MLE gave q̂ ≈ 1e-9 against a true 0.001. Daily drift at NBA scale is not identified from this panel. The real-data `current_pulse` θ̂ may therefore also put q near its lower bound, converging close to `drift-season`. #361 must report this when it compares the two arms.
- **Decision (pre-build fixes from the PR #479 review).**
  - **MLE bounds.** Log-scale lower bounds: q ≥ 1e-7, Q_off ≥ 1e-5, σ_0² ≥ 1e-3. The v2 checkpointed fits were unbounded; their θ̂ has Q̂_off,O = 1.04e-6, below the new bound. Clamping it to 1e-5 changes the log-likelihood negligibly, and the gate report records the difference.
  - **As-of states.** Daily outputs use the filter state through the last processed date strictly before the as-of date, with drift carried forward to that date. Previously the next processed date's pre-update state was used, which leaked future drift and debuts on off-days.
  - **Off-day priors.** The rolling prior is evaluated on every calendar day, with recency decay at that day.
  - **Rating decomposition.** `current_ratings.parquet` records `o_delta_centered`, so that o = o_prior + o_delta_centered holds identically.
  - **Level carryover.** μ_d's opening-month carryover uses only the previous season's regular-season rows.
  - **Build runtime guard.** It implements the preregistered diagonal fallback instead of exiting.
  - **`uncertainty_std`.** Documented as sqrt(var_o + var_d), from the marginal variances. It omits 2 Cov(o_i, d_i).
- **Unchanged.** ADR-0057's zero-label and post-freeze-only rules, the pre-2023-07-01 MLE window, the seeds (2023, 2024; no reruns over seeds) and the #361 decision rules.
- **Outcome (2026-12-10).** The amended gate (`1fe77eb`) still fails. The σ_0,O² profile LR is 6.62 > 3.84, and both starts agree to 1e-8. σ_0,D² gives 2.69, and every other check passes. #360 stops before the real-data fit again, pending a second maintainer decision ([gate report](research/pulse-kalman-gate.md)).
- **Links:** [#360](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/360), PR #479, ADR-0064, ADR-0057

## ADR-0067 — PULSE gate criterion 3 replaced by a preregistered joint-LR three-seed check (#360)

- **Date:** 2026-12-10.
- **Status:** Accepted, and **preregistered**: recorded and committed before any of the three seeds was simulated or fitted. The maintainer adopted it on #360 (2026-12-10) after the ADR-0066 amended gate failed on seed 2023 (σ_0,O² profile LR 6.62). It replaces criterion 3 of §3.7 for the main world. It does not adopt the Bonferroni option, and seed 2023's threshold is not moved a second time.
- **Evidence class:** Original (policy).
- **Decision.**
  - Run the main-world design (TRUE_THETA, first season burn-in, `include_in_loglik`) on **fresh seeds 2025, 2026 and 2027**.
  - On each seed, fit only the two-start unrestricted exact block-filter MLE (§3.6 procedure, ADR-0066 lower bounds). There are no profile fits.
  - **Binding pass rule.**
    - On every seed: the two starts agree within 1.0 log-likelihood unit, |log σ̂_ε² − log σ_ε²| ≤ log 1.1, and criterion 5 (the block filter with θ̂ correlates with the truth at least 0.98 × the block filter with the true θ).
    - Pooled: Σ_k 2(ℓ_k(θ̂_k) − ℓ_k(θ_true)) ≤ χ²₂₁,₀.₉₅ = 32.67. Each seed contributes 7 degrees of freedom.
  - Runner: `scripts/pulse_kalman_gate_joint.py`.
  - **Kept as verified:** main-world criteria 1, 2 (6 re-entries) and 4, and stress-world criteria 2 and 5, all from the v2 run.
  - **Disclosed:** seed 2023's v2 and v2-amended results remain in the [gate report](research/pulse-kalman-gate.md).
- **Why.**
  - The joint 7-df likelihood ratio tests every parameter at once, with exact asymptotic calibration and no multiplicity problem. Six per-parameter 95% profiles had a family-wise false-failure rate of about 26%.
  - It needs only the MLE on each seed, about 15–30 minutes, instead of 12 profile fits.
  - Seed 2023's joint LR was 16.62 on 7 degrees of freedom (p = 0.020). That seed is not reused.
- **If it fails.** #360 stops before the real-data fit and reports. No further threshold change.
- **Links:** [#360](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/360), PR #479, ADR-0066, ADR-0064

## ADR-0068 — Bronze (`historical_pbp`) tier for 1996–2002 PBP seasons (#491)

- **Date:** 2026-12-10.
- **Status:** Accepted. The maintainer directed agents to tackle #491 autonomously on 2026-12-10. This ADR amends the tier list in ADR-0051; it does not relax any gold or silver gate.
- **Evidence class:** Original (governance). Per-season outcomes are Experimental and live in [historical-backfill-1996-2002.md](research/historical-backfill-1996-2002.md).
- **Decision.**
  - **Tier.** `bronze_historical_pbp` admits pilot seasons with start years 1996–2002 (1996–97 through 2002–03), the digitized-PBP era before the gold warehouse begins. Bronze is a historical-research tier: it is never added to gold `SEASON_PINS`/cohort lists and never mixes into modern (`gold`/`silver`) training by default.
  - **Hard checks unchanged.** Every admitted game still passes all 26 per-game accounting checks (ADR-0022, ADR-0051). Bronze eligibility requires a season-quality pass with `--run-checks` reporting `invariants_failed == 0`; a season without that pass is `bronze_unverified`, never eligible. No check is waived at any tier.
  - **Season floors (per season type, not pooled).** At least 85% of expected games accepted separately in the regular season and the playoffs, and at most 0.5% unresolved possessions over the whole season (denominator includes parser-excluded possessions, as in gold). These floors are deliberately below gold (97% / 0.1%) and are disclosed per season alongside the unchanged gold verdict (`fails_hard_limit` where applicable).
  - **Implementation.** `bil.data.historical_tier.classify_bronze` is an additive layer over ADR-0022 M1 rows; `season_quality.run(..., bronze=True)` (CLI `--bronze`, requires `--run-checks`) writes `bronze_classification.csv` and a `bronze` summary block bound to the pilot manifest SHA-256. With the flag off, gold outputs are byte-identical. `require_bronze` gates any future bronze-only loader.
  - **Falsification (per season).** A bronze-range season whose reconciled PBP coverage falls below 75% in either season type, or whose unresolved share exceeds the bronze limit, is reported box-only for that season (box-score and shotdetail tables retained under the Era-1 rules of ADR-0069) with its failure modes documented, rather than forced into RAPM. Coverage in the 75–85% band is sensitivity-only: not bronze-eligible and not used as primary PBP input.
  - **Parser recovery.** The 1996–97 V2 files often omit the period-start marker; the pilot parser (v9) borrows the period-start starter machinery for jump-ball-first periods, normalize accepts a jump ball at the full period clock as establishing the period (labeled `jumpball_period_start`), duplicate period-start rows at the same full clock are inert (labeled `duplicate_period_start`), and the V3 archived order is intersected with V2 keys. Recovered games pass the same hard checks as every other game; every new branch was previously an exception, so no previously accepted game's rows change (verified by rebuild comparison).
- **Unchanged:** ADR-0022 hard limits and gold eligibility, ADR-0051 `gold`/`silver` tiers and the 26 invariants, ADR-0058 centering rules, all frozen baselines.
- **Links:** [#491](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/491), ADR-0022, ADR-0051, ADR-0069
- **Addendum (2026-12-10, #508) — the 2002–03 boundary.** The 1996–2002 range is a scope boundary, not a quality boundary: 2003–04 has the identical measured profile (1,170/1,189 regular, 79/82 playoffs, one playoff game short of gold, 26/26 hard checks) and would pass these floors, but #491's objective built new seasons 1996–97 through 2001–02 and swept in only the pre-existing 2001–02/2002–03 builds (the 7/7 bronze-eligible receipt). 2002–03 is dual-regime by design: bronze-eligible here in both season types, while ADR-0045 enrols it regular-season-only as history-only (never an SPM target season or origin, unlike 2003–04). No `2002-03/issue-491-rows-v1` row set was built because its canonical rows already exist under the ADR-0045 pins (`issue-162-rows-v1`, `issue-490-rows-v1`). Bronze eligibility does not override ADR-0045: any future bronze loader must carry the history-only restriction for 2002–03 unless a later ADR supersedes it. The mirrored rationale lives in `bil.data.historical_tier`'s module docstring.

## ADR-0069 — Three-era tiered impact and uncertainty contract (#492)

- **Date:** 2026-12-10.
- **Status:** Accepted as the governing contract for all-era historical ratings work identified by #492. The contract in [tiered-historical-impact-contract.md](research/tiered-historical-impact-contract.md) is normative; bridge validation results are Experimental and versioned separately.
- **Evidence class:** Original (contract); bridge-validation numbers are Experimental.
- **Decision.**
  - **Eras.** Era 1 (1946–47–1995–96): box-only head. Era 2 (1996–97–2012–13): PBP/stint RAPM + shotdetail + box prior, with 1996–2002 labeled `bronze_historical_pbp` under ADR-0068. Era 3 (2013–14–present): Era 2 plus tracking and modern feeds. Era labels are properties of a rating's inputs, disclosed wherever a rating is shown; no rating may silently borrow inputs from a later era.
  - **Heads.** Era 1 reuses the box-SPM ridge structure with an availability-mask router selecting fallback heads for structurally absent stats; Era 2/3 use prior-centered RAPM (ADR-0014) with the box prior. The BPM SQL pattern of coalescing missing rates to zero is explicitly banned for Era 1: structurally absent columns are NULL (the `bil.features.box` null-propagation semantics), never observed zeros.
  - **Centering.** Cross-era level continuity uses possession-weighted per-season centering over the contract's own strictly-prior exposure (box minutes in Era 1, canonical-row exposure in Era 2/3), following the RAPM-targets precedent. ADR-0058's objection to minutes-weighting concerned competing adapters sharing one snapshot; a single-owner all-era model defines its own leakage-free weight, and must say so wherever the convention is used. Unweighted snapshot-mean centering (M11 matched views) must not be reused for cross-era level claims.
  - **Uncertainty.** Posterior width follows the DARKO diagonal form (box-only variance at zero on-court exposure, monotone in exposure) with per-era calibration re-proven before magnitudes are trusted; empirical error bands by exposure are the reporting vehicle where no posterior exists. Withholding PBP or box inputs must widen bands; withholding tracking widens only where measured error grows (see bridge protocol).
  - **Identity.** Ratings join across eras only through pinned crosswalk artifacts (player, team-season, game) with global 1-to-1 enforcement and quarantine of conflicts; unresolved players keep NULL canonical ids and are excluded from cross-era joins. Source keys are preserved on every canonical row.
  - **Data routes.** No Basketball-Reference/Sports Reference scraping or BRef-derived datasets at any era (ADR-0051). The pinned Era-1 segment today is the SportsDataverse 1993–94–1995–96 boxes in both mirrors (NBA-native `player_boxscores` and ESPN `player_box`/`team_box`); 1946–47–1992–93 requires the maintainer-run official NBA Stats capture (`scripts/capture_era1_nba_stats.py`, ADR-0051 route) or an explicitly licensed dataset. The ABA (1967–68–1975–76) is a separate league for identity and recording purposes and is out of the NBA-route scope until a permitted ABA source is separately approved.
- **Unchanged:** ADR-0001 (zero published-label training), ADR-0014 prior-centering mechanics within an era, ADR-0051 rights posture (private storage, zero redistribution), ADR-0058, ADR-0068, all frozen baselines.
- **Links:** [#492](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/492), [#491](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/491), ADR-0014, ADR-0051, ADR-0058, ADR-0068

## ADR-0070 — EPM v2 freeze v3: rebind after pilot_sources pin additions (#491)

- **Date:** 2026-12-10.
- **Status:** Accepted (mechanical rebind under the #491 autonomous instruction; no model change).
- **Evidence class:** Original (governance).
- **Decision.** `epm-freeze-v3.json` supersedes `epm-freeze-v2.json` as the binding freeze record for `bil.models.epm.v2_outer`. The only hashed module that changed is `bil/data/pilot_sources.py` (1996–2000 pinned sources and the `has_pbpstats` evidence gate added for #491); all other 24 hashed modules, the configuration, inputs, and every EPM v2 result are unchanged, so no rescoring is required. `epm-freeze-v2` remains the historical record, verifiable at its commit `5cf5e50`. The M11 v1 freeze's historical reference to the v2 file is left as recorded.
- **Unchanged:** ADR-0062's EPM v2 decision and configuration; ADR-0058; all frozen results.
- **Links:** [#491](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/491), ADR-0062, ADR-0068

## ADR-0071 — BPM freeze v3: mechanical rebind after pilot_sources pin additions (#505)

- **Date:** 2026-12-10.
- **Status:** Accepted (mechanical rebind under the #505 autonomous instruction; no model change).
- **Evidence class:** Original (governance).
- **Decision.** `bpm-freeze-v3.json` supersedes `bpm-freeze-v2.json` as the binding freeze record for `bil.models.bpm.validation`, following the ADR-0070 pattern for the identical root cause: PR #503 (#491) changed only `src/bil/data/pilot_sources.py` (1996–2000 pinned sources and the `has_pbpstats` evidence gate) among BPM's 53-module hashed closure, so `bpm-freeze-v2` had exactly one code-hash mismatch at HEAD and BPM `check_freeze()` refused to score. In v3 that entry (and `validation.py`'s own hash, unavoidable because the validator is in its own closure) are the only `code_sha256` changes; the rating contract, build manifest digest, arms, predictor (cold prior `[-1.7, -0.3]`), cohorts, inputs and every BPM result field are identical to v2, which a live-HEAD regression test now asserts mechanically. No BPM rating code, configuration or result changed, so no rescore is required and every v2 result stands; `bpm-freeze-v2` remains the historical record, verifiable at its commit `eef948c`. Two provenance fixes ride along, as the binding record must be emitted by `record()`: the new `mechanical_rebind` disclosure, and the `spec_amendment` erratum flagged in `bpm-validation.md` (the v1-era "no outcome scored" wording, reworded at this freeze as that note promised). BPM's freeze digest is the freeze file's SHA-256, so a future score/export run binds the v3 digest and must re-export under v3 (the exported ratings are unchanged); EPM did not have this consequence because its exports key on the unchanged internal `configuration_sha256`.
- **M11 v1 pointers.** `bil.evaluation.m11_v1.FREEZES` now names `epm-freeze-v3.json` for `epm_v2` and `bpm-freeze-v3.json` for `bpm_bpm2`, matching `v2_outer.FREEZE` and `bpm_validation.FREEZE`, and the BPM cold prior is read from the bound freeze. The committed `m11-v1-freeze.json` manifest is left as the historical record of the run it binds (its recorded freeze-file hashes still match the v2 files on disk); regenerating that manifest and rerunning the M11 benchmark remain separate scoring work on private data.
- **Active-freeze audit at HEAD (2026-12-10).** Binding freezes with zero code-hash mismatches: `bpm-freeze-v3` (new), `epm-freeze-v3`, `lebron-freeze-v2`, `openrapm-freeze-v3`, `pulse-freeze-v1` (merged in PR #504; its historical comparator record references `bpm-freeze-v2.json`). Documented allowed/historical drift, unchanged by this rebind: `pipm-freeze-v1` (ADR-0058 harness drift only, allow-listed in `m11_v1.PIPM_HARNESS_DRIFT`), `xpm-freeze-v2` (already historical at HEAD per ADR-0063/#465; drift on `pilot_sources.py`, `pilot_v3_events.py` and XPM's own modules — documented here rather than rescored), `arc-loki-freeze-v2` (replay-only at its commit), and the superseded v1/v2 records (`bpm-freeze-v1/v2`, `epm-freeze-v2`, `lebron-freeze`, `openrapm-freeze{,-v2}`, `xpm-freeze-v1`, `arc-loki-freeze-v1{,-rescore}`), each verifiable at its freeze commit.
- **Unchanged:** ADR-0055's BPM v2 decision and configuration; ADR-0062; ADR-0070; all frozen results, configs and evaluation artifacts.
- **Links:** [#505](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/505), [#491](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/491), ADR-0055, ADR-0070

## ADR-0072 — M11 final study: ten reference arms, a pre-2023 meta-ensemble and mechanism promotion rules (#349)

- **Date:** 2026-12-11.
- **Status:** Accepted (autonomous run of #349).
  - The plan ([m11-final-plan.md](research/m11-final-plan.md), `6eb2781`) and the freeze ([m11-final-freeze.json](research/m11-final-freeze.json), r1 `d11d4f2`, r2 `132aed6`) were committed and pushed before any new statistic was computed.
  - The r2 re-freeze fixed a crash in the analysis's first step. No r1 analysis output existed. A Silver-only completion smoke run of the fixed code ran before r2, and its output was deleted unread (study Errata 10). The shared outputs were byte-identical across r1 and r2.
- **Evidence class:** Original (benchmark design and promotion rules). The results are Experimental ([m11-final-comparative-study.md](research/m11-final-comparative-study.md)).
- **Decision.**
  - **Arms.** M11 v1's seven arms (ADR-0065) plus one reference arm per R2 frontier family: `xpm` (v2), `current_pulse` and `arc` (v2). `loki`, `season_pulse_ahead` and every ablation arm are excluded.
  - **Game replacement.** Each arm keeps the replacement value from its own frozen shared run. Every arm reproduces its own record exactly (360 checks, gap 0.0).
  - **Historical freezes.** `xpm-freeze-v2` and `arc-loki-freeze-v2` are historical at HEAD. They are bound by export hash, with their documented drift sets enforced. BPM binds the v2 exports under its mechanical rebind `bpm-freeze-v3` (ADR-0071).
  - **Orthogonality test.** A leak-free OLS meta-ensemble is fit only on the 2021–23 shared-head fit set and the development games. It tests each arm's increment over DARKO+EPM v2 and its unique contribution within the full ten-arm ensemble.
  - **Promotion rule.** A mechanism is promoted to M12 only if both conditions hold:
    - (a) its carrying arm adds orthogonal signal. On possessions, that means both the MSE and `var_mse` Gold intervals lie below 0 and both Silver point estimates are below 0. On projected games, the Gold margin-MSE interval lies below 0 and the Silver point estimate is below 0.
    - (b) its own frozen Gold ablation was a gain.

    If exactly one holds, the mechanism must be tested in M12. Otherwise it is not promoted.
- **Result** (Experimental, inspected cohorts).
  - **Promote:** xPM luck-adjusted targets and future-margin stack tuning.
  - **Test in M12:** stint-level Kalman filtering (`current_pulse` adds nothing beyond DARKO+EPM v2), the 2PA luck weight, Box Adj, and possession-scarcity action EV.
  - **Do not promote:** filter-time full block covariance and the four-model GBDT prior stack.
  - **Errata.** The plan's ARC ablation input was the v1 number (v2: −0.95 [−2.44, +0.58]). The verdict is unchanged. Other post-scoring errata are listed in the study.
- **Consequences for M12 (#48).**
  - M12 candidates must be tested on a fresh, preregistered cohort.
  - M12's baseline to beat is the leak-free multi-paradigm ensemble, not a single model.
  - Defense is the component where the models disagree most.
- **Links:** [#349](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/349), [#48](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/48), ADR-0058, ADR-0063, ADR-0065, ADR-0071

## ADR-0073 — M11 final supplement v1: post hoc corrections without rescoring (#520)

- **Date:** 2026-12-11.
- **Status:** Accepted (autonomous run of #520).
- **Evidence class:** Original (correction policy). The results are Experimental and post hoc ([m11-final-supplement-v1.md](research/m11-final-supplement-v1.md)).
- **Decision.**
  - **Historical record unchanged.** The frozen M11 final study (ADR-0072; freeze `132aed6`) stays the historical record, including its `signal_correlation` field and the superseded ARC v1 number in its freeze.
  - **Versioned supplement.** Corrections ship as a versioned supplement from a new runner, `bil.evaluation.m11_final_supplement`. The runner binds the frozen outputs by hash and reproduces their scores (100 checks, max gap 3.6e-12). It refits nothing.
  - **Possession diversity.** It is reported as rating-signal correlation and disagreement. Residual correlation (actual minus predicted) is published but cannot measure diversity at possession level (≥ 0.998).
  - **Stability.** Stability comparisons use a common player panel. Per-arm pools are kept as a coverage diagnostic.
  - **Defense.** Defensive claims for M12 rest on component swaps into more than one reference, not on role-only views.
- **Result.** No registered verdict changes. ARC's v2 ablation, −0.95 [−2.44, +0.58], keeps *test in M12*.
  - **Common-panel stability.** `current_pulse`, `arc` and `darko_dpm` are the most stable. LEBRON drops to second-last, and EPM v2 overtakes it.
  - **Playoff game ensemble gain.** Inconclusive in both cohorts.
  - **Defensive component swaps into DARKO.** `xpm` and `arc` defense improve DARKO's in both cohorts on `var_mse`, and `epm_v2`, `current_pulse` and `openrapm` do so in one cohort each.
  - **Into EPM v2.** Only `xpm` in Gold is significantly better, and DARKO's defense is significantly worse.
  - **Playoffs.** No `xpm` or `arc` defense swap is significant.
  - **Robust reading.** DARKO's defensive component is the weak one; no single alternative wins against both references.
- **Links:** [#520](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/520), [#349](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/349), [#48](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/48), ADR-0072

## ADR-0074 — pulse-freeze-v2: mechanical rebind after #508 pilot_v3_events season gating

- **Date:** 2026-12-11.
- **Status:** Accepted (mechanical amendment under the #508 autonomous instruction; no model change).
- **Evidence class:** Original (governance).
- **Decision.** `pulse-freeze-v2.json` is emitted as the mechanical rebind of `pulse-freeze-v1` (following ADR-0070/0071), covering the #508 `src/bil/data/pilot_v3_events.py` season gating (pre-2020 rule pairs in `PRE2020_RULE_TYPES` for `season_start < 2018`; `EVENT_SOURCE_VERSION` `v3-live-events-3`) and the validator pointer change. `pulse-freeze-v1.json` is left byte-identical on disk as the historical record pinned by `m11-final-freeze.json` (ADR-0072); `bil.models.pulse.validation` now binds v2 and `bil.evaluation.m11_final`'s live pointer follows (the committed `m11-final-freeze.json` is untouched). The gated pairs occur zero times in the pinned >=2018-19 archives, so no PULSE input, build, rule or result changed. Coordination: PR #518 (#498) also edits `pilot_v3_events.py`; this single v2 (ADR-0074) is the rebind both land on — #498 appends its amendment to v2 (updating the `pilot_v3_events.py` hash) instead of cutting a v3. The companion #508 `pilot.py` change (retaining non-zero V3-only events in the archived order, preserving Gold V2 reproducibility) is not in the pulse closure and does not affect this freeze. Consequence (as ADR-0071 for BPM): PULSE exports made under v1 carry the v1 freeze digest and must be re-scored/re-exported under v2 before the next `m11_final` record regeneration; the exported ratings are unchanged and the committed `m11-final-freeze.json` remains the historical record.
- **Unchanged:** ADR-0057, ADR-0064, ADR-0066, ADR-0067 (their hashed excerpts are untouched); all frozen PULSE results, arms, cohorts and inputs.
- **Links:** [#508](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/508), [#361](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/361), ADR-0070, ADR-0071

## ADR-0075 — Pregame and game-night coach columns (#524)

- **Date:** 2026-12-11.
- **Status:** Accepted (autonomous run of #524, approved by the maintainer in conversation).
- **Evidence class:** Original (feature contract). Ledger facts are Documented from cited reports.
- **Problem.** The v3 coach join nulled `head_coach_id` on a documented absence. An absence first reported on the game date therefore changed a pregame column, which leaks game-day information. The null also hid who actually coached.
- **Decision.**
  - **Pregame columns** (`head_coach_id`, `coach_source`, `coach_tenure_days`, `midseason_coaching_change`, `interim_coach`, `offseason_coach_change`, new `coach_role`) use only information public before the game date. An appointment counts once known before the game date. On an appointment's last date it still counts, so a change announced on the game date leaves the outgoing coach. An absence switches to the acting coach (`coach_role = 'acting'`, `interim_coach = true`, tenure and change flags null) only when the stand-in was public before the game date.
  - **Game-night columns** (`game_night_coach_id`, `game_night_coach_name`, `game_night_coach_source`, `game_night_coach_role`) record who coached, from postgame evidence. They ignore `known_on` and must never be used as pregame features.
  - **Ledger schema.** An appointment may carry `acting_coaches`, keyed by its `excluded_dates`, each with a name, a numeric ID or null, a source and a `known_on` not after the game. An appointment may have a null `head_coach_id` only with a stated `identity_gap` and a name.
- **Consequence.** Pregame coach values change on absence dates and same-day changes. Earlier v3 coach builds are superseded, and their replay numbers are not comparable.
- **Links:** [#524](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/524)

## ADR-0076 — Substitution-split ledgers adopted; split-segment RAPM advancement gate not met (#484)

- **Date:** 2026-12-13.
- **Status:** Accepted (closure decision for #484 under the 2026-12-13 M12 data audit; docs-only, no data rebuild, no model refit).
- **Evidence class:** Original (governance decision on Experimental replay evidence). Accounting facts are Documented from the pinned v1-reviewed build and re-verified read-only at closure; RAPM/luck numbers are Experimental and retrospective (2021–23 cohorts already inspected).
- **Decision.**
  - **Data adopted, build pinned.** The `stint-split-v1-reviewed` four-ledger build (5,705,050 segments over 4,648,737 accepted possessions; 100% reconciliation per the pilot checks) remains the canonical substitution-split source for features, denominators and accounting. It is not rebuilt in place. Frozen `model_row.parquet` builds and all R1/R2/M11 freeze hashes are untouched.
  - **Stored-weight limitation recorded.** Stored v1 `possession_weight` is clock-proportional with zero weight on stopped-clock segments (776,193 segments holding 241,548 segment FTA, reproduced read-only). The corrected replay's FT-aware shares (`exposure_ms + 1s + 4s/FTA`, normalised within possession) are a fit-time assumption only. Downstream #547/#548 inherit the stored-weight limitation knowingly, as their docs state. A persisted FT-aware v1.1 exposure output is future optional work in a new directory only.
  - **AC4 gate negative/inconclusive.** In the disposition-controlled corrected replay against a refit-on-frozen-keys baseline (not frozen R-model predictions), segment-arm ΔMSE is −0.605 [−1.145, −0.069] overall but −0.297 [−0.906, +0.287] on stable and −0.407 [−2.518, +1.796] on playoffs: the registered gate (upper bound ≤ 0 on each slice) fails on stable/playoff slices. Segment-vs-pooled is −0.073 [−0.258, +0.103]. The falsification clause is not triggered (every segment-vs-baseline point estimate is negative; nothing shown worse), and noninferiority is not established. No retrospective "no worse" margin rerun on the inspected 2021–23 cohorts is pursued.
  - **AC3 closed on denominator grounds (retrospective tolerance).** Pooled causal luck estimate +0.096 [−0.145, +0.333] pts/100 is sufficient for denominator purposes under a retrospectively defined tolerance (pooled CI contains 0 and swing < 0.35 pts/100) — explicitly not a preregistered pass. Heterogeneity (stable-minus-full −0.781; season/playoff swings) is carried as a stated limitation; #547's `raw` choice already embodies it.
  - **Default unchanged.** The frozen single-lineup RAPM remains the default RAPM design. The split ledger is used for accounting, denominators and features, not as a replacement RAPM training table.
- **Unchanged:** ADR-0014, ADR-0015, ADR-0051, ADR-0058 and all frozen baselines, freezes and model-row artifacts; the v1 registered spec text (amended only by the v1.1 sections in [stint-split-possession-spec.md](research/stint-split-possession-spec.md)).
- **Links:** [#484](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/484), [#495](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/495), [#547](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/547), [#548](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/548), [spec v1.1](research/stint-split-possession-spec.md), [results](research/stint-split-possession-results.md), [audit/corrected replays](research/m12-data-remediation.md)

## ADR-0077 — Era-1 pre-minutes/total-REB heads and the no-mean-imputation router (amendment to ADR-0069) (#492)

- **Date:** 2026-12-13.
- **Status:** Accepted (amendment to ADR-0069; specification plus the pinned 1993–96 hardening artifacts; the router/head implementation itself is recorded follow-up work, not wired here).
- **Evidence class:** Original (contract amendment) with Documented audit measurements. Contract text: [tiered-historical-impact-contract.md](research/tiered-historical-impact-contract.md) §§2, 4–7 as amended; measurements: [pre-1996-box-source-audit.md](research/pre-1996-box-source-audit.md) §2.3 and [issue-492-tractable-scope.md](research/issue-492-tractable-scope.md).
- **Decision.**
  - **Pre-minutes head (1946–47..1950–51).** With no recorded minutes, Era-1 features are per-game counts and recorded-denominator percentages only; every per-minute/per-36 rate is NULL with an explicit missing-rate state. Exposure for centering/uncertainty is appearances, switching disclosedly to minutes/possessions at 1951–52.
  - **Total-REB path (1950–51..1972–73).** Total rebounds enter the head (`reb_per_game`, then `reb_per_minute`); `oreb`/`dreb` stay missing-NULL until 1973–74 and the split is never imputed from the total.
  - **Router, not mean-imputation.** `bil.models.spm.LinearPrior.predict` mean-imputes non-finite features; that behavior is **banned on the Era-1 path**. Era-1 routing is by player-season availability mask to pre-trained masked heads (most-specific subset head by fixed precedence, intercept-only flagged when nothing for a side is recorded), with mask class + head id carried on every prediction and bands taken per mask class (§5). Specification only in this step; no Era-1 row may be scored through `LinearPrior` meanwhile.
  - **1993–96 identity resolution.** `team_season_dim` (era1-hardening-v1) maps Charlotte source …2766 → franchise …2766 for the pinned tail, with pre-1993 …2740 rows mapping to the same franchise (one franchise, two historical source ids); the native↔ESPN `game_crosswalk` backfills native `game_date`/opponent only on exact-stat-line matches and flags all else.
  - **Explicit non-claims.** ABA/NBA `person_id` continuity (Erving/Barry canaries) is out of scope and unmeasured; `LeagueDash*` pre-1996 reach and team TOV recording from 1973–74 remain maintainer-pilot-unverified gates; 1946–93 game-level data remains blocked-external on the #502 maintainer capture.
- **Consequence.** Era-1 ratings before 1951 carry per-game semantics and the widest bands by construction; any future Era-1 implementation must implement the §2 router as specified rather than reusing the modern SPM prior path.
- **Links:** [#492](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/492), ADR-0069, ADR-0051

## ADR-0078 — Static birthdates admissible at historical origins under a ≥20-prior-appearance gate (#666/#682)

- **Date:** 2026-12-15.
- **Status:** Accepted (lead-frozen specification for #666; implemented by `bil.models.m12_v2_features` in #682).
- **Evidence class:** Original (feature-admissibility contract) with Experimental audit measurements (scout S04, independently re-verified in #682; see `docs/research/m12-v2-features-issue-682.md`).
- **Decision.**
  - **Static fact, retrospective capture.** A verified birthdate is a time-invariant fact admitted at any historical origin as a `retrospective_capture_bound` proxy (pinned ledger `player-age-v2-2026-11-29`; every `known_at` is a Nov 2026 capture, so strict pregame knowledge is never claimed). The capture time never gates use; the value is what is admitted.
  - **Plain admission fails the maintainer's condition.** Ledger presence is outcome-dependent at player grain: in the m12 regular-season universe, season starts 2004–2025 (2,328 players, 553,716 appearances), coverage is 296/468 = 63.25% for players with <20 career games in window vs 937/937 = 100% for ≥200 games (Fisher two-sided p ≈ 8.2e-94; re-verified in #682). Presence requires an end-of-season roster listing, i.e. a future event relative to early-career origins, so conditioning on presence selects on realised career length.
  - **Gated rule (the only admissible use in #666).** Age features (`age_years − 27`, `(age_years − 27)²`, with indicator `age_gate`) are used ONLY for players with ≥20 prior regular-season appearances at the origin AND a pinned verified birthdate; never for anyone below the gate regardless of presence. Inside the gate presence is near-uninformative at the origin-relevant grain: birthdate coverage by prior in-window appearances at the appearance is 99.89% at 20–199 prior appearances (228,388 appearances) and 100% at 200+ (284,258 appearances), 99.95% combined at ≥20 (re-verified in #682).
  - **Missing stays missing.** Below the gate, or without a birthdate, age values are 0 with `age_gate = 0` — no imputation; presence never defines a universe or cohort (all players remain in the forecast universe; the 18 players with ≥20 in-window games but no birthdate simply carry `age_gate = 0` forever).
  - **Ablation reporting.** The #666 ablation ladder reports a no-age variant of the priors so the gated age contribution is measured, not assumed.
- **Consequence.** #547-style strict-age unavailability at historical origins is replaced, for #666 v2 features only, by this gated retrospective rule; v1 modules and their strict semantics are unchanged. Any future use of birthdates below the gate, or of presence as a selection/cohort criterion, requires a new ADR.
- **Links:** [#666](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/666), [#682](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/682), ADR-0040

## ADR-0079 — Lean-set ei_daily identity: refresh digest d68bcb1c… (#668/#675)

- **Date:** 2026-12-15.
- **Status:** Accepted (autonomous run of #675 under the #668 lean-live-set decision; governance registration only, no model or code-constant change).
- **Evidence class:** Original (identity registration). Digest facts are Documented from the pinned #541 constant and the #304 refresh manifests, and re-verified on the #675 live output ([m12-v2-live-ei-issue-675.md](research/m12-v2-live-ei-issue-675.md)).
- **Decision.**
  - **Identity registered.** For the lean live control set (#668), the `ei_daily` control is identified by the refresh config digest `d68bcb1c345d43439be9b717af0ff9cdb88b08a6cc5fe2bc285bd2d63aa1b655` — `EI_REFRESH_CONFIG_ID_PIN` in `bil.evaluation.m12_qualify`, introduced and pinned by #541 and computed by `ei_refresh_config_id` as the SHA-256 over a refresh manifest's `{config, parents, version}` (config: window `W2`, ridges 8000/8000; parents: SPM fit `b7618cf5…`, SPM manifest `376d89ce…`, addendum `1076ab0b…`; version: `origin-refresh-issue-145-v4`).
  - **New identity domain, explicitly not the frozen pin.** This digest is **not** equivalent or aliased to the ten-arm frozen pin `b3cf2c9c3ff540d9ba0dbe3ea831dbeaf65aaed37132fdc13d856fa0c0829d65`. That pin is the SHA-256 of the M9.6 archive *file* `darko/m9_dpm_validation_v2.json`, shared verbatim with `darko_dpm` — a different hash domain, not a digest of the EI payload (#638 verdict `method_fields_match_identity_not_equivalent`). No mapping from `d68bcb1c…` to the frozen `ei_daily` arm exists or is created here; inventing one would alias EI to DARKO's archive hash. This ADR registers `d68bcb1c…` in its own domain for the lean set only; it does not upgrade the ten-arm readiness verdict, whose constants are unchanged.
  - **Permitted daily updates.** Daily strict-rolling snapshot refits under the frozen config above are permitted (each origin refits on games dated strictly before its cutoff; new row/box input digests and artifact IDs per origin are expected and do not change the identity digest, which covers config+parents+version only). Any other change — config, parent fits, or the refresh `version` — is a new identity, not a daily update.
  - **Re-registration procedure.** If any manifest `config`/`parents`/`version` field changes (e.g. an SPM parent bump or a refresh-engine version bump), the derived digest changes and the producer fails closed before fitting (`bil.models.ei_2027_live` precheck; the #541 adapter also raises on drift). The new digest must be registered by a new ADR *before* any use, with the pin updated only under that ADR. No mid-trial swaps: a trial that has enrolled under `d68bcb1c…` keeps that identity until its registered close, whatever later digests are registered for later trials.
- **Unchanged:** ADR-0072 and every frozen ten-arm pin (including `b3cf2c9c…`), ADR-0051, ADR-0058, all frozen results and the `m12_qualify` readiness constants; #44/#55 untouched.
- **Links:** [#675](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/675), [#668](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/668), [#541](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/541), [#638](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/638), ADR-0072

## ADR-0080 — Amended 2026-27 prospective preregistration for the remaining-window lean trial (#680)

- **Date:** 2026-12-15.
- **Status:** Accepted pre-enrollment (autonomous implementation of the #680 lead decisions; amends the #572 preregistration for the remaining 2026-27 window only).
- **Evidence class:** Original (protocol registration). Identity and denominator facts are Documented from the pinned files cited; power figures are recomputed in code from the #572/#649 paired anchors and the on-disk #170 benchmark (see the research record).
- **Decision.** The amended protocol is registered in `bil.evaluation.m12_preregistration_v2` (additive; #572 imported, never modified):
  1. **Window.** Regular-season (`002`) ET game dates 2027-01-01 (Fri) to 2027-04-11 (Sun) — 15 Monday-Sunday weeks (1 partial opening week Jan 1-3 + 14 full weeks Jan 4-Apr 11), 725 games in the 2026-12-14 pin. Fixed stopping at window end; no early stop, extension, or interim outcome looks. An enrollment-eve re-pin on 2026-12-31 (`REPIN_EARLIEST` 2026-12-29 ET; copy + hash + RFC3161, same procedure as the 2026-12-14 pin) is required before any enrollable freeze, with a denominator diff against the baseline pin. Correction rules: postponed games leave the denominator unless played in-window; rescheduled-in games enter; NBA Cup knockouts count only as `002`. This amends #572 correction 3 (which kept such games in the denominator) explicitly; the #572 text is imported verbatim alongside.
  2. **Gates.** >=13 nonempty weeks, >=500 paired verifiably scored games, and >=95% of the re-pinned denominator paired+scored across retained primary arms. The >=20-week #572 gate is amended because 15 weeks remain.
  3. **Primary claim (unchanged).** Final margin RMSE; estimate >= max(0.05 pt, 1% relative) vs each retained primary control; Monday-week cluster 95% interval wholly below zero (10,000 draws, seed 535); safeguards log-loss degradation <=0.001, |mean margin error| <=1, |home-win bias| <=0.02; calibration/coverage reporting. Constants imported from #572.
  4. **Controls.** Primary: lean arms `ei_daily` (ADR-0079 digest), `darko_dpm` (#676 digest), `epm_v2` (digest NOT FINAL — required freeze parameter, no default; #696 candidate recorded pending review), each through the same frozen game layer; matched-minutes variants (#678) secondary. A control below 95% on-time sealed coverage is demoted to diagnostic mechanically; zero retained primaries means readiness no-claim. Passage vs every retained primary is an intersection-union test, so no multiplicity correction applies.
  5. **Power (derived, registered honestly).** Binding anchor adopted #572 pooled-Gold sd(d)=55.896 (darko empirical 54.704 sensitivity): MDE80 at the pinned n=725 is 0.209 pt joint-gate (darko 0.204 pt); power at the 1% effect (0.139 pt) is 0.464 per control; required games at 1% (CI-only) is 1,627 > 725. A non-significant result is registered as inconclusive, never "no improvement". Win log loss is safeguard-only (no durable per-game paired artifact under ROOT/data/processed). Minutes MAE is a derived secondary claim (game-cluster planning SE from the #170 benchmark: MDE80 0.086 min at n=725, optimistic lower bound vs week clustering).
  6. **Market diagnostic.** Closing spread / de-vigged moneyline from the #489 eval-only store, scored after window close with zero decision weight; market fields are structurally barred from forecast features (store module not imported by the preregistration).
  7. **Challenger gate.** The freeze takes a validated `--challenger-verdict` JSON (#666/#667): passed pins core/game/ratings hashes under scope `challenger_vs_lean_controls`; absent/failed is `controls_only_diagnostic`. Malformed verdicts refuse the freeze.
  8. **Freeze.** Canonical-JSON manifest, exclusive-create outside the repo, RFC3161-timestamped (vendored profiles), refusing at/after the first enrolled tip (2027-01-01 17:00 ET) or without the enrollment-eve re-pin (`--allow-missing-repin` yields only `dry_run_not_enrollable`). `verify` re-derives seal, constants, power, pins, and receipt offline. `last_inspected_game_date` is 2026-12-14; the #44 overlap (Jan 1-15, 15 days) is disclosed. The 2026-12-15 dry-run manifest produced under this ADR is not enrollable. (Review-r1 hardening, same registration: verify requires the receipt + sidecar, reloads denominator pins from disk, and rebuild-compares field-by-field; enrollment-eve re-pin records are validated (kind, eve window, receipt ordering, baseline differ); enrollable additionally requires the epm digest recomputed from the producer module and the system clock.)
  9. **Retraining.** Frozen at freeze except each producer's registered daily rolling update on strictly earlier-only data (ei strict-rolling, darko fit-as-of, epm per-origin snapshot, #678 sealed minutes within origin+5). No refits informed by window outcomes.
- **Unchanged:** the #572 protocol text, constants, scorer, and sealed artifacts (ADR-0072 and predecessors); ADR-0079 lean identities; #44 through 2027-01-15 and the #170/#544 minutes protocol under their own registrations; all frozen pins.
- **Amendment (2026-12-15, maintainer-authorized pre-enrollment date shift):** Moved the enrollment-eve re-pin and freeze from `2027-01-03` to **`2026-12-31`** (`REPIN_EARLIEST` shifted 3 days to `2026-12-29 ET`) and the trial window start from `2027-01-04` (Mon) to **`2027-01-01` (Fri)** so the prospective trial begins with 2027. Under the unchanged 2026-12-14 baseline pin (`24762cf3…`): window is `2027-01-01`–`2027-04-11` (**15 Monday–Sunday weeks**: 1 partial opening week Jan 1–3 with 24 games + 14 full weeks Jan 4–Apr 11 with 701 games = **725 games**), first enrolled tip is **`2027-01-01 17:00 ET`** (`0022600486`), `#44` overlap is **`2027-01-01`–`2027-01-15` (15 days)**, `≥13` nonempty-week and `≥500`-game gates are unchanged, and binding MDE80 at `n=725` improves slightly from `0.212 pt` to **`0.209 pt`** (`empirical_darko_649` `0.204 pt`; power at 1% = `0.464`; minutes MDE80 `0.086 min`). Pre-enrollment only; no outcomes inspected.
- **Links:** [#680](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/680), [#572](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/572), [#649](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/649), [#668](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/668), [v2 research record](research/m12-preregistration-v2-issue-680.md)

## ADR-0081 — epm_v2 live identity v4: mandatory schedule pin + runtime-safe producer provenance (#697)

- **Date:** 2026-12-15.
- **Status:** Accepted pre-enrollment (autonomous implementation of #697 under #668; amends the epm_v2 control identity registered in ADR-0080 item 4 only, before the 2026-12-31 enrollment-eve freeze).
- **Evidence class:** Original (identity registration) with Experimental verification (republish + parity below; see [issue-697 handoff](agent-runs/2026-12-15-issue-697.md)).
- **Decision.**
  1. **Mandatory denominator pin.** The #677 producer's scheduled-origin check is now fail-closed mandatory: the sibling `manifest.json` and its `sources.schedule.sha256` are required and must match the schedule parquet SHA-256; a sibling `pin.json` is required whose recorded `files["schedule.parquet"]` equals the same SHA-256 (and its `files["manifest.json"]`, when pinned, must match the manifest); and the pin's RFC 3161 receipt (`pin.tsr` over `pin.json`) must verify offline through `bil.evaluation.rfc3161_receipts`. No pin hash is hard-coded, so a future re-pin directory validates by the same rule. This closes the 677-r3 tamper-anchor weakness (missing manifest / missing sha / rewritten manifest all previously validated).
  2. **Runtime-safe producer provenance.** Producer manifests now record tree state `{"commit", "clean", "source"}`: `source="git"` when `.git` exists (commit = HEAD, clean = empty porcelain); `source="runtime-archive"` when there is no `.git` but a `REVISION` file sits at the runtime root (commit = REVISION, clean = true, because a git archive of a commit is by construction clean); otherwise `source="absent"`, clean = false. The #679 qualifier accepts `runtime-archive` as clean provenance for epm_v2 directly, and for darko_dpm via a qualifier-side fallback only: the darko manifest's git block is `clean=false` with no recorded head (false only because no `.git` existed), a `REVISION` file is present in the qualifier's own runtime which itself has no `.git`, and darko's recorded/computed module SHA-256 matches the registered pin `3be363fb…5bb`. The basis is recorded explicitly in provenance. The darko producer is not edited and its registered digest `7771916d…` is unchanged; a dirty real git tree (recorded head, clean=false) still flags on both arms.
  3. **New epm_v2 identity (v4).** `VERSION` bumped to `epm-v2-live-2027-v2` and the producer module changed (items 1–2), giving new stable method digest **`20ff359459530aef0291ab6ec83b01edfd221f4dce4c671ee4d3e15885229d48`** (module SHA-256 `6ee20f96a1354dd3a4b484e7571dfbd15d4911ddde73ce7cd521a89afc016701`), registered as `EPM_LEAN_DIGEST`/`EPM_MODULE_SHA256` in `bil.evaluation.m12_qualify_lean` and as the `EPM_V2_DIGEST_697_CANDIDATE` in `bil.evaluation.m12_preregistration_v2`. It **supersedes `17443834…ed9c` for the 2026-27 trial**; the #696 candidate constant is retained as historical only (classified `candidate_696_superseded_historical`, never final). The enrollable path is unchanged in kind: it still requires the supplied digest to equal the digest recomputed from `bil.models.epm.v2_live_2027` (`recompute_epm_final_digest`, verified to return `20ff3594…`).
  4. **Republish.** Published `data/processed/2026-27/epm-v2-live-v4/` for origins 2026-11-15, 2026-11-30 (issue-304/303 inputs), 2026-12-10, 2026-12-14, 2026-12-15 (live-feed-v1/2026-12-14 inputs), exclusive-create, v1–v3 untouched. Ratings and native heads are bit-identical to v3 on the four overlapping origins (method math unchanged); 2025-11-15 parity vs the frozen M11 export remains exact (max |Δ| 0.0). The daily script default EPM root is `epm-v2-live-v4`.
- **Unchanged:** the frozen EPM v2 method and freeze (`epm-freeze-v3.json`), all frozen ten-arm pins, ADR-0079 (ei_daily) and the darko_dpm digest `7771916d…`, ADR-0080 window/gates/power, #44 through 2027-01-15. The 2026-12-31 re-pin + freeze under ADR-0080 must supply the `20ff3594…` digest.
- **Links:** [#697](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/697), [#677](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/677), [#679](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/679), [#680](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/680), ADR-0080

## ADR-0082 — Historical official injury reports: mirror route, maintainer-run fetch and printed-clock ledger (#669)

- **Date:** 2026-12-15.
- **Status:** Accepted. On 2026-12-15 the maintainer asked Claude to carry out #669 and chose the fetch route: agents author and offline-test, and the maintainer runs the official-host fetch.
- **Evidence class:** Original (policy and ledger contract). Source facts are Documented in the [#669 record](research/injury-backfill-669.md).
- **Decisions:**
  - **Official host, maintainer-run only.** ADR-0051's injury-report capture extends to a one-off historical backfill of `https://ak-static.cms.nba.com/referee/injury/` with `bil.data.injury_backfill fetch`. The fetcher accepts only official report URLs, redirects included. It sends requests at least 2 s apart and at most 2,000 HTTP requests per run, retries included. It retries only on 429, 5xx or a network error, stops after ten consecutive failures, and uses an honest non-Claude user agent. Every attempt is receipted. A slot counts as never published only if it still answers `AccessDenied` two hours after its clock. Agents never run it and never request any `*.nba.com` host.
  - **Open GitHub mirror for raw bytes.** Agents may ingest `akng8/nba-injury-scraper` (pinned `02cfe44`) offline. The bytes are checked against the SHA-256 manifest in `yangzhou-tysportsanalytics/nba-point-in-time-availability-benchmark` (pinned `e967da0`). Files absent from that manifest are kept with `manifest_match = null`. Both are stored privately with no redistribution; the mirror has no license, so use is private and noncommercial.
  - **Ledger clock.** Historical reports have availability basis `printed_publication_clock`: the PDF's printed clock, not the file name. #55's live snapshots keep `capture_bound`. Each game keeps its printed tip. Consumers select reports at or before their own origin.
  - **Identity.** Player IDs come from team-scoped name resolution against retrospective rosters, used as an identity crosswalk only. The resolution order is exact key, then a unique suffix- and punctuation-folded key, then a unique league-wide key, flagged as such. Pool membership is never availability evidence.
  - **Live parser untouched.** Historical layouts (rotated pages, single-team matchups, carried game times) are handled in `bil.data.injury_history`. The live `availability_report` path is not changed here; its single-team defect is #709.
- **Unchanged:** ADR-0001, ADR-0051, zero temporal leakage, #55 and #170 live capture, #44, and the M12 trial pins. Nothing from this ledger enters #644, #544 or #667 without its own protocol.
- **Links:** [#669](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/669), [#709](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/709), [#55](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/55), [#170](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/170), [record](research/injury-backfill-669.md), ADR-0051

## ADR-0083 — Historical appearance sidecar from the official box and inactive list (#670)

- **Date:** 2026-12-16.
- **Status:** Accepted. On 2026-12-16 the maintainer asked Claude to tackle #670 with a free swarm of Paseo Ember agents.
- **Evidence class:** Original (classification and contract). Source facts are Documented in the [#670 record](research/historical-appearance-670.md).
- **Decisions:**
  - **Sources.** The sidecar for 2013–14 to 2025–26 is built from three SportsDataverse GitHub mirrors of stats.nba.com, pinned by release asset ID, size and SHA-256 (`bil.data.historical_appearance.PINS`):
    - `nba_stats_player_boxscores` (the official box `comment` and starter `position`);
    - `nba_stats_game_rosters` (the official inactive list);
    - `nba_stats_game_lineups`, for starters before 2017–18, when the box `position` is a roster position.

    No NBA host is contacted. ESPN boxes are corroboration only: they do not carry the inactive list.
  - **Grain (game, team, player)** in regular, play-in and playoff games. A team's rows are every player it listed, plus every other player in its season pool. A player is listed by at most one team per game.
  - **`played`** requires a canonical log row. Every canonical row must be `played` (0 silent drops), and positive box minutes without a canonical row fail the build.
  - **Reasons.** A box comment's reason is matched against explicit non-medical categories. Coach's decision gives `dnp_cd`. Any other non-empty reason is `medical` and gives `inactive_injured`. Rest, personal, suspension, transaction, G League, health-and-safety-protocol and other categories give `unknown`, with the category kept.
  - **Inactive list without a reason** gives `unknown`. `contract_status` follows the status through `bil.data.appearance.contract_status`. Only `unknown` rows fall back to their listing, so a reasonless inactive-list row maps to legacy `inactive`. #669 report statuses are not merged into the status; a consumer may join them under its own protocol.
  - **`not_on_roster`** means the player was on neither of the team's official lists for that game, while the team did publish an inactive list for it. The candidate players come from the team-season pool. Absence is relative to the team: a traded player can be `played` for his new team and `not_on_roster` for his old one in the same game. When a team-game has no inactive list, absence is `unknown` (`absent_unverified`).
  - **Clock.** The sidecar is postgame evidence. Its `available_at` is the capture time, and it is never a pregame feature for the game it describes.
- **Unchanged:** ADR-0001, ADR-0051, `bil.data.appearance` (#489 live precedence) and the frozen `availability_report.py` (imported, not edited). Nothing enters #644, #544, #489 or #667 without its own protocol.
- **Links:** [#670](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/670), [#489](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/489), [#669](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/669), [record](research/historical-appearance-670.md), ADR-0051

## ADR-0084 — Historical market odds: free open copies, eval-only store and fixed line-of-record precedence (#671)

- **Date:** 2026-12-16.
- **Status:** Accepted. On 2026-12-16 the maintainer chose the free-mirror route for #671 and allowed ESPN-derived copies as gap fill only. No purchase was made.
- **Evidence class:** Original (policy and store contract). Source facts are Documented in the [#671 record](research/market-odds-history-671.md).
- **Decisions:**
  - **Sources.** `bil.data.market_eval_history` pins 17 open files by SHA-256:
    - SBR season workbooks from Wayback, 2014–15 to 2022–23;
    - the hoopR-nba-data Odds API consensus closing file;
    - the minmaxxxer Hugging Face files, 2024–26;
    - the csdurfee Yahoo/BetMGM CSVs, 2021–25;
    - the llimllib ESPN DraftKings/ESPN BET export, 2025–26.

    None except minmaxxxer has a license covering the odds, and SBR's terms bar reuse without consent. Use is private and noncommercial, with no redistribution, as in ADR-0082. Agents never request ESPN, `*.nba.com` or Sports Reference hosts. Downloads are limited to GitHub raw, Hugging Face and Wayback.
  - **Eval-only store.** Raw bytes live under `data/raw/external/market-eval/historical-671/`, builds under `data/processed/market-eval-671/`. `tests/test_market_eval_lineage.py` allow-lists the module and scans `src/bil` for imports and paths. No training, feature, calibration or selection code may read the store. Market lines are never pregame inputs.
  - **Line of record.** One line per game, market and phase, chosen by a precedence fixed before any BIL comparison:
    - timestamped multi-book consensus (The Odds API) first;
    - then other consensus (minmaxxxer), then a single named book (BetMGM via Yahoo), then SBR;
    - ESPN-derived books last.

    ESPN-derived books vote and compete only when no other source has a usable quote. A candidate is skipped when it is more than 3 points (spread), 6 points (total) or 0.15 (win probability) from the median of the whole voting pool, which needs at least three quotes. It is also skipped when its spread contradicts its own moneyline, and a Yahoo line is dropped when it differs from its own pregame summary. Nothing is repaired. Rejections and flags are counted per build.
  - **Acceptance.** A build passes when closing spread, total and moneyline coverage is at least 98% of canonical games (regular season, play-in, playoffs and the NBA Cup final) in each season from 2021–22 to 2025–26, and every source's home spread correlates negatively with the home margin. The 2026-12-16 build passes; its lowest season is 2022–23 moneyline at 98.79%.
- **Known gaps:**
  - no opening lines for 2023–24 or for 2022–23 after 2023-01-16;
  - opening moneylines only for 2024–26;
  - quote clocks only on The Odds API rows.

  Filling the gaps needs a paid source, such as Olivier World ($299) or DunkAPI ($349), and a new maintainer decision.
- **Unchanged:** ADR-0001, ADR-0051, the #489 live `market_eval` store and evaluator, zero temporal leakage and the M12 trial pins.
- **Links:** [#671](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/671), [#489](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/489), [record](research/market-odds-history-671.md), ADR-0051, ADR-0082

## ADR-0085 — Pre-NBA priors: NCAA mirror admission, G League maintainer capture and the pre-NBA clock (#674)

- **Date:** 2026-12-16.
- **Status:** Accepted, with the source terms flagged for maintainer confirmation. On 2026-12-16 the maintainer asked Claude to tackle #674. The issue named the sources: "permitted SportsDataverse NCAA (hoopR/men's college box)" and "Official NBA Stats G-League logs (LeagueID=20, maintainer-run under ADR-0051)". Two terms questions are open: stats.ncaa.org's terms, and the ESPN-derived IDs in the crosswalks (the Disney terms caution, as in #671). The maintainer may narrow or revoke either source.
- **Evidence class:** Original (policy and data contract). Source facts are Documented, and the ESPN ID continuity is Inferred, in the [#674 record](research/transactions-prenba-priors-674.md).
- **Decisions:**
  - **NCAA source.** Private research may use SportsDataverse's `ncaa_mbb_player_box` (stats.ncaa.org box scores, ending years 2010–2026) with the `mbb_crosswalk` and `nba_crosswalk` player crosswalks. All 60 assets are pinned by release asset ID, size and SHA-256 (`bil.data.pre_nba_pins_674`). Agents download only from GitHub. The compilation's license does not grant the underlying rights, so use is private and noncommercial with no redistribution.
  - **Identity through ID columns only.** NCAA rows reach NBA `player_id` only through the published crosswalk columns: stats.ncaa.org → ESPN → NBA. This code adds no name matching. The upstream ESPN→NBA crosswalk was name-matched by its publisher, so only its `exact_name` and `espn_id_carry` rows are used. NCAA↔ESPN must be one-to-one per season, and ESPN→NBA must be a function. A name check may remove a link but never create one. Pre-2016 college players whose ESPN college ID differs from their NBA ID stay unlinked until a reviewed alias ledger exists.
  - **G League route.** No permitted mirror exists. The `leaguegamelog?LeagueID=20` capture is maintainer-run under ADR-0051 (`stats.nba.com` only). `stats.gleague.nba.com` is not added to the allow-list. **Amended 2026-12-21:** the `/stats/` API refuses the maintainer's requests, so at the maintainer's request a maintainer-run ESPN capture (`bil.data.gleague_espn_674`, `site.api.espn.com` `nba-development` scoreboards and box scores) is the G League route, under the same Disney terms caution as the crosswalk IDs.
  - **Clock.** An NCAA season line is usable at an origin only if its last game is strictly before the origin date. A G League game is usable if it was played strictly before the origin date and, for the strict tier, received before the origin instant. All back-captured rows are retrospective tier.
  - **Transactions.** No new transaction table. The #217 movement snapshot and its `roster-events-v2` build remain the source of historical transaction dates. The #674 audit shows that the build gives a usable, unblocked arrival strictly before the first game for 83.5%–87.3% of 2015–26 team changes, by change type. The rest are blocked events, same-day moves and moves with no dated arrival.
- **Unchanged:** ADR-0001, ADR-0051 (and its allow-list), `local_capture.py`, `player_identity.py`, the frozen baselines and the M12 trial pins. No feature enters a model without its own protocol.
- **Links:** [#674](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/674), [#217](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/217), [#673](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/673), [record](research/transactions-prenba-priors-674.md), ADR-0051

## ADR-0086 — Live injury-report parser fixes land before the M12 v2 freeze (#709, #710)

- **Date:** 2026-12-17.
- **Status:** Accepted. The maintainer chose to land both fixes before the 2026-12-31 enrollment-eve freeze, so the Dec 16–30 burn-in and the #704 repin both run on the fixed parser.
- **Evidence class:** Documented (snapshot measurements) and Original (parser contract).
- **Decisions:**
  - **Severity (#710).** `classify_injury_reason` strips a leading `Injury/Illness -` category (hyphen, en dash or em dash) before matching. A bare `Injury/Illness` is `unknown`.
  - **Single-team matchups (#709).** `parse_pages` keeps a report whose matchup prints one team. The unlisted team has no `TeamSubmission` and is unknown, never "no injuries". Zero teams, or more than two, still fail.
  - **Measured on all 263 local #55 snapshots:**
    - Parseable snapshots went from 173 to 263.
    - Games with no eligible report went from 25 to 7.
    - Covered team slots went from 206 to 239.
    - No game lost a team that the strict parser had covered.
  - This supersedes ADR-0083's wording "the frozen `availability_report.py`". The module is pinned only at runtime, by `m12_rehearsal`, and the #704 repin captures it.
- **Links:** [#709](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/709), [#710](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/710), [handoff](agent-runs/2026-12-16-issues-709-710.md), ADR-0083

## ADR-0087 — Keep the full ten-arm reference after the matched-minutes comparison (#723)

- **December 19, 2026 · Historical research only.** The [protocol](research/sub13-protocol.md) and amendment 1 select Return and Rotation on 2021–23. Keep the pure39 training history before reliable availability and every fallback game. When evaluating a new rotation, require both the original reference and identical rotations with the original full weights. Apply the absolute target independently.
- **Experimental evidence.** The [3,680-game comparison](research/sub13-results.md) scored 13.863 against 14.096 original and 13.893 matched. The matched gain missed the required point reduction and interval in both cohorts. Preserve the negative result and withhold advancement. The capped workload forecast remains useful for research.
- **Consequence.** Keep [#730](research/sub13-readiness.md) separate from #680. No live configuration, study window, incumbent or eligibility decision changes. Keep closing lines in the isolated post-decision evaluation only under ADR-0084.

## ADR-0088 — Measure gains over the availability-aware ensemble and report the closing gap (#723)

- **December 19, 2026 · Research targets for future proposals.** At the maintainer's request, use paired margin RMSE against Ten + Return as the main model comparison. Keep original Ten as a control. A candidate with different minutes also faces Ten with its own minutes. Track the closing gap toward zero after the decision under ADR-0084. Keep sub-13 as a separately evidenced stretch goal.
- **Evidence.** On [3,680 historical games](research/sub13-results.md), changing the ensemble’s minutes reduced RMSE by 0.203. Rotation improved a further 0.030 with a paired interval spanning zero. Its gap to the close was 0.194. The [updated targets](research/sub13-readiness.md#updated-research-targets) distinguish the minutes change from a new model and describe the evidence each needs.
- **Scope.** Preserve ADR-0087, the [#738 protocol](research/sub13-passing-protocol.md), earlier results and registered decisions. This change does not promote a model, authorize deployment or enroll games.

## ADR-0089 — Admit an unlicensed GitHub copy of NBA closest-defender splits (#673)

- **Date:** 2026-12-20
- **Status:** Accepted. The maintainer decided it on 2026-12-20 ("Yes, let's admit it").
- **Context:** Every `stats.nba.com/stats/leaguedashplayerptshot` request timed out, from the Mac mini and through VPN exits, so the ADR-0051 maintainer route for #673's shot-difficulty splits is unavailable. The project does not route around the refusal. `gabriel1200/site_Data` on GitHub publishes the closest-defender bands per player-season for 2013–14 onward. It carries no license file, and an earlier audit (#672) had rejected an unlicensed GitHub copy for that reason alone.
- **Decision:**
  - Admit `gabriel1200/site_Data` for private, noncommercial research only, as an exception to the license requirement for GitHub mirrors. Zero redistribution, with NBA.com and repository attribution.
  - Use: the closest-defender player CSVs for 2013–14 to 2025–26, regular season and playoffs, pinned to commit `9fd8ff56…`. Each file is pinned by size and SHA-256 (`bil.data.closest_defender_pins_673`).
  - Every build checks the bands against the independent CC-BY-4.0 SportsDataverse `hoopR-nba-stats-raw` overall totals, both league-wide and per player, and fails closed.
  - Agents fetch only `raw.githubusercontent.com` at the pinned commits.
- **Consequences:**
  - #673 gets closest-defender splits for 13 seasons. The bands match the independent totals within 0.3%, and all 6,908 player-seasons join to the canonical table.
  - Shot-clock, dribble and touch-time splits stay missing.
  - The admission covers this repository and these files only. Other files in it, and other unlicensed repositories, need their own decision.
  - Revisit if the author adds a license or asks for removal, or if `/stats/` access returns.
- **Unchanged:** ADR-0051, the agent ban on NBA hosts, the trial freeze and pins.
- **Amendment (2026-12-21):**
  - The admission extends to `dribbleshot.csv` and `dribbleshot_ps.csv` in the same repository at the same commit: dribble-count splits from `leaguedashplayerptshot`, 2013–14 to 2025–26.
  - The maintainer asked for this on 2026-12-21 ("Can you tackle this now"), after a survey listed these files as worth grabbing.
  - The same terms and checks apply (`bil.data.dribble_splits_673`).
  - The 2024–25 and 2025–26 regular-season copies were taken just before those seasons ended. Each row records its season's ratio to the overall totals, and a season below 0.95 is refused.
  - Other files in the repository still need their own decision.
- **Links:** [#673](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/673), [record](research/synergy-ptshot-673.md#6-closest-defender-splits-from-github-copies-2026-12-20), ADR-0051

## ADR-0090 — Build per-game player tracking from the SportsDataverse raw mirror (#672)

- **Date:** 2026-12-21
- **Status:** Accepted. The maintainer approved the build for all seasons on 2026-12-21 ("Yes please, all seasons").
- **Context:**
  - The #672 audit (2026-12-16) found no mirror of per-game `boxscoreplayertrackv3`, so it specified a maintainer capture (ADR-0051).
  - That capture is blocked while `stats.nba.com/stats/` times out from the maintainer network, and the project does not route around the refusal.
  - SportsDataverse `hoopR-nba-stats-raw` (CC-BY-4.0), which #673 already pins, holds the publisher's captures of those per-game responses. The audit had not checked it.
- **Decision:**
  - Build #672 tracking for 2013–14 to 2025–26 regular season and playoffs from that repository, pinned to commit `7f342b77…` and the tracking folder's git tree `843e0f77…`.
  - Agents fetch only from GitHub (a sparse clone). The import verifies every file against the pinned blob hash.
  - Files go into the #672 store as `track` observations with the publisher's `meta.time` as `observed_utc`.
  - Every build is cross-checked against the #670 canonical appearances and fails closed on any disagreement.
- **Consequences:**
  - 432,275 player-game rows for 16,758 games. They are a retrospective tier, since the publisher fetched them in July 2026.
  - Per-game hustle remains uncovered. The ADR-0051 capture stays its only route.
  - `rows_as_of` gains an `endpoints` argument (default all, unchanged), so track-only use is possible.
  - Attribution: NBA.com via SportsDataverse (CC-BY-4.0). Private noncommercial research, no redistribution.
- **Unchanged:** ADR-0051, the agent ban on NBA hosts, the trial freeze and frozen pins. No model is retrained before the 2027-01-01 trial.
- **Links:** [#672](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/672), [record](research/boxscore-tracking-hustle-capture.md#6-tracking-from-the-sportsdataverse-raw-mirror-2026-12-21), ADR-0051, ADR-0089

## ADR-0091 — Replace the shared Frontier 2.0 wrapper with ten estimator-native rebuilds (#764)

- **December 21, 2026 · Experimental.** The maintainer rejected the first Frontier 2.0 delivery (#769–#779): one shared possession ridge around ten replicas. Each family is rebuilt inside its own estimator in `bil.models.plus2` (#810–#819), and #814 blends their ratings before one game head.
- **Decision.** The v2 families and `all10_stacking` replace the first Plus models and ensemble as research challengers. The first versions stay as comparisons. Only data loading, linear algebra and scoring are shared.
- **Decision.** History starts in 2002-03 where a family benefits, 1996-97 for box scores, and 2014-15 otherwise. 2002-03 is never a label season (ADR-0045), and 1996–2001 play-by-play stays out (ADR-0068).
- **Evidence.** Nine of ten families clearly beat their replicas on stress; BPM+ is clearly worse. The ensemble scores 13.7290 on stress, against 13.7058 for xRAPM v10 and 13.7514 for the first ensemble. Neither difference is clear.
- **Consequence.** v10 stays the research reference. Nothing is promoted, installed or enrolled, and nothing earns prospective credit.
- **Links:** [protocol](research/m12-frontier-protocol.md), [families](research/m12-plus-v2.md), [ensemble](research/m12-frontier-ensemble-v2.md), ADR-0045, ADR-0068

## ADR-0092 — Keep v10 after all eight BIL Pure changes (#781, #782)

- **December 21, 2026 · Experimental.** Eight prespecified changes to xRAPM v10 were scored: two rating swaps and two blends (#781) and four corrections for availability, lineups and roles (#782). The limit was six; the maintainer approved two more for rerunning #781 on the rebuilt Frontier 2.0 models.
- **Decision.** Keep v10 as the research reference. With the rebuilt models neither change beat it on development (12.9577 and 12.9753 against 12.9532), and none of the four corrections did. The first run's rating swap led by 0.0003, a tie, on models ADR-0091 replaced.
- **Consequence.** The BIL Pure budget is spent. More changes to v10 on these seasons need a new approval. The #783 plan for a prospective test names v10 as its candidate; its window and enrollment still need maintainer approval.
- **Links:** [comparison](research/m12-pure-combined-v2.md), [error audit](research/m12-pure-errors.md), [prospective plan](research/m12-pure-prospective-plan.md), ADR-0091

## ADR-0093 — A separate store and contract for lagged closing spreads (#784)

- **Proposed December 21, 2026, revised December 22. Status: Accepted.** The maintainer approved option A and merging #849 on December 22, 2026.
- **Scope (maintainer, December 22, 2026).** Design only: this record, the contract and synthetic leakage tests. No real market-informed experiment.
- **Question.** May a separate Market-Aware model learn from closing spreads of earlier, finished games?
- **Decision.** Allow one source, the pinned Odds API consensus closing spread, for private noncommercial research in its own store. It is the only stored source with quote times and covers 97–100% of games in each scored season. Its publisher says the open license does not cover the odds, so merging accepts that rights position.
- **First use.** #849 left the code's source and forecast lists empty. The reviewed #785 protocol PR registers one source, `oddsapi_consensus`, and one v10 forecast file. It takes tip-off from play-by-play clocks, because listed starts run about 11 minutes early.
- **Guardrails.** Only lines their source labels as closing count, and only for games final before a refresh on the forecast day; doubtful times, revisions and values are rejected. Pure forecasts are sealed and read one way. Market-informed output is labelled and cannot be loaded as Pure. Callers cannot widen the approved lists.
- **Alternatives.** All stored sources, a paid source, live capture only, or stop.
- **ADR-0084** gains only this exception. Everything else in it stands.
- **Unchanged:** ADR-0001, ADR-0051, the evaluation-only stores and their lineage tests, v10 and the trial pins.
- **Links:** [contract](research/m12-market-aware-contract.md), [odds record](research/market-odds-history-671.md), [#784](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/784)

## ADR-0094 — Declare severity tiers for common unclassified injury reasons before the freeze (#721)

- **December 22, 2026 · Status: Accepted.** The maintainer chose to land this before the December 31 freeze, so the #704 repin captures it.
- **Evidence class:** Original (declared mapping) and Documented (row counts).
- **How it was declared.** From medical meaning and the printed wording only. No game result, minutes or forecast was read. The v4 minutes model
  already treated injury management, reconditioning and "Not With Team" the same way.
- **Second pass only.** The new rules run when no older rule matches, so they can only move a reason out of `unknown`.

  | Tier | Newly mapped reasons | Why |
  | --- | --- | --- |
  | `major_surgery_return` | arthroscopy, repair, reconstruction, fracture, stress reaction, rupture, tear, disc herniation | surgery or structural damage |
  | `rest_load_mgmt` | "… Management", reconditioning | planned handling of a known problem |
  | `minor_soft_tissue` | plantar fasciitis, bursitis, impingement, synovitis, tenosynovitis, inflammation, tightness, stiffness, effusion, swelling, patellofemoral pain, hip pointer, bony edema | inflammation, overuse or bruising |
  | `personal_suspension` | Not With Team, Trade Pending | away for a reason that is not medical |

- **Kept `unknown` on purpose:** partial tears (between minor and major), concussions (their own return protocol), subluxation,
  hyperextension, athletic pubalgia and stingers (severity varies widely), "injury recovery" (the injury is not named), splints and face masks
  (equipment), coach's decisions, and a bare body part.
- **Measured on all 333 local #55 snapshots,** November 27 to December 21, 27,600 player rows:

  | Tier | Before | After |
  | --- | ---: | ---: |
  | `g_league_two_way` | 7,985 | 7,985 |
  | `minor_soft_tissue` | 8,042 | 9,524 |
  | `major_surgery_return` | 3,163 | 5,114 |
  | `rest_load_mgmt` | 127 | 2,002 |
  | `illness` | 816 | 816 |
  | `personal_suspension` | 181 | 519 |
  | `unknown` | 7,286 | 1,640 |

  No row left a tier it already had.
- **Effect on running work.** The daily #170 forecasts use status, not severity, so they do not change. No registered or
  prospective evaluation uses these tiers, and the multipliers in `availability_489_eval` remain unregistered and unchanged.
- **Effect on past research.** #793's retrospective rest study did use the tiers, as inputs and to find listed-rest absences. Its results stand on
  its saved ledger, which keeps the old tiers. A rebuilt ledger would change its inputs and which games it counts, so reproduce it only from the
  saved one.
- **Effect on new builds.** Postgame appearance builds can now label a missed game `inactive_injured` instead of `unknown`, which also changes
  their label fingerprints.
- **From here** a new mapping needs a new decision, and never one made after looking at evaluation games.
- **Links:** [#721](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/721), ADR-0086, [handoff](agent-runs/2026-12-22-issue-721-severity.md)

## ADR-0095 — Do not adopt lagged closing lines for BIL forecasts (#788)

- **December 22, 2026 · Status: Accepted.** Follows the rules fixed in the #785, #786 and #787 protocols before scoring.
- **Evidence class:** Experimental, `retrospective_exposed`. No prospective claim.
- **Question.** Do closing spreads from earlier games improve v10 beyond what its own past misses show?
- **Decision.** No. BIL Market-Aware is not adopted, enrolled or promoted, and v10 is unchanged. On the deciding seasons, lines change RMSE by −0.001 [−0.015, +0.014] in the Bayesian model and −0.005 [−0.017, +0.0004] in the regression. No arm beats v10 on RMSE there.
- **Prospective test.** Not recommended: a 0.005-point gain would take on the order of 20 seasons to confirm. Any such test needs separate maintainer approval.
- **Unchanged:** ADR-0084 and ADR-0093, including the bar on using these findings to change Pure or Frontier, and on current-game prices.
- **Links:** [decision report](research/m12-market-aware-decision.md), [#788](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/788)

## ADR-0096 — BIL xRAPM-Pure is the self-contained challenger to v10 (#859)

- **December 22, 2026 · Status: Accepted for research. Enrollment for 2026-27 awaits the maintainer.**
- **Evidence class:** Original model, Experimental result, `retrospective_exposed`. No prospective claim.
- **Question.** Can v10 drop Core6 and SportsDataverse's ratings and use only ratings BIL computes?
- **Decision.** Yes, with no detectable loss on 2023-24 to 2025-26. Equality is not proven. The challenger is `xrapm4_kalman`: v10's four xRAPM arms at 2/3 and a weekly possession Kalman filter at 1/3, with the
  same blend in v10's three rating side features. Everything else is v10.
- **Evidence.** RMSE against v10 is −0.016 [−0.035, +0.004] on 2023-24 to 2025-26 and +0.023 [−0.005, +0.052] on DEV. It does not beat v10, and it missed the
  DEV target of 12.9532. It passes the protocol's rule for running beside v10.
- **Unchanged.** v10 stays the main model. No live job, freeze, trial or enrollment changes.
- **From here.** Its settings are fixed. A changed version, including the stacker described in the protocol, needs new seasons for a fair test.
- **Links:** [report](research/m12-xrapm-pure.md), [protocol](research/m12-xrapm-pure-protocol.md), [#859](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/859)

## ADR-0097 — xRAPM-Pure updates daily and keeps its fixed blend (#862)

- **December 22, 2026 · Status: Accepted for research. Enrollment for 2026-27 awaits the maintainer.**
- **Evidence class:** Original model, Experimental result, `retrospective_exposed`. No prospective claim.
- **Question.** Does xRAPM-Pure (ADR-0096) improve with daily ratings, or with blend weights learned from past games?
- **Decision.** Daily ratings replace weekly ones in the self-contained challenger. The blend stays at 2/3 xRAPM and 1/3 Kalman filter. Learned weights are dropped.
- **Evidence.** On 2023-24 to 2025-26, daily minus weekly RMSE is −0.013 [−0.028, +0.001]. That passes the protocol's replacement rule and misses its "beats"
  rule. Over eight seasons it is −0.004 [−0.014, +0.005]. Learned weights changed Stress RMSE by +0.0004 to +0.0005.
- **Unchanged.** v10 stays the main model. No live job, freeze, trial or enrollment changes.
- **Known quirk.** v10's player list depends on which later seasons are loaded, so a box score can count before a player's first possession. The daily arms fix
  it. v10 and the weekly arms keep it, to match sealed results. Its measured effect on DEV is less than 0.0003 RMSE.
- **Links:** [report](research/m12-xrapm-daily.md), [protocol](research/m12-xrapm-daily-protocol.md), [#862](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/862)

## ADR-0098 — One joint model replaces the xRAPM and Kalman blend (#863)

- **December 22, 2026 · Status: Accepted for research. Enrollment for 2026-27 awaits the maintainer.**
- **Evidence class:** Original model, Experimental result, `retrospective_exposed`. No prospective claim.
- **Question.** Can one daily model that learns from all three possession targets replace the blend of xRAPM and a one-target Kalman filter (ADR-0096, ADR-0097)?
- **Decision.** Yes. BIL-Joint (`joint`) becomes the self-contained challenger in place of `daily`. The reason is simplicity at equal accuracy, plus player ratings with
  uncertainty.
- **Evidence.** On 2023-24 to 2025-26, joint minus daily RMSE is −0.002 [−0.022, +0.016], which passes the protocol's replacement rule. Against v10 it is −0.031
  [−0.061, −0.003], which passes its "beats" rule. Over eight seasons it is level with both: +0.001 [−0.012, +0.013] and −0.001 [−0.022, +0.018].
- **Correlated targets.** The three targets describe the same play, so the model uses their joint noise and only the targets that were observed. A stand-in for missing
  shot data must never be treated as a measurement.
- **Unchanged.** v10 stays the main model. No live job, freeze, trial or enrollment changes.
- **Links:** [report](research/m12-bil-joint.md), [protocol](research/m12-bil-joint-protocol.md), [#863](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/863)

## ADR-0099 — Prefer BIL-Joint Context for the offline margin challenger (#868)

- **December 22, 2026 · Status: Research only.** Original model, Experimental result, `retrospective_exposed`, no prospective claim.
- **Decision.** Recommend `joint_context` for consideration at the freeze. Keep #863's `joint` as the player model and unadjusted comparator.
  No change to v10, live jobs, trial, enrollment or #864's roster.
- **Evidence.** On 3,680 games in 2023–26 the fixed seeding and rotation adjustment passed the locked test against `joint`:
  RMSE difference −0.0216 [−0.0371, −0.0071], win log loss difference −0.00079. The interval against the close includes zero.
- **Tradeoff.** Requires past projections and standings. The improvements are small and retrospective; only new games can confirm them.
- **Links:** [report](research/m12-bil-joint-context.md), [protocol](research/m12-bil-joint-context-protocol.md), [#868](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/868)

## ADR-0100 — Extend frozen inputs by a season in an overlay, with pins added in memory (#861)

- **Status.** Accepted 2026-12-22. **Evidence class:** Inferred.
- **Context.** Every M12 candidate checks its inputs against hashes in frozen code, and those stop at 2025-26. Editing the frozen modules would break the freezes that pin their hashes.
- **Decision.** Build 2026-27 in a separate folder of links plus new files, with the existing builders. `season_extension.register` verifies each new file against `extension.json` and adds its pin for one process. Frozen source and existing data stay as they are.
- **Sources.** GitHub-published mirrors and files the maintainer's jobs already captured. No NBA host is contacted. 2026-27 market lines are evaluation-only gap fill under ADR-0084.
- **Consequences.** 374 of 434 games have usable possessions, against 99% last season, because no mirror carries liveData. The other games are still forecast. Any run on 2026-27 must name the `extension.json` hash it used.
- **Links:** [report](research/m12-season-2026.md), [#861](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/861)

## ADR-0101 — Run BIL-Joint Context live, with the #791 totals head (#864)

- **Status.** Accepted 2026-12-22. **Evidence class:** Experimental, `retrospective_exposed`.
- **Context.** v10, BIL-Joint and BIL-Joint Context had to be compared once on 2026-27, a season none was built on. 433 games cannot separate models this close, so the choice was fixed first: a preferred order, changed only by clear evidence.
- **Decision.** `joint_context` is the model for #865 and M13, with `joint` and `v10` as shadows. The `full` totals head stays: `scorers` was worse this season. No candidate raised an overfitting warning.
- **Consequences.** v10 runs without its six outside ratings, which have no 2026-27 feed. No live, prospective or betting claim follows. This season no longer counts as unseen for these models.
- **Caution.** Against closing lines the model was 0.175 points worse [−0.055, +0.396], the weakest of the seven seasons compared.
- **Links:** [report](research/m12-season-2026-results.md), [protocol](research/m12-season-2026-protocol.md), [#864](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/864)

## ADR-0102 — Rebuild daily from the frozen stages, and continue the joint filter (#865)

- **Status.** Accepted 2026-12-22. **Evidence class:** Inferred. Installing the job still needs the maintainer.
- **Context.** Live forecasts must equal what was tested, but the frozen builders only know finished games, and refitting BIL-Joint's filter took about 30 minutes a night.
- **Decision.** Each night runs #864's stages unchanged on a new season folder, with today's games added as placeholders, and stops if any sealed past forecast is missed. The filter continues from the last night's saved state only if every earlier input still reads the same and the same code wrote it. Injury reports trigger a refresh that leaves the ratings alone.
- **Alternatives.** Separate live code would be faster but could drift from the tested models. A nightly refit is simpler but slower, and gives the same numbers.
- **Consequences.** About 8 minutes a night and 6 per refresh, under 6 GB for the largest step. An export appears whole or not at all. Betting data is never read.
- **Links:** [report](research/m12-live-runner.md), [runbook](refresh.md#nightly-runner-for-2026-27-865), [export fields](live-exports.md), [#865](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/865)

## ADR-0103 — Serve the website from checked JSON files, and say which forecasts were saved before tip-off (#873)

- **Status.** Accepted 2026-12-22. **Evidence class:** Inferred. The site stays local; publishing needs #49.
- **Context.** M13's pages need real model output, but web code must not fit models, read private pickles or show stale or invented numbers by accident.
- **Decision.** `bil.site.build` turns a sealed export and its run into JSON after checking every hash. The API only serves those files. Missing data is an error, never a fixture. The headline rating is JALEN's current estimate, compared with the same estimate before opening night.
- **Track Record.** A live forecast written before tip-off replaces the one rebuilt later from dated information. Both kinds are counted openly, next to an untuned Elo and a home edge.
- **Consequences.** The site must be rebuilt after each nightly run. Until a live job is installed, every scored forecast is a rebuilt one.
- **Links:** [guide](site.md), [#873](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/873)

## ADR-0104 — Explain ratings with a daily regression, and keep hindsight in its own box (#797)

- **Status.** Accepted 2026-12-22. **Evidence class:** Original method, Experimental result.
- **Context.** Readers want to know why a rating is what it is. The box-score prior is a set of trees, and #794's hindsight value answers another question than the rating.
- **Decision.** The nightly `prepare` step splits each rating into skill parts with a ridge regression of the prior on its own inputs, plus the exact on-court part. The misfit is shown, not hidden. A new nightly `attribution` step writes #794/#796 play credits. Only the site reads both. The page puts hindsight in a separate box that says it is not a forecast.
- **Play types** are shown for last season only, because #673 has no dated files for this season. Types and similar seasons describe style, not quality.
- **Consequences.** Exports made before this change cannot feed the new pages; the next nightly build can. Parts are shares of an estimate, not causal values of a skill.
- **Links:** [guide](site.md), [#797](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/797)

## ADR-0105 — Answer what-if questions with the night's own arithmetic (#798)

- **Status.** Accepted 2026-12-23. **Evidence class:** Inferred (exact repeat of a frozen model); minute limits are Original and untested.
- **Context.** A full rebuild for a changed injury report takes minutes. A separate approximate model would disagree with the published forecast.
- **Decision.** The nightly run saves each player's Return-EB-v6 weight under every status and the week's fitted coefficients. One standard-library module, used by the run's own check and by the web server, repeats the rest. The run fails if that does not give back the night's forecasts.
- **Consequences.** Answers are instant and equal the model's. A change to the model's head or minutes needs the same change in `bil.site.scenario`; the nightly check catches a miss. Runs take about two minutes longer.
- **Links:** [guide](site.md), [results](research/m13-whatif.md), [#798](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/798)

## ADR-0106 — Project the rest of the season from skill, minutes and availability separately (#799)

- **Status.** Accepted 2026-12-23. **Evidence class:** Experimental; the nine-category values are arithmetic on it.
- **Context.** Fantasy tools need totals for the rest of a season. The model forecasts single games.
- **Decision.** Multiply DARKO+'s per-36 rates, a regression for minutes and a regression for the share of games played. In walk-forward tests this beat season averages in every category. League settings, punting and points weights stay in the browser.
- **Consequences.** The nightly run gains an `outlook` step of about 20 seconds. Injury news reaches it only through missed games. Openings show extra minutes at usual rates plus #792's effect of a bigger role, for points and assists only.
- **Links:** [guide](site.md), [results](research/m13-outlook.md), [#799](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/799)

## ADR-0107 — Publish player-stat chances by counting draws, one tested kind at a time (#800)

- **Status.** Accepted 2026-12-23. **Evidence class:** Experimental.
- **Context.** #800 forbids uncalibrated chances. The simulator failed one of #795's own checks, so passing in general could not be assumed.
- **Decision.** Ask the shipped code questions about past seasons, with limits set first, and offer only the kinds that pass. Count one player's stats together, and a player with the game's total. Multiply different players, because linking them forecast no better; this leaves #800's teammate links undelivered. Correct blocks and fouls with two numbers each. Save 5,000 draws a game and count them on request.
- **Consequences.** Refused: a team win as a leg, rebounds + assists, legs under 3% or over 97%, more than five legs. Any change to the simulator, the lines or `bil.site.props` needs a new run of `bil.evaluation.m13_props`. No betting data is involved.
- **Links:** [guide](site.md), [results](research/m13-props.md), [#800](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/800)

## ADR-0108 — Forecast the season by playing it out from player ratings and the team's margin (#801)

- **Status.** Accepted 2026-12-23. **Evidence class:** Experimental.
- **Context.** The site needs win totals, playoff and title chances, lottery and award races. The model forecasts single games.
- **Decision.** Simulate the remaining schedule and the playoffs 10,000 times from ratings, expected minutes and week-by-week absences that can last into the playoffs, with team-level error and drift fitted by likelihood. The team's own margin so far gets a weight; ratings alone did as well. Awards are a small voting model on ten winners.
- **Consequences.** The nightly run gains a `playout` step. In the last three seasons win totals and playoff chances were no better than from team margins alone; title chances were. The page says so. Lottery details that no source states are assumptions, named in the results.
- **Links:** [guide](site.md), [results](research/m13-season.md), [#801](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/801)

## ADR-0109 — Value trades and contracts from JALEN and #793, with trades cut to what past moves were worth (#802)

- **Status.** Accepted 2026-12-23. **Evidence class:** Experimental.
- **Context.** #802 asks for trade, contract and rest tools. JALEN's ratings are too young to learn five-year changes from, and nothing had tested whether a rating moves with a player.
- **Decision.** Add #793's yearly changes to JALEN's ratings; they beat carrying ratings forward at one to five years. Multiply what a trade moves by 0.66, the slope found in 2,037 mid-season moves, and add its error to the range. Ship no salaries: readers type them or name a file in `BILL_CONTRACTS`. Plan rest by win chance only.
- **Consequences.** In the last three seasons the worth of a move could not be told from zero, and the page says that the evidence is weak. Salary files from public repositories need their own source decision. A few cap rules are checked; exceptions, salary matching and the health benefit of rest are not.
- **Links:** [guide](site.md), [results](research/m13-values.md), [#802](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/802)

## ADR-0110 — Forecast games in progress from saved play-by-play files, and connect no feed (#803)

- **Status.** Accepted 2026-12-23. **Evidence class:** Experimental.
- **Context.** #796 chose an in-game model on a table of possessions. #803 needs it on a feed, with delays measured and lagging feeds handled. Agents may not collect from NBA hosts (ADR-0051).
- **Decision.** One plain-Python file reads events and forecasts, for replays, the live watcher and the web server alike. The watcher reads files in the league's format from a folder and never contacts a site. Each file is read from the start, and any change to its content is a new forecast in the log, so corrections are never lost. A game is over only when its plays explain the final score. A forecast is not shown as live if the watcher or the files stop for a minute, if no play came for longer than a stoppage lasts, or if the feed contradicts itself. Then the page keeps the last good forecast and says why. Charts and checks use the same games: those whose events lead to the schedule's score. #796's line-up arm stays out, since #796 did not select it.
- **Consequences.** The nightly run gains a `replays` step, and the page works without a feed. Connecting one is the maintainer's decision. Live delays, calibration on forecasts saved during games and the players on the floor are still missing, and the first two come before any public release.
- **Links:** [guide](site.md), [results](research/m13-inplay.md), [#803](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/803)

## ADR-0111 — Keep price benchmarks, line movement and stake sizes offline, in one module that nothing imports (#804)

- **Status.** Accepted 2026-12-23. **Evidence class:** Experimental, `retrospective_exposed`.
- **Context.** The maintainer asked for #797 to #804. #804 is gated: no source of player-prop prices is approved, the prospective tests have not passed, and no market product is authorized.
- **Decision.** Build only what the gates allow. `bil.evaluation.m13_execution` scores forecasts against prices, measures how spreads move from open to close on #671's store (ADR-0084), and sizes bets that depend on each other. A test keeps every other module and the web server from importing it. The site shows none of it.
- **Consequences.** #804 stays open until the maintainer chooses a licensed source of timed player-prop prices and the prospective tests pass. The result on spreads is no evidence of an edge: the forecast can use later news than the opening line, opening and closing lines mostly come from different sources, and betting every game at the close returned nothing.
- **Links:** [results](research/m13-execution.md), [#804](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/804)

## ADR-0112 — Install the nightly runner, sign every export and rebuild the site after each run (#884)

- **Status.** Accepted by the maintainer, 2026-12-23. **Evidence class:** Original (operations).
- **Context.** #865 left the scheduled job and outside timestamps to the maintainer, who approved both: a build "overnight after West Coast games finish, with clear logs", around 5:00 New York time, and RFC 3161 signatures "so our Track Record is verifiable".
- **Decision.** The job tries from 5:08, every half hour. The sources mostly update later in the morning, so waiting is normal, and early tries that break during the download do not use up the day's three attempts. Each export of the day is signed: only its hash is sent, to FreeTSA first, then Sectigo and DigiCert. A missing signature is asked for again before the next run starts. After each export the job rebuilds the local site. Forecasts of the Track Record count as signed only with a valid signature from before the scheduled tip-off.
- **Consequences.** This extends the earlier low-volume approval of these services (#44) to about ten requests on a normal day with games, more when a service fails. Nothing is published outside this Mac. A run made by hand for a past day is never signed. Old runs are not deleted automatically; an alert comes when disk space runs low.
- **Unchanged:** ADR-0051, the live feed (#803), prop prices (#804), the 2027 trial (#668) and Render (#874).
- **Links:** [runbook](refresh.md#nightly-runner-for-2026-27-865), [#884](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/884)

## ADR-0113 — Show salaries from a pinned, unlicensed GitHub file on the private site (#802)

- **Status.** Accepted by the maintainer, 2026-12-23 ("Yes" to using the public GitHub salary file). **Evidence class:** Documented (the figures), Original (the payroll totals).
- **Context.** The trade and contract page had no salaries. `gabriel1200/site_Data`, which ADR-0089 admits for other files only, keeps `nba_salaries.csv`. Its owner collects it from Spotrac's pages. The repository has no license, and Spotrac has granted none.
- **Decision.** Extend ADR-0089 to this file at commit `e29cd96e…`, pinned by size and SHA-256 (`bil.data.contracts_802`). Private, noncommercial use with attribution on the page and no redistribution. Agents fetch only `raw.githubusercontent.com` and never Spotrac. The page reads it; no rating, forecast or test does.
- **Consequences.** The page starts from real contracts and shows payrolls against the cap, tax and aprons. A player's pay follows them to their team of today; waived money and paid players missing from the night's list stay with the file's team. The figures stop on November 18, 2026. A new copy needs a new pin. **A public site (#874) must leave the file out** unless the rights are cleared.
- **Unchanged:** ADR-0051 and the other files of that repository.
- **Links:** [site guide](site.md#trades-contracts-and-rest-802), [#802](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/802)

## ADR-0114 — Show totals against closing lines and Hoop Impact Bench on the private site (#895)

- **Status.** Accepted, 2026-12-23. The maintainer asked for both comparisons in #895. **Evidence class:** Documented (HIB's published scores), Original (JALEN's scores and the market totals).
- **Context.** ADR-0084 keeps market lines in an evaluation-only store, and no page showed them. HIB publishes a daily test of public player ratings under CC BY 4.0, and its `robots.txt` allows automated access.
- **Decision.**
  - The Track Record shows totals of the closing line over at least 50 finished games. One module on the market allow-list writes them; the site build reads only that file. No single line or price leaves the store.
  - `/research/ratings` shows HIB's table with a JALEN row that this project scores with HIB's rules, marked "not yet an official HIB submission". The row appears only while the same code reproduces HIB's own reference row.
- **Consequences.** Neither result may be used to train, select or tune a model. HIB must be credited wherever the table appears. The lines have no license that covers them, so the rights to the market totals need a check before a public site (#874).
- **Unchanged:** the rest of ADR-0084, ADR-0051 and the bar on using EPM's outputs.
- **Links:** [site guide](site.md#player-ratings-compared-895), [#895](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/895)

## ADR-0115 — Prune old runs after each nightly build, and start it at 8:00 (#907)

- **Status.** Accepted, 2026-12-23. The maintainer asked for both changes. **Evidence class:** Original (operations).
- **Context.** ADR-0112 deleted nothing and started at 5:08. A day adds up to 7 GB of runs, and the sources have never been complete before 7:30.
- **Decision.**
  - After each nightly build the job keeps the last 14 days with a whole build, or 7 while less than 40 GB is free. From older runs it removes only files on a fixed list, which can be made again.
  - Exports, signatures, receipts, settings and logs stay for good. So do each run's inputs, about 17 MB for a night, so that any night can still be replayed.
  - In doubt nothing goes: not the day of a run whose export is missing or changed, nor a folder that the runner did not make. Of the site's old editions, the last one of each day stays.
  - The main build starts at 8:08 New York time. While the source is late the job looks again every half hour. From 14:00 a build that has not finished gets three new tries, whatever happened in the morning.
- **Consequences.** Runs take about 50 to 100 GB. An old refresh can no longer be replayed, but its sealed export stays. Pre-game refreshes are unchanged.
- **Supersedes** the start time and "old runs are not deleted automatically" in ADR-0112.
- **Links:** [runbook](refresh.md#nightly-runner-for-2026-27-865), [#907](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/907)

## ADR-0116 — Score rolling windows on matched games, and show pregame forecasts next to HIB's hindsight rows (#899)

- **Status.** Accepted, 2026-12-23. The maintainer asked for it in #899. **Evidence class:** Documented (HIB's per-game forecasts), Original (JALEN's rows, the windows and the market totals).
- **Context.** Season totals hide recent form. HIB's per-game file allows a margin error for every rating, but it uses realized minutes and a line fitted to the whole season, which no pregame forecast has.
- **Decision.**
  - Windows are 7 days, 30 days and the season, counted back from the last scored game. Every row of a window covers the same games.
  - The closing line appears in a window from 20 games on, and only if the window differs from every other published sample, on either page, in at least 10 games or none. This adds shorter totals to ADR-0114's 50-game season rule. No line of a single game is shown or written outside the store.
  - JALEN's per-game margins are fitted as HIB fits its own, and shown only while the same code reproduces HIB's column for last season's RAPM. BILL's pregame forecast and the closing line are italic reference rows under a note that explains the difference.
- **Consequences.** A 7-day window has around 50 games, so its differences are mostly chance, and the page says so. None of these results may train, select or tune a model. The totals are rounded, but someone who keeps every day's totals could still estimate how the line did on a night with few games. So the rights check before a public site (#874) must cover the windows too.
- **Unchanged:** ADR-0084, ADR-0051 and the rest of ADR-0114.
- **Links:** [site guide](site.md#rolling-windows-899), [#899](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/899)

## ADR-0117 — Keep JALEN v1 after v2's locked test; prefer late lineup news to more rating work (#909, #913, #915, #916)

- **Status.** Accepted, 2026-12-23, by the protocol's rule. **Evidence class:** Original (model), Experimental (result). `retrospective_exposed`.
- **Context.** v2 added learned player signals and a talent-overlap rule to BIL-Joint Context. It was designed on 2018-19 to 2024-25 only. 2025-26 was opened once, after the code, protocol and forecasts were locked.
- **Decision.**
  - v1 (`joint_context`) stays the recommended model. v2 was 0.008 worse in RMSE on 2025-26 [−0.031, +0.045], and the rule asked for zero or lower. 2025-26 may not be used to repair it.
  - v2's code and records stay as research. Nothing live may import them without a new decision.
  - Starting fives are the next lead. A separate tip-off forecast may stand beside the T−30 forecast but never replace it in the track record.
- **Consequences.** The maintainer must approve a live lineup feed, any tip-off job and any change to displayed ratings. A new model candidate needs data that did not choose it, which now means 2026-27 forecasts made in advance.
- **Unchanged:** v1, v10, enrollment, live jobs, ADR-0051 and ADR-0084.
- **Links:** [result](research/jalen-v2.md), [protocol](research/jalen-v2-protocol.md), [diagnosis](research/m14-forensics.md), [tip-off forecasts](research/m14-tipoff.md), [#909](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/909), [#913](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/913), [#915](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/915), [#916](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/916)

## ADR-0118 — Show player ratings 14% closer to zero (#909)

- **Status.** Superseded by ADR-0121. Accepted, 2026-12-23. The maintainer approved smaller displayed ratings. **Evidence class:** Original (method), Experimental (result).
- **Context.** JALEN v1's ratings are too far apart. On HIB's rules with this project's box scores, team margins moved less than the ratings said in each of eight seasons (slopes 0.76 to 0.95). ADR-0117 mentions 0.79; that was JALEN v2's.
- **Decision.**
  - The site multiplies every JALEN rating, its range, its parts and the replacement level by 0.86. That is the slope through zero over 2018-19 to 2025-26 together (season bootstrap 0.82 to 0.90). No 2026-27 result was used.
  - With a scale learned only on earlier seasons, the average team error fell from 1.77 to 1.66 over 2019-20 to 2025-26, and in six of seven seasons.
  - The table on `/research/ratings` scores JALEN as shown.
- **Consequences.** WAR is about 14% smaller. Trades, forecasts, exports and seals do not change. A new rating model needs its own scale.
- **Unchanged:** the model, ADR-0113, ADR-0114 and ADR-0117.
- **Links:** [site guide](site.md#players), [diagnosis](research/m14-forensics.md), [#909](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/909)

## ADR-0119 — Split JALEN's rating into the four factors (#916)

- **Status.** Accepted, 2026-12-24. The maintainer asked for ratings that explain the forecasts, and approved the true four factors. **Evidence class:** Original (method), Experimental (result).
- **Context.** The site explained a rating by box score inputs, plus one part for everything the box score misses. That says what the model read, not what the player changes on the floor.
- **Decision.**
  - `bil.models.four_factors` splits each possession's points into shooting, turnovers, rebounding and free throws, and rates players on each. Fixed sizes and shares make the four add up exactly to the published rating.
  - `bil.live.factors` makes the table for a finished night, in about five minutes. It is separate from the nightly runner. A night without a table only lacks this section.
  - Constants come from 2016-17 to 2024-25. No 2025-26 or 2026-27 result was used.
- **Consequences.** No rating, forecast, export or seal changes. The factors have no range, and part of each is a share of what the four do not explain (standard deviation about 0.4 to 0.5 points per side). For years without shot counts (2011-12, 2013-14 and 2017-18) the factors are filled in from points.
- **Unchanged:** the model, ADR-0117 and ADR-0118.
- **Links:** [results](research/jalen-v4-results.md), [protocol](research/jalen-v4-protocol.md), [#916](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/916)

## ADR-0120 — Keep 7 days of nightly runs (#922)

- **Status.** Accepted, 2026-12-24. The maintainer asked for it. **Evidence class:** Original (operations).
- **Context.** ADR-0115 kept 14 days and estimated 50 to 100 GB. A full game day has about eleven refreshes and takes about 11 GB, so 14 days would take about 150 GB.
- **Decision.** The job keeps the last 7 days with a whole build. Seven was already the setting for a nearly full disk, so there is no second setting now.
- **Consequences.** Runs take up to about 80 GB. A refresh can be replayed for a week instead of two.
- **Unchanged:** what is removed and what stays for good, the checks before anything goes, and the alert below 40 GB.
- **Supersedes** the 14-day and low-disk retention in ADR-0115.
- **Links:** [runbook](refresh.md#nightly-runner-for-2026-27-865), [#922](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/922)

## ADR-0121 — Give offense and defense their own shown scale (#921)

- **Status.** Accepted, 2026-12-24. The maintainer asked for #921 and the new ratings on the site. **Evidence class:** Original (method), Experimental (result).
- **Context.** One scale of 0.86 for both sides hid a difference. Offense ratings were nearly the right size, and defense ratings were too far apart.
- **Decision.**
  - The site shows offense × 0.93 and defense × 0.85. Impact is their sum. These are the slopes of teams' adjusted offense and defense on their players' ratings, 2018-19 to 2025-26. No 2026-27 result was used.
  - Its range comes from both sides' ranges and how the sides move together. Numbers without sides, such as the replacement level, take the average, 0.89.
  - Trades and rest are worked out in the model's own points, where they were tested.
- **Evidence.** With scales learned only on earlier seasons, the average team net error over 2019-20 to 2025-26 fell from 1.68 with one scale to 1.65. Single possessions agree on defense (0.85) and put offense at 1.03. The choice was made after seeing these results.
- **Consequences.** Offensive stars rise by up to about 0.5 and defense hardly moves. Forecasts, trades, exports and seals do not change. A new rating model needs its own scales. Benchmark files and the library of past seasons must be made again.
- **Supersedes** ADR-0118.
- **Links:** [results](research/side-scales-921.md), [site guide](site.md#players), [#921](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/921)

## ADR-0122 — Advice for a Sleeper league from our own projections (#927)

- **Status.** Accepted, 2026-12-24. The maintainer asked for lock-in advice and pickups. **Evidence class:** Original (method), Experimental (result).
- **Decision.**
  - The web server reads the league from Sleeper when the page opens, because locks and scores change by the hour. It is the only page that asks another site.
  - It only reads. The member's key stays on the server and goes to sleeper.com alone. The league and user name live outside this public repository.
  - Lock when a score beats the expected value of the games left. Pickups are ranked by what they add to the best legal lineup after a drop.
- **Evidence.** On 2023-24 to 2025-26 the rule brought 33.29 points per player and week, against 33.14 for locking anything above average and 25.20 for never locking.
- **Consequences.** Site schema 1.14 adds `schedule.json` and offensive rebounds. The nightly runner must run this version, or the server refuses its editions.
- **Links:** [results](research/lock-in-927.md), [site guide](site.md#sleeper-927), [#927](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/927)

## ADR-0123 — Rank players by impact per game (#948)

- **Date:** 2026-12-24
- **Status:** Accepted
- **Decision:** The players page ranks by points per game: the rating per 100 possessions × minutes per game × 2.09 / 100. The rating per 100 keeps its own column, and a control switches the ranking back to it.
- **Why:** A rate puts a 21-minute specialist beside 35-minute stars. Alex Caruso was 6th in impact per 100, 27th per game. The maintainer asked for this view of #921.
- **Limits:** Every other public metric that states a unit offers a rating per 100 possessions, and most show playing time as wins ([comparison](research/impact-units-948.md)). Compare JALEN with them in the "Per 100" column. The model, forecasts, export and API do not change.

## ADR-0124 — Recover quarantined games from official evidence (M15)

- **Date:** 2026-12-24
- **Status:** Accepted under the maintainer's M15 instruction. **Evidence class:** Original.
- **Decision:**
  - `pilot build --recovery` may repair the inputs of a game that failed, from official evidence, and builds it again with the unchanged builder and checks. What the evidence does not decide becomes an unresolved possession or stays quarantined.
  - The event source `v3r5` fills gaps in V3's text for a season without V2 and liveData. It replaces `v3r4` for new 2026-27 builds once the maintainer approves the live change.
  - The builds `issue-935-recovery-v1` of 1997-98 to 2001-02, 2003-04, 2011-12, 2013-14 and 2017-18, and the existing 2025-26 build `issue-166-silver-v1`, meet the hard limits of ADR-0022. 1996-97 and 2002-03 miss on playoff games only.
- **Why:** 2017-18 rose from 85.5% to 99.4% of regular-season games, and 2026-27 from 86.3% to 97.8%, without changing a check. Lineups agree with the NBA's rotation feed within 5.1 seconds per player in every recovered season.
- **Limits:** 2017-18 is close to the limit, at 0.096% unresolved. This makes seasons eligible and adds none to a training set. ADR-0068 and every frozen model keep their inputs.
- **Links:** [results and method](research/possession-recovery-m15.md), [#933](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/933), [#935](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/935), [#942](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/942)

## ADR-0125 — A second feature store with the recovered seasons (#942)

- **Date:** 2026-12-24
- **Status:** Accepted under the maintainer's M15 instruction. **Evidence class:** Original.
- **Decision:** `features-v2-2` holds 23 seasons: the four recovered ones, the ten whose shot model learns from them, built again, and links for the other nine. New work should use it. `features-v2-1-audited` stays as it is for the frozen models. The website's four factors read `possession-counts-v1` for the seasons that `xpm-possessions-v3` lacks, and only if it was made from the rating panel's own build.
- **Why:** The shot model improves in seven of nine comparable seasons, most in 2018-19 (Brier 0.2308 to 0.2276).
- **Limits:** No rating or forecast model was trained again. Using the new store in a model needs its own protocol.
- **Links:** [results](research/recovered-features-942.md), [#942](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/942)

## ADR-0126 — One split store for 31 seasons (#943)

- **Date:** 2026-12-24
- **Status:** Accepted under the maintainer's M15 instruction. **Evidence class:** Original.
- **Decision:** `stint-split-history-v1` holds the split ledgers and free-throw-aware weights of 1996-97 to 2026-27. The eleven recovered seasons come from their ADR-0124 builds. `stint-split-v1-reviewed` stays as it is for the frozen models.
- **Why:** The splits had a seam at 2004-05 and four gaps after it. The new store has one schema, and its possessions and points equal each season's build.
- **Limits:** This makes no season eligible for training. 1996-97 to 2002-03 stay under ADR-0045 and ADR-0068.
- **Links:** [checks](research/stint-split-history-943.md), [#943](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/943)

## ADR-0127 — What the GitHub mirrors add to the data layer (#936)

- **Date:** 2026-12-24
- **Status:** Accepted under the maintainer's M15 instruction. **Evidence class:** Documented and Experimental.
- **Decision:**
  - `matchups-v2-reviewed` and the `nba_stats_game_matchups` release stay the only matchup source. `boxscoredefensivev2` is not used.
  - Assignment difficulty is not added to a rating or to v10.
  - `dashboard_history` reads the mirror's daily commits as dated copies of the season dashboards and as single-game hustle and tracking for 2026-27.
  - The weekly #483 captures stay as the second copy until a full season of that history is stored. The shot report joins their list once the maintainer approves the live update.
- **Why:** The defensive files are the matchups added up. On held-out 2025-26, assignment difficulty changed v10's RMSE by 0.000 [−0.002, +0.002]. Single-game passes and touches rebuilt from the dashboards equal the NBA's in 99% of rows.
- **Limits:** The history starts on September 30, 2026. No forecasting model is fitted or chosen on 2026-27; the audit's two small regressions only describe the shot report.
- **Links:** [audit](research/mirror-tables-936.md), [protocol](research/assignment-difficulty-936-protocol.md), [#936](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/936), [#946](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/946)

## ADR-0128 — One injury ledger, and absence reasons in minutes models (#937)

- **Date:** 2026-12-24
- **Status:** Accepted under the maintainer's M15 instruction. **Evidence class:** Original (ledger), Experimental (minutes).
- **Decision:**
  - `injury-unified-v1` is the pregame injury history of 2018-19 to 2025-26. A team that had not submitted its report is a submission state, not a player without an id.
  - New minutes models should use the reasons of a player's earlier absences. ADR-0094's severity tiers are not a model input, and availability stays inside the one minutes model.
  - No v10 margin input changes.
- **Why:** Reasons lowered the error of projected minutes at both cutoffs and in both periods. Severity and the split into two models failed the same rules, and no arm improved margins.
- **Limits:** Retrospective evidence. #170 and every sealed or enrolled forecast keep their inputs.
- **Links:** [results](research/absence-reasons-937.md), [#937](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/937)

## ADR-0129 — Preseason games set opening-night minutes (#938)

- **Date:** 2026-12-24
- **Status:** Accepted under the maintainer's M15 instruction. **Evidence class:** Experimental.
- **Decision:** For a team's first game, projected minutes come from `preseason_938.opening_night`, which reads only preseason games dated before the day of the forecast. From the second game on, #835's minutes are better and stay. Without that season's preseason box scores the older minutes are used.
- **Why:** Misplaced minutes on opening night fell from 80 to 46 per team in 2018-19 and 2020-21 to 2022-23, and from 72 to 44 in 2023-24 to 2025-26. Player stat lines over the first five games improved by 1.4% and 0.8%.
- **Limits:** Retrospective evidence. Switching after the first game was read off the results. Preseason box scores of 2019-20 and 2026-27 are missing from every admitted source, and those before 2005-06 hold no usable minutes. First live use is October 2027.
- **Links:** [results](research/preseason-minutes-938.md), [protocol](research/preseason-minutes-938-protocol.md), [#938](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/938)

## ADR-0130 — ESPN's plays feed the in-game forecasts, and per-game WPA is exported (#940)

- **Date:** 2026-12-24
- **Status:** Accepted under the maintainer's M15 instruction, which reopens ADR-0110's "connect no feed". Running the collector stays the maintainer's step. **Evidence class:** Experimental.
- **Decision:**
  - `bil.data.live_pbp` reads ESPN's public game summary, which ADR-0051 admits for user-run jobs, turns it into the league's live format and updates the forecasts. The league's own file is an option for when it answers.
  - It asks once per game every 15 seconds or, on busy nights, a little less often, one request at a time, and pauses for ten minutes after a refusal.
  - ESPN's plays are used for the live page only. No rating, forecast or table is built from them.
  - The nightly export gains `game_credit`: points and win probability added per player and game. Refreshes do not repeat it.
- **Why:** The league's host answered 403. On 120 games ESPN's plays give the same final score in 118, the same team fouls everywhere and the same margin 99.5% of the time.
- **Limits:** Delay and corrections during real games are not measured. The export starts once the maintainer updates the live runner's version.
- **Links:** [check](research/m13-inplay.md), [guide](site.md), [#940](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/940), [#803](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/803)

## ADR-0131 — Older college lines, EuroLeague lines and a pick ledger are kept as data, with no model change (#939)

- **Date:** 2026-12-25
- **Status:** Accepted under the maintainer's M15 instruction. **Evidence class:** Original links, Experimental tests.
- **Decision:**
  - `college-links-939-v1` links players to college lines by full name and college, which must both be equal. It adds to `pre-nba-674` and does not replace it. It also holds the 24 Combine rows that belong to an NBA player.
  - `euroleague-939-v1` counts EuroLeague plays from an MIT-licensed copy. A game counts only if its points agree with the league's running score.
  - `draft-picks-939-v1` says which first-round picks had left their team, from Wikipedia (CC BY-SA 4.0).
  - v10 and the rookie priors do not change.
- **Why:** No sign was found that owning the pick matters beyond being out of the race. New college lines do not improve rookie forecasts, and EuroLeague lines do so only within their uncertainty.
- **Limits:** Pick protections and the 2027 draft are not covered. EuroLeague links rest on names. Other foreign leagues have no licensed copy.
- **Links:** [picks](research/pick-incentive-939.md), [rookies](research/rookie-lines-939.md), [#939](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/939)

## ADR-0132 — The live season uses the recovery build (#933)

- **Date:** 2026-12-25
- **Status:** Accepted, with the maintainer's approval of the live change. **Evidence class:** Original.
- **Decision:** Each night the live runner fetches four endpoints of this season from the SportsDataverse mirror (`bil.data.season_evidence`, GitHub only) and builds 2026-27 with `v3r5` and `--recovery` (ADR-0124). If the fetch fails or takes over five minutes, the evidence of the night before serves again. Without either, the build is `v3r4`, as before. A set of tables counts only if every file matches its manifest and all come from one commit. `steps/season.json` says which set was used, with its hashes, and a replay uses exactly that. Pruning keeps it.
- **Why:** On the download of December 25, 442 of 452 regular-season games are accepted, against 390. No game that was accepted before is lost, and all accounting checks pass.
- **Limits:** The models are the same and get more games of this season. Whether forecasts improve was not measured, and 2026-27 results choose nothing. Some possessions at the end of a period are numbered anew, so the first night needs `--accept-lost-rows`. The build keeps the folder name `issue-861-v3r4`, which earlier nights use as a path.
- **Links:** [#933](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/933), [method](research/possession-recovery-m15.md)

## ADR-0133 — Two unlicensed copies for private use (#938, #939)

- **Date:** 2026-12-25
- **Status:** Accepted by the maintainer, as ADR-0089 asks for each such repository. **Evidence class:** Original (table), Experimental (test).
- **Decision:** These copies may be read on this machine for private research. Neither they nor tables made from them are committed, published, shown on the site or put in its bundle.
  - `AmeyaMprojects/nba-predictor`: preseason box scores of 2019-20 and 2026-27, and October 2022 for comparison. `bil.data.preseason_gap_938` makes `preseason-gap-938-v1`.
  - `JaseZiv/nblr_data`: box scores of Australia's NBL, 2015-16 to 2026-27 (`data/raw/nbl-unlicensed-939`). No table is made yet.
- **Why:** 2019-20 confirms the opening-night minutes of ADR-0129: 44.1 misplaced minutes per team against v10's 79.2. The Australian points add up in every line that has them, but only 30 players have such games before an NBA debut, too few for a fair test.
- **Limits:** Nothing else in either repository is approved. The first also holds predictions, betting odds and injury reports, which are not read.
- **Links:** [preseason](research/preseason-minutes-938.md), [#938](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/938), [#939](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/939)

## ADR-0134 — Install the tip-off job, without a browser's name (#932)

- **Date:** 2026-12-25
- **Status:** Accepted. The maintainer approved installing the job. The rules on how it asks are the implementer's. **Evidence class:** Experimental.
- **Decision:** `scripts/tipoff_job.py` runs every five minutes on the live runner's code. It asks cdn.nba.com for box scores of games that tip within the hour (ADR-0051), forecasts a game again once both fives are announced, and has each receipt's hash signed before tip. The T−30 forecast stays the official one.
- **How it asks:** It names itself as automated and sends no referrer. After refusals it slows down and then stops. The shared client of the other jobs sends a browser's name. cdn.nba.com refused an honest client in November, so a disguise here would bypass an access control, which ADR-0051 rules out.
- **Limits:** The host may refuse, and then there are no tip-off forecasts from this source. That the file names starters before tip is still **Inferred**.
- **Links:** [tip-off forecasts](research/m14-tipoff.md), [#932](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/932), [#915](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/915)

## ADR-0135 — Per-game hustle comes from the GitHub mirror (#946)

- **Date:** 2026-12-25
- **Status:** Accepted under the maintainer's M15 instruction. **Evidence class:** Documented; zeros for missing rows are Inferred.
- **Decision:**
  - `boxscore-tracking-672/mirror-v3` adds the hustle box scores of `hoopR-nba-stats-raw` (CC-BY-4.0, commit `b45c20fc`) to the per-game tracking table. `mirror-v2` stays as it is for the models that pin it.
  - A player who played but has no hustle row gets zeros and the mark `hus_no_row`. This is a flagged assumption, not a fact of the source: hardly any of them had a steal or a block. Set them to null where that matters.
  - A category that is 0 for both teams of a game is null, except loose balls and box outs after 2018-19, which can truly be 0.
- **Why:** It replaces the maintainer capture as the source for these games, and needs no request to an NBA host.
- **Limits:** Retrospective tier. What the NBA counts as a contest, a loose ball or a box out changed over the years.
- **Links:** [record](research/boxscore-tracking-hustle-capture.md#7-hustle-from-the-same-mirror-2026-12-25), [#946](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/946), ADR-0090

## ADR-0136 — Shot-clock splits are worked out from play-by-play (#946)

- **Date:** 2026-12-25
- **Status:** Accepted under the maintainer's M15 instruction. **Evidence class:** Inferred, checked against Documented values.
- **Decision:** `shot-clock-946-v1` holds an estimated shot clock for every field goal attempt since 2013-14 and each player's splits in the NBA's ranges. It is always called an estimate. If the NBA's own splits are captured (#944), they replace it for season totals.
- **Why:** No permitted copy has the splits. In games of 2026-27 that did not set its delays, 78% of the shots with a running clock fall in the true range and the average error is 0.1 seconds.
- **Limits:** The start delays come from one season, and single shots of earlier seasons cannot be checked. Touch time stays missing.
- **Links:** [record](research/shot-clock-946.md), [#946](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/946)

## ADR-0137 — Quarter-hour injury reports get their own job and store (#932)

- **Date:** 2026-12-25
- **Status:** Accepted. The maintainer approved installing it on 2026-12-25. **Evidence class:** Documented.
- **Decision:** `scripts/injury_quarters.py` saves the reports of :15, :30 and :45. Its store is on the internal disk: macOS does not let a new job of the system's Python write to the external one. The hourly job (#55) keeps running as it is.
- **Why a second job:** `availability-170-daily` reads every folder of the hourly store, so adding reports there would change its forecasts in mid-season. A model may use the new store only after its own test.
- **How it asks:** the same host as the hourly job, normally three more requests an hour, under a name that says it is automated. After a missed start it also asks for the reports of the last two hours. Any answer but the report or a 404 ends the run; after three of those it stops for the day.
- **Timing:** all 380 hourly reports saved from 2026-11-28 to 12-25 had the expected publication time and were fetched 5:02 to 5:52 minutes after the hour. This job starts with the same five-minute delay. How soon the quarter-hour reports appear is not known yet.
- **Links:** [operations](operations.md), [#932](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/932), [#55](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/55)

## ADR-0138 — Starting fives come from the NBA's daily lineups file (#932)

- **Date:** 2026-12-25
- **Status:** Accepted. The maintainer approved this source, asked under an honest name, and decided that the older jobs keep the browser name of the shared client. Amends ADR-0134. **Evidence class:** Documented for the file; when lineups are confirmed is Inferred from one day.
- **Decision:** the tip-off job reads `stats.nba.com/js/data/leaders/00_daily_lineups_YYYYMMDD.json` instead of box scores on cdn.nba.com, which refused it. It uses only teams whose every player is "Confirmed", and keeps each game's inactive players. "Expected" lineups are never used.
- **How it asks:** one request every five minutes, only while a game tips within the hour, and as an automated program. The rules on refusals of ADR-0134 stay.
- **Seen on the first try (15:16 Eastern):** the file answered. Of two games under way, one had its lineups stamped 14:02, 28 minutes before its 14:30 tip. The other's stamp was later than its tip. Three later games had only "Expected" fives.
- **Not yet:** the forecast ignores the inactive list, beyond what the fives imply. Using it changes the live runner's code and needs its own test.
- **Links:** [tip-off forecasts](research/m14-tipoff.md), [#932](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/932)

## ADR-0139 — Relax overly strict collector lockouts and default MCP payroll withholding (#891, #932, #944)

- **Date:** 2026-12-26
- **Status:** Accepted by the maintainer. Amends ADR-0134, ADR-0137, and ADR-0138. **Evidence class:** Original (operations).
- **Context.** Four self-imposed guardrails added on 2026-12-23 to 2026-12-25 were stricter than the repository's existing collectors, RFC 9309, and local web API parity: a bespoke non-shared UA and 3-day permanent kill-switch in `scripts/tipoff_job.py`, a 3-per-day lockout and 24-hour unparseable `Retry-After` fallback in `scripts/injury_quarters.py`, blocking `nba_paths_944.py` on 401/403 `robots.txt` or two endpoint 403s, and withholding `simulate_trade` payrolls by default in `web/mcp_server.py`.
- **Decision.**
  - `scripts/tipoff_job.py` uses `bil.data.local_capture.PoliteClient` with the repository's shared headers (`default_headers_for`) and removes the `Door` / `answers-stats.json` daily and multi-day permanent lockouts.
  - `scripts/injury_quarters.py` uses the `#55` collector user agent (`basketball-intelligence-lab/1.0 (private noncommercial research; maintainer-run)`), allows same-host HTTPS redirects, treats 5xx as transient errors, honors `Retry-After` (5-minute fallback if unparseable), and removes the 3-per-day lockout.
  - `src/bil/data/nba_paths_944.py` follows RFC 9309 for 4xx `robots.txt` responses (401/403/404/410 = no disallow rules by default; explicit 200 `Disallow:` rules still enforced), halts a host on HTTP 429, and records 401/403 endpoint responses across the matrix without aborting remaining endpoints.
  - `web/mcp_server.py` shares payrolls in `simulate_trade` by default (with the ADR-0113 private-use notice); setting `BILL_SHARE_PAYROLLS=0` withholds them.
- **Unchanged:** ADR-0051 allow-lists and polite spacing, pre-tip RFC 3161 signing, confirmed-only lineup checks, PDF completeness checks, and explicit `robots.txt` disallow enforcement.

## ADR-0140 — Amend M12 v2 live burn-in start date to 2026-12-21 (#934, #704, #668)

- **Date:** 2026-12-26
- **Status:** Accepted by the maintainer. Amends ADR-0080 / #704 (burn-in start date only). **Evidence class:** Original (operations).
- **Context.** A partial `uv sync` in the main checkout broke the `.venv` used by `availability-170-daily` from 2026-12-16 through 2026-12-20, preventing on-time sealing during those five days. As a result, the original Dec 16–30 burn-in window failed its >=95% gate (86/114 ceiling).
- **Decision.**
  - Amend `burnin_start` in `scripts/m12_enroll_freeze.sh` and the active runbook in `docs/research/m12-live-burnin-issue-704.md` from `2026-12-16` to `2026-12-21` (amended gate window: `2026-12-21..2026-12-30`).
  - **Retrospective selection disclosure:** `2026-12-21` was chosen after the Dec 16–20 outage and after the Dec 21–25 burn-in summary (33/33 = 100.0%) had already been observed.
  - **Preservation of failed window:** The original Dec 16–30 window failed, and its missed days and records are preserved untouched in the burn-in store and feasibility artifacts (`m12_burnin_feasibility.py` remains on the original Dec 16–30 window as a historical record).
  - **Scope limit:** This amendment changes the burn-in gate start date only and does **not** itself authorize M12 v2 enrollment. Enrollment still requires the maintainer-run Dec 31 freeze sequence (`burnin` >=95% over Dec 21–30, `repin`, `check-denominator`, `freeze`, and `verify`).
- **Links:** [#934](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/934), [#704](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/704), [#668](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/668), [M12 live burn-in](research/m12-live-burnin-issue-704.md)

## ADR-0141 — Native macOS Foundation.URLSession transport for maintainer-authorized NBA captures (#944, #945)

- **Date:** 2026-12-26
- **Status:** Accepted by the maintainer on 2026-12-26 ([confirmation](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/944#issuecomment-8111472515)). Amends ADR-0051 / ADR-0139 transport tooling and records a one-time execution exception to ADR-0051. **Evidence class:** Original (operations).
- **Context.** Maintainer-authorized diagnostics under #944 (`data/raw/nba-paths-944-2026-12-26-v2/report.json`) established that macOS `/usr/bin/curl` (LibreSSL 3.3.6 / SecureTransport) and Python `urllib`/`requests` (OpenSSL 3.5) time out on `stats.nba.com/stats/*` and receive HTTP 403 on `cdn.nba.com/static/json/liveData/*` over both HTTP/2 and HTTP/1.1. In contrast, Apple's standard built-in macOS `Foundation.URLSession` (Network.framework, ephemeral configuration, no cookies, no VPN/proxy, no TLS spoofing or CAPTCHA bypass) receives HTTP 200 in 70–210 ms across all nine diagnostic data endpoints (`data/raw/nba-paths-944-urlsession-2026-12-26/report.json`).
- **Decision.**
  - Add `src/bil/data/macos_urlsession.py`, a thin wrapper over Apple's built-in `Foundation.URLSession` (compiled once via `/usr/bin/swiftc`), enforcing ADR-0051 HTTPS host allow-lists on initial URLs and every redirect hop (`follow_redirects=False` on data endpoints; `https_only=True` with `www.nba.com` permitted only for `robots.txt` redirects).
  - Expose `--transport urlsession` on `bil.data.nba_paths_944` (default remains `curl`) and `--transport {urllib,urlsession,auto}` on `scripts/capture_era1_nba_stats.py` (default remains `urllib`, with `manifest.json` recording `transport` and `body_encoding`).
  - **One-time ADR-0051 execution exception & disclosures:** Under explicit maintainer session instructions on 2026-12-26, the agent executed both the #944 `URLSession` diagnostic matrix (`03:45 UTC`) and the 50-season Era-1 `LeagueGameLog` capture (`1946-47`–`1995-96`, 200 single-threaded requests into `data/raw/local-captures/era1-nba-stats-1946-1996-v1`) locally on the maintainer's Mac mini. That Era-1 capture used `--interval-seconds 1.25` (below the script's 2.0 s default and #944's 2–3 s diagnostic guidance; 0 rate-limit/429 responses occurred). Future agent-run NBA captures remain prohibited under ADR-0051 unless explicitly authorized again.
  - **Client-switch disclosure:** Adopting `Foundation.URLSession` switches from `curl`/Python OpenSSL after HTTP 403 / timeout refusals; it uses Apple's genuine built-in OS client rather than anti-bot spoofing, explicitly accepted by the maintainer on 2026-12-26 ([confirmation](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/944#issuecomment-8111472515)).
- **Unchanged:** ADR-0051 private noncommercial research scope, zero redistribution, no Basketball-Reference scraping, no CAPTCHA/paywall bypass, single-threaded spacing, and `robots.txt` RFC 9309 enforcement.
- **Amendment (2026-12-26, PR #993):** Maintainer explicitly authorized extending `Foundation.URLSession` via `local_capture.urlsession_fetcher` (allowing in-allowlist HTTPS redirects matching `urllib_fetch`) into `synergy_ptshot`, `pre_nba_priors`, `boxscore_tracking`, `live_pbp`, and `preseason_nba_stats_938`, and executing the one-time 2026-12-26 captures of Preseason (`#938`), G League (`#674`), and PtShot (`#673`/`#946`) at 1.5 s single-threaded spacing on the maintainer's Mac mini.
- **Amendment (2026-12-27):** Maintainer explicitly authorized adding `src/bil/data/nba_enrich_capture.py` and executing a one-time polite (`2.0 s` single-threaded spacing, strictly `season_end <= 2026`, zero `2026-27` data) capture of `playerindex`, `drafthistory`, `draftcombinestats`, `leaguedashptdefend`, `leaguedashplayershotlocations`, `leaguedashteamshotlocations`, `leaguedashplayerclutch`, `leaguedashptstats` (692/692 OK into `data/raw/nba-enrich-v1` -> `data/processed/nba-enrich-v2/`, superseding `v1` which carried `to_year`), and Playoffs `leaguedashplayerptshot` (`2015-16`–`2025-26`, 209/209 populated splits into `data/raw/ptshot-673` -> `data/processed/synergy-ptshot-673/v2/`) locally on the maintainer's Mac mini via `Foundation.URLSession`.
- **Links:** [#944](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/944), [#945](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/945), PR #992, PR #993

## ADR-0142 — APEX daily multi-source model package and 2024–26 locked evaluation (M16)

- **Date:** 2026-12-27
- **Status:** Accepted (research package). Does not replace live `JALEN v1` or alter frozen `PULSE` pipelines. **Evidence class:** Original model, Experimental result (`retrospective_exposed`, `prospective_claim: false`).
- **Context.** Following completion of the 30-season Gold FT-aware PBP corpus (`1996-97`–`2025-26`), the 50-season Era-1 box archive (`1946-47`–`1995-96`), `nba-enrich-v2`, and Playoffs `synergy-ptshot-673/v2`, the maintainer authorized developing a next-generation, player-decomposable, Four-Factor/matchup-explanatory basketball model with Astra 6.3 (`codex/gpt-6.3-astra`) under strict zero-`2026-27`-row and zero-market-line rules.
- **Decision.**
  - Add the standalone, market-free core library `src/bil/models/apex/` (frozen at `a6063061` prior to Stage 3; H2 design-matrix priors, H4 ridge penalties, and Track B LightGBM settings live in the five local Stage 3 pipeline scripts matching pre-freeze DEV, while `stage33`'s H4 online recursions were re-implemented after `a6063061` with different constants prior to holdout scoring so H4/combined Totals are not pre-registered — all five script SHA-256 hashes are recorded in `docs/research/apex-m16.md`) implementing: (1) predetermined `FOUR_FACTOR_RULES` (eliminating `four_factors.py`'s 2024–25 fitted constants), (2) mutually exclusive `step_state_clock()` (eliminating offseason double-drift), (3) `MAX_SEASON_END = 2026` helpers in `config.py` (enforced in `history.py` and the Stage 3.1–3.3 runners; `ratings.py` and `head.py` do not enforce the ceiling internally), (4) physics-anchored Four-Factor + 9 diagonal Offense × Defense bilinear matchup regression (`fit_h2_head`, retaining six regularized `#974`-style pressure terms while excluding the standalone post-hoc `#974` correction) with exact `< 1e-13` closing 50/50 Shapley player attribution, (5) `50/50` RS Two-Arm combination (`APEX Daily H2 + JALEN v2`) and `75/25` Totals combination (`H4 Physics + H2 Total`), and (6) an 80-season `1946–2026` historical player-impact bridge (`historical_1946_2026.parquet`, `37,476` player-seasons).
  - Restrict primary pregame evaluation to `T-30` (`min_t30`, timestamped `published_at <= tip_utc - 30 min` official injury PDFs, with `17` holdout games falling back to injury-free `rotation_2026`: `11` games with null team IDs in `stats-mirror-936-v3/game.parquet` [`6` NBA Cup RS (`4` matched) + all `5` `2026` Finals games] and `6` `2024-25` Playoff games absent from `stats-mirror-936-v3/game.parquet`), and classify `T-0` (`min_t0_fives`) strictly as a secondary retrospective starter-oracle diagnostic.
  - Record one-shot `2024–26` pooled RS results (`n = 2,450`, `retrospective_exposed`, `prospective_claim: false` — both arms inherit upstream exposure: Arm 1 uses `jalen_v2.signals` and 51 `role_982` features whose design/selection cited `2024-25`–`2026-27` repo results, standalone post-hoc `#974` exclusion cited a `2026-27` reversal while H2 retains six regularized `#974`-style pressure terms, and Arm 2 `JALEN v2` used `2024-25` in design and previously opened `2025-26`): APEX Ensemble 50/50 T-30 `13.62189` RMSE (`−0.09500 [−0.1823, −0.0102]` vs. Vegas Close `13.71689`, `−0.06957 [−0.1139, −0.0232]` vs. JALEN v1 `13.69146`, `−0.05800 [−0.0908, −0.0249]` vs. JALEN v2 `13.67989`; Win LL `0.57126` vs. Close `0.57578` and JALEN v2 `0.57343` [`−0.00217, CI −0.00380 to −0.00049`]; `53.70%` ATS all / `56.70%` ≥2 / `58.04%` ≥3) and APEX Standalone H2 T-30 `13.61628` RMSE (`−0.10062 [−0.1939, −0.0096]` vs. Vegas Close, `−0.07519 [−0.1454, −0.0016]` vs. JALEN v1), with gains concentrated in `2024-25` while `2025-26` single-season CIs span zero. Playoffs (`+0.309` vs. Close across 30 series) and Totals (`+0.320` RS; `19.0791` Playoffs, where omitting the `rotation_2026` fallback across all `17` missing-minutes games contaminated subsequent weekly `H4` refits) remain open improvements.
- **Unchanged:** Live `JALEN v1`, all 72 `pulse-freeze-v2.json` pinned files, daily operational jobs, and zero `2026-27` data rows ingested (any truly unexposed `2026-27` test must cover only future games played after a fresh freeze).
- **Links:** [APEX research report](research/apex-m16.md), [locked results JSON](research/apex-m16-results.json)

## ADR-0143 — APEX M16 v2 hardening (Issue #996) and maintainer-authorized 2026–27 comparison

- **Date:** 2026-12-27
- **Status:** Accepted (research package & benchmark; recorded by agent following the maintainer's 2026-12-27 in-session request to tackle remaining issues and compare all models and Vegas on `2026-27`). Does not replace live `JALEN v1` or alter frozen `PULSE` pipelines. **Evidence class:** Original model, Experimental result (`retrospective_exposed`, `prospective_claim: false`).
- **Context.** Following PR #995 (`ADR-0142`), the maintainer directed tackling the follow-ups in Issue #996 and comparing all internal models against Vegas on `2026-27`.
- **Decision.**
  - Harden `src/bil/models/apex/` (`apex-m16-v2`; pre-evaluation library commit `969e9353`, with local runner scripts `stage41a`–`stage44` authored outside the repo afterward and post-review guard hardening in `config.py`/`totals.py` preserving identical H2/H4 math on valid inputs): (1) add tracked `src/bil/models/apex/totals.py` (`build_h4_totals_features`, `H4RecursionConfig`, `H4_PENALTIES`) restoring DEV-checked (`<= 2023-24`) opponent-adjusted Kalman recursions with conservative fixed `env_halflife_games=90.0` (not a global DEV grid optimum; post-hoc DEV sweep confirmed lower RMSE at `hl=60/45/30`, kept frozen without retuning) and loud validation rejecting missing/non-finite inputs, single- or two-team zero-filled player rates, and missing coach IDs (unless `allow_missing_coaches=True`); (2) enforce `require_admissible_season`/`require_admissible_game_id` (covering `001`–`006` game-ID prefixes) internally across `head.py`, `ratings.py`, `totals.py`, and `history.py` with default ceiling `MAX_SEASON_END = 2026` and explicit opt-in `allow_authorized_2027=True` (always rejecting `>= 2028`); (3) expand `tests/test_apex.py` to cover `PriorStage`, `fast_block`, `extract_snapshot`, strict `atol=0.0` H4 causality, missing-rate/coach-ID guards, and internal season guards; (4) reject causal within-series Playoff residual/deficit adjustments on DEV (`2018–24`, `n = 585`, `corr = −0.049` / `+0.005`, recorded in `dev_item5_ablation.json`).
  - Fix pipeline defects from Issue #996 while keeping Issue #996 open for remaining items: recover `17/17` missing `2024–26` games via `game-context-v3-release` (`0` missing `minutes_v2` games across `2017–2027`, distinguishing `100% minutes_v2` coverage from actual T-30 report submission rates: `99.5%` `2024–26` RS, `270/338` = `79.9%` `2024–26` Playoffs with `6/11` recovered Playoff games having single-team reports, and `911/930` = `98.0%` `2026–27` RS), and eliminate the same-day `logs` union in `skeleton_2027`. **Known pipeline regression disclosed without re-running `2026-27`:** `game-context-v3-release` had null `head_coach_id` on all `37,074` rows (`coach_pace` = `0.0` throughout Phase 4; in-memory `v4` coach restoration shifts `2024–26` RMSE by `<= +0.002` pts). Restoring `v4` coaches in the runner and building a second Playoff-capable arm for Playoff multi-arm ensembling (`JALEN v1/v2/v3`, `BIL-Joint`, and `v10` emit `0` Playoff forecasts) remain open on Issue #996.
  - Record re-verified `2024–26` RS results (`n = 2,450`; gains concentrated in `2024-25` while `2025-26` single-season CIs span zero and Standalone H2 trails `JALEN v1` by `+0.0401` in `2025-26`): `APEX + JALEN v2` `13.6353` (`−0.0816 [−0.164, −0.003]` vs. Close `13.7169`, `−0.0562 [−0.101, −0.010]` vs. `JALEN v1` `13.6915`), `APEX + JALEN v1` `13.6357`, `APEX H2` `13.6371` (pooled CIs now span zero), RS Totals `18.1984`, Playoff Totals `17.4535` (vs. Close `17.5811`, driven by fixing the 17-game zero-fill contamination).
  - Record `2026–27` comparison (`retrospective_exposed`, `prospective_claim: false`): on `n = 459` (`2026-10-20`–`2026-12-26`), Vegas Close (`14.1504` RMSE / `0.6067` LL) led all models; `APEX + JALEN v1` (`14.2496` / `0.6131`; `+0.0992 [−0.100, +0.303]` vs. Close) and `APEX H2` (`14.2566` / `0.6142`) led all internal models on Margin RMSE (`BIL-Joint` `14.2878`, `JALEN v1` `14.2921`, `v10` `14.3429`) and beat Vegas Open on RMSE (`14.3239`; `APEX H2` Win LL `0.6142` trailed Open `0.6139`, and `BIL-Joint` had slightly lower MAE `11.0788` vs. `11.0815`). On the `n = 451` matched `v1/v2/v3` universe (`2026-10-20`–`2026-12-23`), Vegas Close `14.0284` < `APEX + JALEN v1` `14.1235` < `APEX H2` `14.1240` < `APEX + JALEN v2` `14.1341` < `BIL-Joint` `14.1686` < `JALEN v1` `14.1731` < `JALEN v2` `14.1947` < Vegas Open `14.2123` < `v10` `14.2141` < `JALEN v3` `14.2177`. On `2026–27` Totals (`n = 459`), `APEX Totals` (`18.0067`) beat `M12 Totals full` (`18.2007`, `−0.194`) and significantly beat Vegas Open (`18.4671`, `−0.4604 [−0.731, −0.208]`), trailing Vegas Close (`17.8415`) by `+0.1652 [−0.116, +0.408]`.
- **Unchanged:** Live `JALEN v1`, all 72 `pulse-freeze-v2.json` pinned files, and daily operational jobs.
- **Erratum (2026-12-27):** `refresh-20261227T030806Z/team_game_logs.parquet` held 9 non-final rows (Dec 23 `0022600432` partial box `82–93` vs. `96–104`, plus 8 Dec 26 stand-in games `0022600438`–`0022600445`, 3 of which entered `n = 459`/`460`). Re-scoring the identical `v2` forecasts against real finals from `nightly-20261227T153806Z` preserves all qualitative findings (`n = 459` Margins: Close `14.1161` < `APEX + JALEN v1` `14.2271` < `APEX H2` `14.2293` < `BIL-Joint` `14.2687` < `JALEN v1` `14.2746` < Open `14.2850` < `v10` `14.3260`; `n = 459` Totals: Close `17.6939` < `APEX v2 Totals` `17.8550` < `M12 full` `18.0372` < Open `18.3201`; `n = 460` Totals: Close `17.6858`, `APEX v2` `17.8507`). Historical `2019–26` numbers are unaffected.
- **Links:** [#996](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/996), [APEX v2 & 2026-27 report](research/apex-m16-v2-2026-27.md), [results JSON](research/apex-m16-v2-results.json)

## ADR-0144 — APEX M16 v3 tracked downstream runner, live T-0 tipoff rescoring, Totals/Playoffs study, and 2027 prospective pre-registration

- **Date:** 2026-12-27
- **Status:** Accepted (research package, tracked downstream runner, and prospective pre-registration protocol; recorded by agent following the maintainer's 2026-12-27 in-session approval). Does not replace live `JALEN v1`, alter `pulse-freeze-v2.json` (72/72 hashes), or modify frozen M12 v2 pre-registration files. Keeps Issue #996 open (`Relates to #996`) for upstream `stage41a` `minutes_v2` `v4`-coach rebuild and tracking upstream daily builders. **Evidence class:** Original model & protocol, Experimental result (`retrospective_exposed` through `2026-12-26`; unexposed prospective regular-season protocol registered for `2027-01-01`–`2027-04-11`).
- **Context.** Following PR #997 (`ADR-0143`), `head_coach_id` restoration, DEV RS Totals drift calibration, and Playoff multi-arm ensembling remained open on Issue #996, and the maintainer approved wiring a tracked APEX runner with live T-0 confirmed lineups and pre-registering a prospective `2027-01-01`–`2027-04-11` regular-season evaluation alongside M12 v2.
- **Decision.**
  - **Stand-in slate protection (`runner.read_live_slate`), H4 `v4` coach restoration, and `env_halflife_games = 30.0`:** Parse `live_refresh_dir/season/extension.json` (`slate.games`) so unplayed stand-in games are flagged `is_standin = True`, have copied outcomes nulled before rolling features/counters, and are excluded from box logs, H2 training, and H4 updates. Restore `head_coach_id` from `game-context-v4-coach-two-column-r3` coalesced with post-Dec-8 live context and strictly causal per-team forward-carry (`98.91%` directly observed across `2016–27`, `100.0%` after forward-carry with `318` forward-carried team-games explicitly reported in `manifest.json`; mid-season post-Dec-8 coach changes remain uncaptured until live context populates `head_coach_id`, and upstream `minutes_v2_2027.parquet` from `stage41a` still carries null coaches, deferred on #996). Tighten `totals.py` coach guard to `min_valid_coach_frac = 0.90` and reject missing `pl_od`/`tm_od`. On DEV (`2019–24`, `n = 7,058`), `env_halflife_games = 30.0` (with `TOTALS_HL_DAYS = 600.0`, beating `365.0` and `240.0` in `dev_totals_and_playoffs_sweep.json`) achieved the smooth U-curve H4 optimum (`18.5319` H4 / `18.4873` combined vs. `18.5114` at `hl=90`), improving `2024–26` RS Totals (`18.1984 -> 18.1897`) and real-finals `2026–27` RS Totals (`n = 460`: `17.8507 -> 17.8100`, bias `+1.20 -> +0.61`, `−0.4995 [−0.776, −0.241]` vs. Open `18.3095`, `+0.1242` vs. Close `17.6858`; `n = 459`: `17.8162` vs. `M12 full` `18.0372`) while preserving `2024–26` Playoff Totals ahead of Close (`17.4717` vs. `17.5811`).
  - **Record Playoff multi-arm ensembling (`playoffs.py`) as a diagnostic — keep `APEX H2` primary for Playoffs:** Added strictly causal Pure-PBP 4-season (3-year lookback) Playoff-weighted Ridge RAPM (`ridge_lambda = 3500.0`, `po_poss_weight = 2.0`, 75/25 blend, raising `FileNotFoundError` on missing panels). Locked on DEV Playoffs (`2019–24`, `n = 503`), the 75/25 blend improved DEV by `−0.0273` (`13.9283 -> 13.9010` vs. Close `13.9592`), but trailed H2 by `+0.0565` on `2024–26` Playoffs (`16.2117` vs. `16.1552`). Per ADR-0087/0092 out-of-sample discipline, `APEX H2` remains primary for Playoffs and `playoffs.py` is retained as a tracked diagnostic.
  - **Wire tracked downstream runner & live T-0 confirmed-lineups CLI (`runner.py`, `tipoff.py`, `scripts/apex_daily_run.py`):** Expose `replay`, `seal-day` (atomic pre-tip T-30 sealing with real `tip_utc` from `extension.json`, per-game `--game-id` / T-30 wave `--max-lead-minutes` / `--skip-tipped` modes, and mandatory finite `h2_*`, `apex_total`, `jalen_v1_margin`/`prob`, and `apex_ens_v1_margin`/`prob` on every sealed game), `live-tipoff` (strict `enforce_live_freshness=True` via `bil.live.tipoff.usable`, per-game error isolation on malformed lineups, full `load_day_player_lookup()` ratings for unlisted starters, optional `--jalen-t0-dir` pairing), and `tipoff-replay`. Enforce `1e-8` algebraic closure (`< 1e-14` empirical) on both margin and total, sign atomically inside a temp directory before moving `.json`/`.tsq`/`.tsr` into `out_dir` (late signature leaves no unsigned file), and verify on `8/8` live `2026-12-26` receipts (`max_t0_closure_err = 1.78e-15`, `max_t0_closure_err_total = 2.84e-14`, T-30 parity `1.78e-15`). Upstream `minutes_v2`/`ratings`/`team`/`enrich` daily builders remain outside `src/bil` until tracked on Issue #996.
  - **Register `apex-preregistration-2027-v1` (`preregistration.py`, `scripts/apex_enroll_freeze.sh`):** Standalone, fail-closed RFC 3161 pre-registration freeze & offline verifier for `2027-01-01`–`2027-04-11` regular-season (`002`) games (`725` games, `15` weeks; 2027 `004` Playoffs excluded). Individually pins `19` tracked files (APEX modules, live CLI/wrapper, `starting_fives`, core `JALEN v1` model modules, and `rfc3161_receipts`, with transitive evaluation imports and `M12 Totals` control modules covered by the pinned git commit); enforces `window_games >= 500`, `window_weeks >= 13`, baseline `725`/`15` counts, and validated `--last-inspected-date < 2027-01-01`; delegates enrollment-eve re-pin checks read-only to M12 v2's `validate_repin_record` (rejecting baseline-as-repin and Dec 15 rehearsal pins; status is `spec_frozen_awaiting_eve_repin` without a valid re-pin); discloses `scheduled_causal_rolling_updates` and `upstream_dependency_boundary` explicitly.
- **Unchanged:** Live `JALEN v1`, all 72 `pulse-freeze-v2.json` pinned files, frozen `m12_preregistration_v2.py`, and daily operational jobs.
- **Links:** [#996](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/996), [APEX v3 report](research/apex-m16-v3-runner-and-prereg.md), ADR-0143, ADR-0080, ADR-0084

## ADR-0145 — Two-tier model development policy and relaxation of overly strict trial, freeze, collector, and issue-closure rules

- **Date:** 2026-12-28
- **Status:** Accepted (maintainer-authorized policy amendment). Amends model-development promotion defaults from M12 `#571`/`#572`/`#680` (`ADR-0080`), APEX trial freeze/gate defaults (`ADR-0144`), agent fetcher restrictions (`ADR-0051`/`ADR-0141`), market-line scope (`ADR-0084`), and the `#947` M15 issue-closure policy. **Evidence class:** Original (policy).
- **Context.** Strict replacement gates written for a single M12.9 comparison (`MIN_REL_IMPROVEMENT = 0.01`, `MAX_ABS_HOME_WIN_BIAS = 0.02`, `MAX_WIN_LOGLOSS_DEGRADATION = 0.001`, `MIN_PAIRED_COVERAGE = 0.95`, 19- and 72-file freezes, no-interim-look locks) were copied into APEX and day-to-day feature work. A 20,000-trial power analysis (`#1021`, `docs/research/m15-apex-scorer.md`) showed the `1%` (~0.13-pt) gate has `< 0.1%` power at observed blend gains (`~0.033` pts) and the `0.02` home-win-bias safeguard false-fails `~22%` of 15-week windows by chance. Applying per-feature `p < 0.05` RMSE superiority gates to NBA data (~13.2-pt game noise) also systematically discards sensible, interpretable basketball upgrades (e.g., fresher monthly refits, benched-regular minutes ratio, coaching/tanking/referee context). Meanwhile, file-pinning freezes on active `main`, blanket bans on polite repo fetchers, and maintainer-only closure of leaf issues created unnecessary operational friction.
- **Decision.**
  1. **Two-tier model development & promotion policy:**
     - **Tier 1 — Domain-grounded, freshness, and interpretability upgrades** (e.g., fresher/monthly refits, benched-regular minutes ratios, missing draft classes, and strongly regularized context channels such as coaching, tanking/pick motivation, referees, travel/rest): evaluate on **non-inferiority ("do no harm") + coefficient stability + leakage checks**, not solo `p < 0.05` RMSE superiority. Evaluate coherent Tier 1 upgrades **as a regularized bundle** (with proper upstream refits where needed) rather than rejecting each individually on an underpowered single-feature CI. Reject features that actively degrade out-of-sample accuracy or flip sign unstably across seasons.
     - **Tier 2 — Pure complexity / black-box additions** (e.g., GBDT residual stacks, unmotivated interaction grids, extra ensembles without interpretability value): retain the **clear out-of-sample superiority** bar to justify added complexity and maintenance cost.
  2. **Isolate trial freezes from `main`:** Run any frozen prospective trial from a **pinned git tag or dedicated worktree**, rather than locking active `main` development files (`pulse-freeze-v2.json`, `apex-preregistration-2027-v1`). `main` remains open for bugfixes and Tier 1 improvements.
  3. **Relax hair-trigger trial safeguards and allow read-only interim monitoring:** Drop the `1%` (~0.13-pt) RMSE cliff for 725-game trials in favor of paired ΔRMSE/log-loss with 95% CIs (non-inferiority + positive point-estimate evidence). Convert `MAX_ABS_HOME_WIN_BIAS = 0.02`, `MAX_WIN_LOGLOSS_DEGRADATION = 0.001`, `SAFETY_SLICE_MAX_RELATIVE_INCREASE = 0.02`, and `MIN_PAIRED_COVERAGE = 0.95` from hard auto-fail cliffs into **reported diagnostics and warnings**. Allow **read-only operational health checks / interim monitoring** during a live window to catch pipeline bugs early, while continuing to prohibit mid-window model tuning or selection on window outcomes.
  4. **Permit polite agent-run official fetchers (amends `ADR-0051` / `ADR-0141`):** Agents may run **existing, polite, rate-limited, receipted repo fetchers** (including `Foundation.URLSession` NBA/CDN/injury-PDF fetchers with `>= 1.5–2.0s` spacing and bounded request caps, for private local research only) without requiring a one-off exception each time. Ad-hoc aggressive scraping and any commercial or public redistribution remain strictly prohibited.
  5. **Allow agents to close completed leaf issues (amends `#947` closure policy):** Agents may close **completed leaf child issues** once acceptance criteria are met, CI is green, and independent review passes. Maintainer approval remains required to close **milestone trackers (`#947`, `#1009`)**, descope requirements, or deploy live production model/job changes.
  6. **Market-line quarantine (clarifies `ADR-0084`):** Core basketball models (`APEX`, `JALEN`) remain **strictly market-free** so they can be cleanly benchmarked against Vegas. Separate, explicitly labeled **market-hybrid** experimental arms are permitted if isolated from core market-free models.
- **Unchanged (non-negotiable invariants):**
  - Zero temporal leakage (future outcomes never enter past features, ratings, or minutes).
  - Never train, calibrate, select features, or tune against external EPM outputs (`docs/PROJECT_PLAN.md` §2).
  - Hard PBP accounting invariants (every accepted game must pass structural, scoring, lineup, and plus-minus reconciliation).
  - Never commit private `data/` files or redistribute unlicensed sources.
- **Links:** `ADR-0051`, `ADR-0080`, `ADR-0084`, `ADR-0141`, `ADR-0144`, [#947](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/947), [#1008](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1008), [#1009](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1009), [APEX scorer analysis](research/m15-apex-scorer.md)

## ADR-0146 — APEX 2027 trial: non-inferiority rule, sealing before each tip, and fresh inputs

- **Date:** 2026-12-28
- **Status:** Accepted. The maintainer approved the five points in session on December 28, 2026. Two steps are still open: the written adoption of the receipt rule and the enrollment freeze on December 31. **Evidence class:** Original protocol; margins and chances from retrospective, exposed seasons. No game of the window was read.
- **Context.** Version 1 of the protocol asked for a 1% lower RMSE, which a trial of 725 games shows in 0.1% of cases for the gain seen before. No job sealed the APEX arms. The builder read hustle, shot-clock and draft files that had stopped being updated.
- **Decision.**
  - **Rule.** `apex-preregistration-2027-v2` registers the 50/50 blend and then APEX H2, each against JALEN v1 at T−30. An arm needs a lower RMSE, and its 95% intervals must exclude a loss of 0.05 points and 0.005 log loss (blend) or 0.10 and 0.010 (H2). H2 counts only after the blend. The 1% gain and the 0.02 home-win-bias limit are gone; the bias is reported. The mean margin error keeps its limit of 1.0. The 95% coverage limit is a warning, as ADR-0145 asks; 13 weeks and 500 paired games stay required. Market lines at the same clock stay a diagnostic (ADR-0084).
  - **Clocks.** The receipt window stays at 25 to 60 minutes. The job runs every five minutes and seals each group of tips from 45 minutes out, so the window is not widened to fit one daily seal.
  - **Totals.** Each T−30 receipt also holds the live runner's `full` total as `m12_totals_full`, so the totals comparison stays in the trial.
  - **Inputs.** The 2026 draft class, its combine and missing player heights are added. Hustle, shot-clock and the FT-aware split are rebuilt every morning.
  - **Pins.** The freeze now also pins the seven upstream builder modules (26 files). The timer itself is covered by the commit. The trial runs from its own worktree, so `main` stays open.
  - **Monitoring.** Coverage, clocks and failures may be watched during the window. No outcome may change a model, and the scorer still runs only once, after the window.
- **Alternatives.** A superiority test without the 1% needs far more than 725 games for a gain of 0.03. A looser window would admit forecasts that miss late injury news.
- **Consequences.** A pass means that the arm did better in this trial and that a larger loss is unlikely. It does not prove that the arm is better: an equally good arm passes about one time in three. Promotion still needs the maintainer.
- **Links:** [scorer and chances](research/m15-apex-scorer.md), [daily job](research/apex-upstream-daily.md), ADR-0145, ADR-0144, ADR-0084, #1001, #1004, #1008, #1020

## ADR-0147 — Receipt rule adopted, enrollment of December 31, and a shadow APEX v4

- **Date:** 2026-12-29
- **Status:** Accepted. The maintainer approved the points below in session on December 29, 2026, with the conditions named. **Evidence class:** Original (policy).
- **Context.** ADR-0146 left two steps open: the written adoption of the receipt rule and the enrollment. The Tier 1 studies of #1028 were ready to propose.
- **Decision.**
  - **Receipt rule.** `m15-proposed-v1` is adopted under that name. At T−30 the last receipt signed 25 to 60 minutes before the game's tip counts, at T−0 the last one before tip. At both clocks the forecast was made at most 60 minutes before tip. Equal clocks are ambiguous and count for nothing, and nothing kept is replaced. Condition: the check of the nine games of December 29 shows no unexpected rejection. **Met:** all nine games had an admitted receipt at both clocks, none was rejected.
  - **Enrollment** on December 31: a new schedule pin, the freeze with the true date of the last game looked at, and the sealing job pointed at the new pin. Conditions: the same check, and lines for December 31 arriving in the line logger. A pass is supporting evidence, not proof.
  - **Shadow APEX v4,** after the enrollment. A separate version beside the trial, which it may not change: monthly refits, schedule, late-season incentives, referees, and the ratio for benched regulars at T−0. The maintainer reads the ratio's miss on log loss (+0.00106 against +0.001) as noise and wants it tracked live. Crews come from a polite morning fetch of the league's page, and a missing crew gets the crews' mean.
- **Consequences.** v4 is a new, unregistered comparison. It says nothing about the registered arms, and its games of this season cannot serve as an untouched test later.
- **Links:** ADR-0146, ADR-0145, #1004, #1005, #1006, #1008, #1013

## ADR-0148 — Permit EPM-guided structural research and calibration diagnostics (amends ADR-0001 and ADR-0145)

- **Date:** 2026-12-29
- **Status:** Accepted (maintainer-authorized policy amendment). Amends `ADR-0001` and the `ADR-0145` invariant bullet regarding external EPM outputs. **Evidence class:** Original (policy).
- **Context.** `ADR-0001` prohibited using Dunks & Threes EPM outputs for any feature selection, hyperparameter tuning, or calibration. While that rule prevented blind output distillation during M0, `docs/research/epm-uncertainties.md` documents 14 undocumented structural internals (per-stat decay clocks, age curves, SPM functional forms, defensive tracking weights, and RAPM regularization scales). Searching those unknowns blind against noisy single-game margins (`~13.2` pts RMSE) has proven slow and inconclusive across `#1029`, `#1037`, `#1043`, and `#1044`, even though the maintainer holds written non-commercial permission to privately store EPM exports (`docs/data-sources.md`).
- **Decision.**
  1. **Permitted research use of private EPM exports:** Within the maintainer's private, non-commercial Dunks & Threes permission, exported EPM dashboards (Expected Skills, `oepm`, `depm`, `epm`, Actual EPM) may be used **offline in research** to:
     - Perform stage-by-stage gap diagnostics (Estimated Skills, O/D SPM priors, daily RAPM, and game-level spreads) against BIL models.
     - Infer, narrow, and calibrate **undocumented structural design choices** (such as per-stat decay clocks, age-curve shapes, SPM feature sets/functional forms, defensive tracking vs. box weighting, and regularization scales) when building an independent EPM-methodology replication arm.
  2. **Boundaries that remain unchanged (non-negotiable):**
     - **No live runtime dependency or blind distillation:** External EPM values must **never** be used as a live runtime feature or direct regression label for any production, live-trial, or final game-prediction model. Final models and ensembles (e.g., EPM-replication + APEX + JALEN) must be fit and evaluated on **independent basketball outcomes** so they remain self-contained and capable of exceeding EPM rather than merely imitating it.
     - **Strict temporal & holdout hygiene:** Any EPM snapshots used to inform structural choices must be disclosed as exposed seasons; genuine prospective validation still requires unseen future games.
     - **Data rights & privacy:** Raw EPM files stay strictly under local private storage (never committed to git, never posted in issues/PRs, never redistributed, and no unauthorized automated scraping of `dunksandthrees.com`).
     - **Other invariants intact:** Zero temporal leakage, `ADR-0084` (core models market-free), PBP accounting invariants, and isolation of the registered January 1 trial (`ADR-0146`).
- **Alternatives.**
  - *Keep ADR-0001 strictly unchanged:* preserves pure blind replication, but forces expensive trial-and-error over 14 undocumented internals on noisy game margins.
  - *Train directly on EPM outputs as labels:* fast agreement, but caps accuracy at EPM's ceiling and violates the goal of building an independent, self-contained best-in-class model.
- **Consequences.** Agents may use maintainer-provided private EPM exports to rapidly close structural replication gaps in the EPM-replication arm, while all final training, ensembling, and promotion gates remain anchored on independent basketball outcomes.
- **Links:** `ADR-0001`, `ADR-0084`, `ADR-0145`, `ADR-0146`, [EPM uncertainties](research/epm-uncertainties.md), [data sources](data-sources.md), [#1035](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1035), [#1038](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1038)
- **Number.** Drafted as ADR-0147; renumbered on 2026-12-30 because that number was adopted for the receipt rule first. The content is unchanged.

## ADR-0149 — A research replica of EPM may be fitted to private exports (extends ADR-0148)

- **Date:** 2026-12-30
- **Status:** Accepted (maintainer's request of 2026-12-30: "replicate the methodology exactly, and arrive at the exact player ratings in the exports"). **Evidence class:** Original (policy).
- **Context.** ADR-0148 lets private EPM exports calibrate undocumented choices of structure. D&T does not publish its skill weights or SPM coefficients, so the exact ratings cannot be reached from our possessions alone.
- **Decision.** One research model, the daily replica of #1047 (`scripts/m15_epm_daily.py`), may use the exports of 2019–20 to 2025–26 (from 2017–18 since the amendment below) as regression labels for its skills and its prior.
  1. It is for research on EPM's method. Neither its ratings nor its fitted weights may enter a live, trial or final game model, as a feature or a label, without a new decision by the maintainer. ADR-0148's ban on exports as labels for those models stands.
  2. 2026–27 teaches it nothing and is its test. Structure choices and defects found while looking at that season must be disclosed.
  3. Fitted weights, ratings and exports stay in private local storage. The repository holds code, input lists, settings and aggregates.
- **Amended 2026-12-31** (maintainer: "You can use the new data to fit the data better"). The exports of 2017–18 and 2018–19, added that day, teach as well. The exports' `team` column says which team a player is with; it is a roster record, not a rating. For 2026–27 it is read from the same day's export, so the test sees EPM's rosters, never its ratings or skills. Its level of offense leans on the league averages in the exports of the two seasons before. Everything else stands.
- **Amended 2027-01-01** (maintainer: "Can you see now if with these backfill ratings that you can get closer"). The exports of 1997–98 to 2005–06 may also guide the rules of the replica's possession regression: who holds a possession, and-ones, the penalty, the half-life and the context terms. Each rule was then checked on 2017–18 to 2025–26. They teach no weights. Everything else stands.
- **Alternatives.** *Calibrate structure only* (#1056): total ratings stay about 0.67 per 100 from EPM's. *Copy the exports:* teaches nothing about the method and cannot rate a date we hold no export for.
- **Links:** `ADR-0001`, `ADR-0148`, [report](research/m15-epm-daily-replica.md), [#1047](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1047)

## ADR-0150 — VORP.app preseason agreement research (#1060)

- **Date:** 2026-12-31. **Scope:** the maintainer's request to reproduce VORP.app xPM and tune to the public ratings, not the xpmhoops.com study (ADR-0056).
- **Decision:** Isolate one research experiment in `scripts/vorp_*`. The author's explicitly released personal-use NBA v1.2 preview may inform structural choices and label a separate development calibration, analogous to ADR-0149. Compare both the possession-trained model and that calibration, requiring full-precision agreement on both, not a lookup, inversion of projected wins or a correlation threshold. The single release is now exposed. This does not authorize access to paid data.
- **Boundary:** No use of these ratings or fitted parameters for trials, live inference, game models or ensembles. Keep raw data and fitted artifacts private. Prior freezes, market isolation and other studies are unchanged. [Evidence and limitations](research/vorp-xpm.md).
