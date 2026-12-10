# Historical continuity: near-threshold regular seasons, twelve playoff quarantines, and the 2017–18 bounded test

[#490](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/490), 2026-12-10.
Experimental, data-pipeline evidence only.
Labels follow `docs/PROJECT_PLAN.md`: **Documented** (in a cited source or pinned build), **Inferred** (reasoned from documented evidence), **Experimental** (produced by a trial run). Phase-2/3 run results are filled in with their build/run identifiers; private outputs stay in local `data/` storage and only aggregate counts and digests are recorded here.

Sources cited inline: the [#162 playoff recovery audit](historical-playoff-recovery-audit.md), the [#163 v3v2 result](2017-18-v3v2-result.md), and [ADR-0022](../DECISIONS.md), [ADR-0045](../DECISIONS.md), [ADR-0047](../DECISIONS.md) and [ADR-0051](../DECISIONS.md) in `docs/DECISIONS.md`.

## Verdict summary

| AC | Verdict | Basis |
| --- | --- | --- |
| AC1 — Regular-season continuity | **Shipped on branch (Experimental; pending review/PR): derived regular-only row sets built, registered and verified** | `issue-490-rows-v1` per season (build ids + manifest SHAs in AC1), cohort `regular_season_continuous` (731,027 added regular model rows; 3,893,096 with the expanded-15 reference arm). Pilots pass 26/26 checks; regular coverage 98.4–99.0%; regular unresolved 0.024–0.037%. |
| AC2 — Twelve playoff quarantines | **Not recovered (Experimental, falsified for the completed-vocabulary hypothesis)** | At HEAD `0cfa437`, both `v2` and vocabulary-complete `v3v2` with `--same-clock-rule --free-throw-miss-rule --control-ownership` accept 0/12. No `v3_unmapped_action` remains; 11/12 then fail the identical downstream hard check as their `v2` build (`0041300173` stops earlier at `v3_home_undetermined`). No manual edits, no relaxed checks, no recovered cohort recorded. |
| AC3 — 2017–18 bounded test | **FAIL — stays excluded from silver (Experimental; #490 falsification confirmed)** | Foul mapping is deterministic (below), but `v3v2` reaches only 85.69% regular coverage with 0.262% regular unresolved, and `v3r4` (no-liveData fallback) 76.99% / 0.255%. Both fail the ≥95% coverage and ≤0.1% unresolved silver elements; all checks pass (26/26, 27/27). |
| AC4 — Immutability of baselines | **Pass** | Post-run independent rehash (D2): gold-16 pilot+row manifests 32/32 and the 8 #490 pilot/row manifests 8/8 full-equal to their recorded pins; gold/sensitivity registration files unmodified in git. |

Canonical eligibility is unchanged by any of the above (ADR-0022; ADR-0045). This work produces a separately versioned experimental cohort and a bounded test; it does not silently promote any season.

## AC1 — Four near-threshold seasons as a regular-season-only cohort

### Context (Documented)

- Under ADR-0022 each season must clear hard limits per season type; a season one playoff game short is unavailable for the canonical cohort.
- 2002–03, 2003–04, 2011–12 and 2013–14 are each exactly one accepted playoff game short (see the #162 audit). Their regular seasons are not short.
- ADR-0045 approves a separately registered experimental cohort that includes the fully reconciled regular-season games of these four seasons and excludes their playoffs. The regular-season requirements stay unchanged; missingness and player exposure are assessed; canonical eligibility (ADR-0022) is not changed silently. For 2002–03, use is restricted to the longer RAPM history where appropriate.
- Playoff recovery, if any, must not block the regular-season experiment (ADR-0045). AC2 is therefore independent of AC1 shipping.

### Existing artifact and the loader gap (Documented/Inferred)

- The existing `issue-162-rows-v1` artifact is a both-types row set: it carries regular-season and playoff rows together. A consumer that needs the ADR-0045 regular-only cohort cannot tell from that artifact alone which rows belong to the approved sensitivity cohort.
- Inferred: the continuous/expanded loader path has no regular-only artifact contract for this use (the #162 `regular_inputs` loader-time filter existed, but no artifact-level contract). Selecting regular rows ad hoc per consumer would let different consumers silently derive different cohorts from the same both-types artifact.
- The fix is a derived, separately versioned artifact with the season-type restriction stated in its manifest (design below), rather than a filter convention in consumer code.

### Derived artifact design: `issue-490-rows-v1` (as built; Experimental)

- Name: `issue-490-rows-v1`, one per season, derived post-hoc from the pinned `issue-162-rows-v1` row sets by `bil.data.regular_rows` (`SELECT * WHERE season_type='regular'`; `score_reconciliation` filtered by regular `game_id`; quarantined regular games retained in `game_reconciliation`). No pinned build is edited; the derived artifact points back to its inputs (`source_manifest_sha256`, `source_build_id`, pilot pin). `rapm_rows.build_rows` and its full-ledger checks are untouched.
- Cohort label: `regular_season_continuous` — fully reconciled regular-season games only; playoff games excluded entirely, including their accepted rows. The missing playoff denominator and outcomes stay in coverage reporting; they are not implicitly added back as rows.
- Manifest contract (`manifest.json`, pilot `output_artifacts` shape): `cohort`, `issue`, `variant="canonical"`, `label`, `season_start_year`, `season_types: ["regular"]`, `evidence_tier`, `pilot_input_tables` (copied from source, required by `multiseason.verify_row_set`), source row-set/pilot pins, `source_identity_violations`, `derivation_checks` (custom subset invariants; playoff rows = 0), `excluded_playoffs` (expected/accepted games, quarantined game ids + `quarantine_reason`, `rows_by_table`, ADR-0045 reason), `coverage` (regular + playoffs-disposition), `row_counts`, `output_artifacts` (4 tables with SHA-256/size/row_count), and a content-addressed `build_id`.
- Registration: `docs/research/regular-season-continuous-v1.json` (SHA-256 `1f3e24f2970e30c39fd87246265d6187865d15818ee76bc9a9a2d96873bfbedc`, pinned in `bil.models.rapm.continuous_inputs`), with nested cohorts `regular_season_continuous` (4 seasons) and `regular_18_continuous` (excl. history-only 2002–03). The loader asserts regular-only contents (distinct `season_type == {"regular"}`) rather than filtering, recomputes timing/control/coverage fields on the derived sets, and records full `check_build` results per season.
- Derived build ids and manifest SHA-256s (Experimental, built at code `0cfa437`):

| Season | `build_id` | Manifest SHA-256 | Row counts (model / disposition / games / score) |
| --- | --- | --- | --- |
| 2002–03 | `c65205652b78…a3c` | `1abec50b9fb5…0900c` | 188,234 / 218,660 / 1,189 / 127,092 |
| 2003–04 | `d6b8e767978694096413f42244239309af02da3af600dfa4d60b852178804f74` | `a01384dca75f…81f90` | 185,418 / 215,947 / 1,189 / 124,429 |
| 2011–12 | `c9049cae1bbac0e3c68f5c0b29c457f19e0915f6d8fa0e61e5efb354123d1b8c` | `a0ad7a58b474…b8cb2` | 156,703 / 182,283 / 990 / 104,503 |
| 2013–14 | `9c813b607aad…41a7a41` | `f381a8641068…54acd` | 200,672 / 233,111 / 1,230 / 135,319 |

- Verification (Experimental): `pilot check` on all four pinned pilots passes **26/26** (2013–14 adds info-only `control_events_match_possession_offense: 1`, reported only — built without `--control-ownership`, outside the 26). Pilot `check` is a build-level check over each pinned pilot's accepted games (both season types); the derived rows are the regular accepted subset of those games (`derivation_checks`: model rows match source regular, playoff rows = 0), so the invariants carry over to every admitted regular game; `continuous_inputs verify` passes for both cohorts (`regular_season_continuous`: 3,893,096 rows incl. reference arm, 731,027 added; `regular_18_continuous`: 3,704,862 / 542,793 added); `tests/test_continuous_inputs.py` 12 passed. Full-season `season_quality` on the four pilots still classifies each season `fails_hard_limit` — solely because full-season canonical eligibility includes the <97% playoff coverage. That classification is unchanged and is not the cohort gate: the derived cohort's gates are the regular ones above.

### Coverage in the pinned builds (Documented)

Regular-season unresolved shares are far inside the 0.1% limit; the shortfall in each season is playoff coverage only.

| Season | Regular accepted | Regular coverage | Regular unresolved | Playoff accepted (excluded from this cohort) |
| --- | --- | --- | --- | --- |
| 2002–03 | 1,172 / 1,189 | 98.57% | 80 / 218,660 = 0.0366% | 85 / 88 |
| 2003–04 | 1,170 / 1,189 | 98.40% | 51 / 215,947 = 0.0236% | 79 / 82 |
| 2011–12 | 979 / 990 | 98.89% | 59 / 182,283 = 0.0324% | 81 / 84 |
| 2013–14 | 1,218 / 1,230 | 99.02% | 64 / 233,111 = 0.0275% | 86 / 89 |

- Each season is one accepted playoff game short of its floor: 86, 80, 82 and 87 playoff games needed respectively (#162 audit).
- Exposure carried in the #162 audit (Documented): regular box minutes retained 98.57%, 98.40%, 98.85% and 99.02%; every player with regular-season box minutes has at least one observed accepted game in each season. The excluded playoffs remove 63, 66, 56 and 57 positive-minute appearances. Missing history remains a gap and is reported, not filled.
- Derived `issue-490-rows-v1` build ids, manifest SHA-256s and verification: table and bullet in the design section above.

### Stint-split synergy: document now, defer emission (Inferred, A7)

- Synergy: a regular-only row contract is also the missing precondition for emitting substitution-split (stint-split) tables for these four seasons under the same cohort definition, instead of splitting a both-types artifact and re-filtering downstream.
- Deferral rationale: stint-split emission for these seasons should not be pinned before the regular-only semantics above are settled. Emitting now would pin superseded both-types rows and force a second, divergent split version once the regular-only contract lands.
- Follow-up patch sketch (not applied here): (1) build `SeasonSource` objects for these seasons from the `regular_season_continuous` registration (stint-split-only registry; never edit the SHA-pinned expanded cohort), with a `season_type='regular'` filter in materialize/verify and a `season_types:["regular"]` receipt stamp; (2) emit under a new directory (e.g. `stint-split-v1-issue490`); (3) add `BOX_PINS[2002]` for diagnostics. Emission is deferred until after this cohort is pinned, per above.

## AC2 — The twelve playoff quarantines

### The twelve games (Documented reasons; Experimental recomputation, A4)

Pinned quarantine reasons are from #53's pinned builds via the #162 audit. Bill Mill audit plus-minus is the earlier independently implemented V3 comparison in that audit. Bentes recomputed values are the Phase-1 recomputation (A4): all 12 games pass final score and player plus-minus, with player minutes matching within 2.3 s (Experimental). HEAD-trial verdict is the Phase-1 outcome at HEAD (A3): no mechanism accepted any game.

| Game | Season | Pinned quarantine reason | Bill Mill audit pm | Bentes recomputed pm (A4) | HEAD-trial verdict (A3) |
| --- | --- | --- | --- | --- | --- |
| `0040200141` | 2002–03 | `unresolved_starters` | 17/19 correct | Pass (score + pm; minutes ≤ 2.3 s) | Quarantined |
| `0040200232` | 2002–03 | `player_plus_minus_mismatch` | 22/24 correct | Pass (score + pm; minutes ≤ 2.3 s) | Quarantined |
| `0040200234` | 2002–03 | `player_plus_minus_mismatch` | 18/20 correct | Pass (score + pm; minutes ≤ 2.3 s) | Quarantined |
| `0040300111` | 2003–04 | `player_plus_minus_mismatch` | 21/23 correct | Pass (score + pm; minutes ≤ 2.3 s) | Quarantined |
| `0040300211` | 2003–04 | `unsupported_reorder` | 24/24 correct | Pass (score + pm; minutes ≤ 2.3 s) | Quarantined |
| `0040300226` | 2003–04 | `player_plus_minus_mismatch` | 17/19 correct | Pass (score + pm; minutes ≤ 2.3 s) | Quarantined |
| `0041100104` | 2011–12 | `unsupported_reorder` | 19/19 correct | Pass (score + pm; minutes ≤ 2.3 s) | Quarantined |
| `0041100167` | 2011–12 | `parser_error` (ambiguous rebound candidates; rejected free-throw retry) | 8/18; away score +1 in the earlier audit | Pass (score + pm; minutes ≤ 2.3 s) | Quarantined |
| `0041100201` | 2011–12 | `unsupported_reorder` | 19/19 correct | Pass (score + pm; minutes ≤ 2.3 s) | Quarantined |
| `0041300171` | 2013–14 | `unknown_possession_offense` | 18/18 correct | Pass (score + pm; minutes ≤ 2.3 s) | Quarantined |
| `0041300173` | 2013–14 | `unresolved_starters` after unsupported reorder | 17/17 correct | Pass (score + pm; minutes ≤ 2.3 s) | Quarantined |
| `0041300224` | 2013–14 | `unsupported_reorder` | 22/22 correct | Pass (score + pm; minutes ≤ 2.3 s) | Quarantined |

Reading (Inferred): score and plus-minus agreement on all 12 shows the aggregates can be reconciled from a separately implemented V3-derived build (shared NBA upstream lineage — see Limitations), but agreement at aggregate level does not qualify any single game's possession assignments, period boundaries or event order. Acceptance still requires the unchanged hard checks to pass on the game's own events.

### Mechanisms tried at `f5b7e6a` (Experimental, A3)

- Default V2 path with same-clock rule, free-throw-miss rule and control ownership: **0/12** accepted.
- `v3v2` at `f5b7e6a`: **0/12**. Failures include unmapped `Timeout/Official|Short` and `Shooting Block` actions and games where the home side is undetermined. (The completed-vocabulary trial at `0cfa437` is in the B* section below.)
- `v3native` at `f5b7e6a`: **0/12**.
- Order repair: v1 is a no-op on these games; v2 declines with `incomplete_entry_order` because there is no data.nba entry order before 2016–17.
- `v3`, `v3heavefb` and `v3r4`: `ValueError` at `f5b7e6a` — these sources are liveData-gated, and there is no liveData for these seasons (see the AC3 guard finding; the #490 v3r4 fallback was not re-tried on the twelve — C2 ran `v2` and vocab-complete `v3v2` only; `v3native`, the fallback's basis, was 0/12 at `f5b7e6a`, so no change is expected, but that is inference, not a trial result).

### Remaining hypothesis B* and its trial (Experimental, falsified)

- Hypothesis: a pre-2020 vocabulary-complete `v3v2` variant — the V3 action vocabulary completed for pre-2020 action names, with the mapping learned season-wide rather than tuned per game — could accept some of the twelve under the unchanged checks.
- Distinction from every HEAD mechanism above: the mapping would be a season-level, pre-registered vocabulary completion (code and tests), not a per-game edit. If the mapping is instead learned from, or tuned on, the twelve quarantined games themselves, it is development on exposed failures and must be labelled as such.
- Implementation (Experimental): 15 pairs learned by joining pinned V3→V2 on `(GAME_ID, EVENTNUM)` across 2002–03, 2003–04, 2011–12, 2013–14, 2016–17 and 2017–18 at 100% modal code and 100% period agreement (timeouts `(9,2)/(9,4)/(9,3)/(9,0)`, ejections `(11,1)/(11,2)/(11,3)/(11,0)`, fouls `(6,5)/(6,27)/(6,29)/(6,7)`, clear-path FT `(3,17)`, dead-ball rebound `(4,2)`, violation `(7,0)`), added to `RULE_TYPES` only. Frozen `ACTION_TYPES`/`v3-live-events-2` unchanged; the pairs occur zero times in the pinned 2018–19…2025–26 V3 archives (verified over all rows, D1) — inertness is empirical to those archives, distinguished by `code_commit` in manifests. Five pairs rest on ≤7 joined events (smallest: one event) — flagged here and in code.
- Learning provenance (Experimental): the joins use the same six (development-exposed) seasons, including the quarantined games' seasons — season-wide, never per-game-tuned; labelled development-exposed like AC3.
- Trial outcome at `0cfa437` (Experimental): single-game builds for all 12, configs `v2` and `v3v2`, both with `--same-clock-rule --free-throw-miss-rule --control-ownership`: **0/12 accepted under either config**. No `v3v2` build fails with `v3_unmapped_action` any more — 11/12 progress past vocabulary and fail downstream with the identical reason as their `v2` build (`player_plus_minus_mismatch` ×4, `unsupported_reorder` ×4, `unresolved_starters` ×1, `parser_error` ×1, `unknown_possession_offense` ×1); `0041300173` stops earlier at `v3_home_undetermined`. Controls: 7/8 previously accepted regular-season games (2/season) are accepted under `v3v2` and pass 27/27 on their single-game builds; the exception (`0020300001`, `v3_home_undetermined`) shows that gate is not playoff-specific. **No recovered playoff cohort is recorded.**
- Explicit constraints, unchanged either way: no manual edits to any game's events; no relaxed hard checks; canonical eligibility (ADR-0022) unchanged. A game that does not pass every check stays quarantined, and AC1 ships regardless (ADR-0045).

## AC3 — 2017–18 bounded test toward silver

### #163 history (Documented)

- #163 ran the registered `v3v2` protocol once: regular coverage 539/1,230 (43.8%), playoffs 32/82 (39.0%), unresolved possessions 0.267% in accepted games — above the 0.1% limit on both counts. Verdict: fail; 2017–18 stayed excluded, and neither `v3v2` nor the revision-2 adapter was retuned on 2017–18.
- Cause in #163: the frozen revision-2 V3 vocabulary has no mapping for three foul subtypes, quarantining 642 games (304 `Personal Block`, 301 `Shooting Block`, 37 `Inbound`), plus 59 `parser_error`, 37 `unsupported_reorder`, 2 `player_plus_minus_mismatch` and 1 box-final game (741 quarantined in total).
- Second finding in #163 (Experimental): even in accepted games, V3 order left 299 unresolved possessions (0.267%), so foul mapping alone would not have cleared the unresolved limit. Any re-test must report unresolved possessions separately from coverage; full coverage would not by itself admit the season.

### Foul-mapping evidence (counts from pinned-build joins, Experimental; mapping Inferred)

The three unmapped subtypes map to V2 foul codes consistently in the seasons where the V2 row exists to check against. Denominators are the mapped occurrences checked; agreement is exact on every checked occurrence (controls — already-mapped `Personal`/`Shooting`/`Loose Ball`/`Offensive` pairs — likewise join at 100%: 47,771 events in 2017–18).

| V3 foul subtype | V2 mapping | 2017–18 agreement | 2016–17 agreement |
| --- | --- | --- | --- |
| `Personal Block` | `(6, 27)` | 636 / 636 | 852 / 852 |
| `Shooting Block` | `(6, 29)` | 613 / 613 | 1,261 / 1,261 |
| `Inbound` | `(6, 5)` | 55 / 55 | 74 / 74 |

Reading (Inferred): the mapping is a vocabulary completion supported on two seasons, not a per-game inference. It removes one documented cause of quarantine; it asserts nothing about the remaining `parser_error` / `unsupported_reorder` games or about unresolved possessions in accepted games.

### The `v3r4` liveData guard (Documented at `f5b7e6a`; fallback landed in #490)

- At `f5b7e6a`, `v3r4` could not be the 2017–18 vehicle as-is: the liveData guard in `pilot.py` required liveData, `has_livedata` is false for every pre-2020–21 season, and the `CONDITIONAL_YEARS` opt-in is a no-op there because it only admits seasons already pinned as conditional V3-only seasons. Entering `--event-source v3r4` for 2017–18 therefore raised rather than falling back.
- As run in #490: the v3r4 dispatch tolerates `live_path=None` (every game takes the v3-native fallback; live-present seasons byte-identical). The guard finding itself stands as the reason the issue's "v3r4 adapter" premise needed a code change before any test could run.

### Bounded-test design (as run)

1. Primary arm — `v3v2` A/B against #163: the same registered reconstruction as #163, with only the pre-2020 `RULE_TYPES` vocabulary added (15 pairs; #163's quarantine reasons show only the three foul subtypes as first-failure unmapped actions, and those were 100% modal in both 2016–17 and 2017–18 joins — see table above). Everything else — checks, limits, denominators — is held identical to #163 so the delta is attributable to the vocabulary. No retry flags (mirrors #163 protocol §5).
2. Secondary arm — `v3r4` no-liveData fallback: `pilot.py`'s v3r4 branch now passes `live_path=None` for a season with no liveData archive; every game takes the existing v3-native fallback (`v3_native_fallback`/`no_livedata` strata, no clock offers). The live-present path is byte-identical; `v3`/`v3heave`/`v3heavefb` guards are unchanged. Reported separately, never pooled with arm 1.
3. Reporting per arm: accepted/total and coverage % for regular and playoffs separately; unresolved possessions for regular, playoffs and full season; the check invariants (actual N); C1 (vs Bill Mill rotations) and C2 (vs Bentes) agreement; quarantine-reason counts for every rejected game.
4. 2017–18 is a development-exposed season for this question. Any result is recovery evidence on an exposed season, never out-of-sample validation, and carries that provenance if used.

### Ceiling arithmetic (Documented counts; Inferred ceiling)

- Naive ceiling, crediting all 642 foul-unmapped games as recovered (regular 539+594, playoffs 32+48): regular 1,133/1,230 (92.1%), playoffs 80/82 (97.6%).
- Corrected ceiling: 1,132 regular games. The second box-final mismatch, `0021700211`, is masked in #163 under a `v3_unmapped_action` quarantine, so one more regular game is lost than the naive count shows (Documented in the #163 result).
- Either way the regular-season ceiling from foul mapping alone is below the 95% silver floor — before counting maskable failures among the remaining `parser_error` and `unsupported_reorder` games, which can only lower it. The trial confirmed the masked mass: the primary arm accepted 1,054 regular games, 79 below the naive 1,133 ceiling, because foul-quarantined games stop at their first unmapped action and surface deeper failures once mapped.

### Silver gate (component limits Documented in ADR-0022/0051/0047; combination operationalised per #490, A8)

A 2017–18 silver admission would require all of:

- regular-season coverage ≥ 95%;
- regular-season unresolved possessions ≤ 0.1% (ADR-0022's limit is stated full-season; both arms fail under regular-only and full-season scopes alike, so the scope choice does not affect the verdict);
- all 26 `check` invariants passing;
- playoffs judged in a separate stage (ADR-0047): a playoff result neither admits nor blocks the regular-season stage, and no playoff game is admitted on a regular-season pass.

### Trial results (Experimental, code `0cfa437`, snapshot `issue-25-v1`)

| Build | Regular n/N (%) | Playoff n/N (%) | Unresolved reg / po / full | Checks | C1 | C2 ownership / lineup, matched |
| --- | --- | --- | --- | --- | --- | --- |
| `v3v2` (primary) `issue-490-v3v2-fouls-v1` | 1,054/1,230 (85.69%) | 79/82 (96.34%) | 542/207,199 = 0.262% / 3/15,252 = 0.020% / 545/222,451 = 0.245% | **26/26 pass** | 99.994% (189,977 compared, 12 disagree) | 99.990% / 99.997%, matched 94.81% |
| `v3r4` no-live fallback `issue-490-v3r4-fouls-v1` | 947/1,230 (76.99%) | 61/82 (74.39%) | 474/186,079 = 0.255% / 2/11,769 = 0.017% / 476/197,848 = 0.241% | **27/27 pass** | 99.994% (168,957 compared, 10 disagree) | 99.990% / 99.997%, matched 94.82% |

Check counts are supersets of the 26: `v3r4`'s 27th is `team_attempts_are_v3_heaves` (heave marker in its `event_source`); the AC2 controls' 27th is the control-ownership check. Manifest SHA-256s: `v3v2` pilot `2cab6c95a7056dcdca0b7ccbb9385bd57649c3d7aad9b43159cc52d513ad37d8`, rows `1fa6ee47ad1c8764e965e43ae73a546bb8dc0fc4ac97e77c69fceaff3e2f26a9`; `v3r4` pilot `4675f3872972979d6a037be3d29c35ab2e42f1593197012f1168e30f5a1f73ab`, rows `79810ac487dc0620c9cae0546f66c2d6821d792d254c50d2499d54f3154b96ad`. Flopping semantics: zero actions/failures in both arms (vacuous pre-2019–20, as in #163).

Quarantine reasons — `v3v2` (179 games): `parser_error` 101, `unsupported_reorder` 70, `player_plus_minus_mismatch` 4, `v3_box_final_mismatch` 2 (incl. the previously masked `0021700211`), `unresolved_starters` 1, `v3_period_score_mismatch` 1. `v3r4` (304 games): `v3_native_unresolved` 144, `parser_error` 92, `unsupported_reorder` 60, `player_plus_minus_mismatch` 4, `v3_box_final_mismatch` 2, `unresolved_starters` 1, `v3_period_score_mismatch` 1. Every accepted `v3r4` game carries `no_livedata` + `v3_native_fallback`.

**Silver verdict (both arms): FAIL.** Coverage (85.69% / 76.99% < 95%) and regular unresolved (0.262% / 0.255% > 0.1%) fail; checks pass. Against #163 (43.8% regular), the deterministic vocabulary mapping roughly doubles `v3v2` acceptance, but the unresolved-possession rate is essentially unchanged — confirming #163's second finding that deeper accepted-game defects, not vocabulary, are the binding constraint. Per the #490 falsification rule, **2017–18 stays excluded from silver RAPM**; AC1 ships regardless.

### Falsification (from #490)

If the bounded test lands below the silver floor, 2017–18 stays excluded from silver while AC1 ships. A below-floor result is a completed outcome, not a licence to retune the mapping, the thresholds or the arms on 2017–18; any further attempt needs new evidence and its own registration, per the #163 protocol §6 consequences.

## AC4 — Immutability of the pinned baselines

Baseline manifest SHA-256 prefixes (first 12 hex) recorded at the Phase-1 check match the pins of record (A2, Documented). These are prefixes only; the full digests live in the private build manifests.

| Season | Pilot manifest SHA-256 (prefix) | Row manifest SHA-256 (prefix) |
| --- | --- | --- |
| 2002–03 | `22a441c1fc17` | `d4a10c7035eb` |
| 2003–04 | `47ef29939746` | `16a7e32a83c2` |
| 2011–12 | `1f592a77aacc` | `92b929d6f2d5` |
| 2013–14 | `63c69ed6ecab` | `4fb4126ff6aa` |
| 2017–18 (#99) | `85f83275aa3f` | — (no doc pin recorded) |
| 2017–18 (#163) | `24c591f88bf2` | — |

Procedure: hash each baseline manifest with `shasum -a 256` and diff against the recorded pin; then verify the derived-artifact inputs resolve — `expanded_inputs` for the expanded cohort view and `regular_inputs` for the AC1 regular-only derivation — to exactly these manifests, so the derived artifacts are byte-anchored to the pinned builds and nothing upstream was rebuilt or edited in place.

- After-result (Experimental; independent re-verification D2): full-value re-hash after the runs matches the recorded pins exactly — gold-16 pilot+row manifests 32/32 and the 8 #490 manifests 8/8 (`regular-season-sensitivity-v1.json` digests) — and the registration files for the expanded and sensitivity cohorts are unmodified (`git diff` empty). New outputs live only in new `issue-490-*` directories.
- No baseline directory is written to by this work. New outputs go to new versioned directories (`issue-490-rows-v1`, bounded-test builds); a correction is a new revision, never a rewrite (ADR-0051 finality tiers).

## Reproduction

Private data stays private: every command below writes under `data/` locally and publishes nothing. Digest-exact reproduction requires code `0cfa43782abf…` (pass it explicitly as `--code-commit`, or detach there): at later HEADs counts reproduce but manifest SHA-256s/code_commit differ. Derive/build/register refuse to overwrite — move aside existing `issue-490-*` outputs and `docs/research/regular-season-continuous-v1.json` first (register to a scratch path and compare).

```sh
# AC4 — verify baseline pins before and after (run from the worktree root)
shasum -a 256 data/processed/<season>/<pinned-pilot>/manifest.json
shasum -a 256 data/processed/<season>/<pinned-rows>/manifest.json
# diff each digest against docs/research/regular-season-sensitivity-v1.json

# AC1 — derive the regular-only row sets, register, verify
for s in 2002-03:issue-105-v1:issue-53-two-rules-v1 2003-04:batch4-v1:issue-53-two-rules-v1 \
         2011-12:issue-111-v1:issue-115-v2 2013-14:issue-98-v1:issue-115-v2; do
  IFS=: read label snap pilot <<<"$s"
  uv run python -m bil.data.regular_rows data/processed/$label/issue-162-rows-v1 \
    data/processed/$label/issue-490-rows-v1 --pilot-dir data/processed/$label/$pilot \
    --label $label --code-commit $(git rev-parse HEAD) --snapshot-dir data/raw/$label/$snap
done
uv run python -m bil.data.pilot check data/processed/2003-04/issue-53-two-rules-v1 data/raw/2003-04/batch4-v1  # 26/26, x4 seasons
uv run python -m bil.models.rapm.continuous_inputs register data docs/research/regular-season-continuous-v1.json
uv run python -m bil.models.rapm.continuous_inputs verify data --cohort regular_season_continuous

# AC2 — replay the twelve quarantines (single-game builds, development evidence only)
uv run python -m bil.data.pilot build data/raw/2013-14/issue-98-v1 <scratch>/0041300224-B \
  --code-commit $(git rev-parse HEAD) --event-source v3v2 --game-id 0041300224 \
  --same-clock-rule --free-throw-miss-rule --control-ownership
# repeat per game/config (v2 + v3v2); expected: 0/12 accepted under both

# AC3 — bounded 2017-18 test (both arms, plain builds mirroring #163)
uv run python -m bil.data.pilot build data/raw/2017-18/issue-25-v1 \
  data/processed/2017-18/issue-490-v3v2-fouls-v1 --code-commit $(git rev-parse HEAD) --event-source v3v2
uv run python -m bil.data.pilot build data/raw/2017-18/issue-25-v1 \
  data/processed/2017-18/issue-490-v3r4-fouls-v1 --code-commit $(git rev-parse HEAD) --event-source v3r4
uv run python -m bil.data.pilot check data/processed/2017-18/issue-490-v3v2-fouls-v1 data/raw/2017-18/issue-25-v1
uv run python -m bil.data.rapm_rows data/processed/2017-18/issue-490-v3v2-fouls-v1 \
  data/processed/2017-18/issue-490-v3v2-fouls-v1-rows \
  --pilot-manifest-sha256 "$(shasum -a 256 data/processed/2017-18/issue-490-v3v2-fouls-v1/manifest.json | cut -d' ' -f1)" \
  --code-commit $(git rev-parse HEAD) --variant canonical
uv run python scripts/season_quality.py data/processed/2017-18/issue-490-v3v2-fouls-v1-quality \
  --run-checks --build data/processed/2017-18/issue-490-v3v2-fouls-v1 data/raw/2017-18/issue-25-v1 --primary-years 2017
uv run python scripts/v3_semantic_flopping.py data/processed/2017-18/issue-490-v3v2-fouls-v1 \
  data/raw/2017-18/issue-25-v1/nbastatsv3_2017.tar.xz data/raw/2017-18/issue-25-v1/nbastatsv3_po_2017.tar.xz
# repeat check / rapm_rows / season_quality / v3_corroboration / flopping for the v3r4 arm
# with issue-490-v3r4-fouls-v1 substituted for issue-490-v3v2-fouls-v1
uv run python scripts/v3_corroboration.py data/processed/2017-18/issue-490-v3v2-fouls-v1 \
  data/processed/2017-18/issue-490-v3v2-fouls-v1-rows \
  --rotations data/raw/corroboration/dev-2026-11-28/billmill/game_rotations_2018.parquet \
  --bentes-pbp data/raw/corroboration/eval-2017-18/bentes/pbp_regular_2018.parquet \
                   data/raw/corroboration/eval-2017-18/bentes/pbp_playoffs_2018.parquet
```

## Limitations and consequences

- **AC1 is not canonical promotion.** The four seasons remain unavailable under ADR-0022 as recorded; `issue-490-rows-v1` is an ADR-0045 experimental cohort. Its playoff gap is carried in coverage, never papered over, and 2002–03 use stays restricted to the longer history. The derived manifests are verified (AC1 above); downstream consumers must still load through `continuous_inputs`, which asserts the restriction.
- **AC2 aggregate agreement is not acceptance.** All 12 games reconcile on score and plus-minus under an independent recomputation (A4), yet 0/12 pass at `f5b7e6a` (A3) and 0/12 under the vocabulary-complete `v3v2` trial — 11/12 now clear vocabulary mapping and fail the identical downstream hard check as their `v2` build (`0041300173` stops earlier at `v3_home_undetermined`). The gap is event-level (order, starters, possession ownership, plus-minus), and closing it by editing events or relaxing checks is expressly out of scope. The twelve stay quarantined and the seasons stay one playoff game short — AC1 is unaffected. One residual gate deserves separate study: `v3_home_undetermined` also blocks a previously accepted control game (`0020300001`), so it is an adapter defect independent of these quarantines, not evidence about them.
- **AC3 falsification confirmed with exact numbers.** The deterministic vocabulary completion moved `v3v2` regular coverage from 43.8% (#163) to 85.69% — comparable to, but slightly below, the #99 order-repair build (86.7%), and below both the naive 92.1% ceiling (79 masked failures surfaced) and the 95% silver floor; regular unresolved stayed at ~0.26% in both arms. 2017–18 therefore stays excluded from silver RAPM while AC1 ships, per the #490 falsification rule. Closing the remaining gap needs the accepted-game unresolved-possessions work package (#163 §6 prerequisites), not more vocabulary.
- **Exposure.** 2017–18 has been read repeatedly (#99, #163, alternate-source audit, now this test). Results on it are development/recovery evidence with `development_exposed` provenance, never fresh validation. The `v3r4` guard finding also means any future pre-2020 V3-only work needs its fallback registered separately; silently widening `CONDITIONAL_YEARS` would change frozen semantics.
- **Unchanged.** ADR-0022 canonical eligibility and its hard limits; ADR-0045's regular-season requirements; ADR-0047's per-season-type staging; ADR-0051's silver gate for this test; every pinned baseline (AC4); the #42 holdout and #44 shadow protocol; no manual event edits and no relaxed checks anywhere in AC1–AC3.
- **Open items / follow-ups.** (1) Stint-split emission for the recovered cohort (deferred design above); no AC requires it. (2) `v3_home_undetermined` adapter gate: affects accepted games too (`0020300001` control); a box-home fallback was not attempted here because the trial was bounded to vocabulary completion. (3) Five `RULE_TYPES` pairs rest on ≤7 joined events; trim only with contrary joined evidence. (4) Bill Mill partitions for 2003/2004/2012/2014 remain undownloaded locally; the #162 audit aggregates for those years were not recomputed (Bentes was, A4).
