# V2-free event path: revision 3, semantic and tiered validation

**Registration:** [#133](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/133) under [ADR-0044](../DECISIONS.md#adr-0044--tiered-evidence-policy-and-semantic-validation-for-v2-free-sources). This protocol is committed and independently reviewed before any 2025–26 event, liveData or corroboration value is read.

- **Registration commit.** The last commit to change this file before the first evaluation run. All runs start from that commit with a clean tracked tree. The run log records its hash and this file's SHA-256.
- **Frozen files.** This file and `src/bil/data/pilot_v3_events.py`, which is unchanged since revision 2 (`v3-live-events-2`). Also frozen: `src/bil/data/pilot.py`, `pilot_check.py`, `pilot_sources.py` (including the conditional 2025 pins), `rapm_rows.py`, `season_quality.py`, `scripts/season_quality.py`, `scripts/v3_semantic_flopping.py`, `scripts/v3_corroboration.py` and `scripts/v3_r3_verdict.py`. A later change to any of them is a deviation and is reported with the result.

**Classification.** Development of the rule and the comparators used only 2023–24 and 2024–25, which were already exposed. The 2025–26 evaluation cohort is a new evaluation of a data-pipeline component (Experimental). It is not model evidence. 2025–26 outcomes were exposed by the box-only #42 report, so any later model use of these rows is retrospective. It needs its own registration (#166).

## 1. What changes from revision 2

- **The adapter is unchanged.** Revision 2's `v3-live-events-2` maps `('Foul', 'Flopping')` to a non-unsportsmanlike technical `(6, 12)` and applies the class-preserving fallback. It is not retuned.
- **L8 is replaced by a semantic test.** Revision 2 failed L8 because V2 codes flopping as foul action 32, which pbpstats 1.3.11 does not classify. Revision 3 instead tests the documented NBA rule directly. Flopping is a non-unsportsmanlike technical foul: the opponent shoots one free throw, and play resumes with the team that had control. ([League rule](https://official.nba.com/nba-board-of-governors-approves-in-game-flopping-penalty-and-expanded-use-of-coachs-challenge/), Documented.) For possessions, the consequences are:
  - one foul event, credited to the flopper's team;
  - one opponent free throw at the same clock;
  - its points go to no possession (`unassigned_dead_ball`, the same as other technical free throws);
  - no possession boundary is created;
  - no stint break is created except at a substitution.
- **Same-clock clusters.** Clusters with another foul at the same clock, or with no free throw (offsetting technicals or a call changed on replay), cannot be held to every property. They are classified and checked only for non-contradiction (`scripts/v3_semantic_flopping.py`). A flop with no free throw and no explanation is a failure.
- **V2 agreement is no longer required.** There is no V2 for 2025–26. Hard reconciliation, rule semantics and corroboration by separate implementations (ADR-0044 tier T2) replace V2 agreement.

## 2. Development evidence (2023–24 and 2024–25, exposed)

| Check on the revision-2 builds `issue-133-v2` | 2023–24 | 2024–25 |
| --- | ---: | ---: |
| Flopping actions in accepted games: standard / concurrent foul / offset or replay | 63 / 14 / 1 | 13 / 4 / 0 |
| Semantic flopping failures | 0 | 0 |
| C1 lineup agreement with Bill Mill rotations, compared share | 99.994%, 99.99% | 99.996%, 99.999% |
| C2 ownership agreement with Bentes, matched share | 99.994%, 95.2% | 99.996%, 95.1% |
| C2 event-lineup agreement with Bentes | 99.998% | 99.998% |
| #138 control conflicts, accepted possessions | 0 | 3 (none modeled) |
| Possessions per accepted game, single-lineup share | 196.6, 87.4% | 197.6, 87.1% |
| Games with any contradiction, maximum per game | 36, 2 | 24, 2 |

- **Calibration on canonical V2.** Run on the canonical V2-built 2023–24 data (`issue-52-v1` / `issue-93-v1`), the same comparators gave 99.992% C1, 99.994% C2 ownership and 99.995% C2 lineup. So the V3 path matches canonical quality on these measures. This is the compatibility evidence ADR-0044 asks for before any canonical promotion.
- **Development inputs.** Bill Mill `game_rotations` seasons 2024 and 2025, and Bentes `pbp` regular and playoff 2024 and 2025. Retrieved 2026-11-28 into private storage, `data/raw/corroboration/dev-2026-11-28/`, with `SHA256SUMS` recorded there. `game_rotations` 2024 matches the #160 pin `6813ca6c…`, and Bentes `pbp_regular_2024` matches `dc906c2d…`.
- **Limits chosen after development.** The limits below were set after these development values were seen. No 2025–26 value was used.

## 3. Evaluation cohort and inputs (2025–26)

- **Exposure before registration.** No 2025–26 V3, liveData or corroboration value has been read.
  - The six shufinskiy archive files were hashed while streaming, without being saved or parsed.
  - The three corroboration files were downloaded and hashed. Only their parquet schemas were read, to confirm the comparator's columns exist; Bentes's 2025–26 tables also carry `foul_drawn_person_id`.
  - The 2025–26 box logs (`r1-v1`) were used by the box-only #42 report.
- **Pinned inputs.** All are SHA-256 with bytes.
  - shufinskiy archive, revision `46488f0`:

    | File | SHA-256 | Bytes |
    | --- | --- | ---: |
    | `nbastatsv3_2025` | `790a01ea…940671` | 8,967,164 |
    | `nbastatsv3_po_2025` | `22f84793…70852c` | 614,224 |
    | `cdnnba_2025` | `a5d1bed3…839339` | 19,290,552 |
    | `cdnnba_po_2025` | `3a633c7f…828f0a` | 919,392 |
    | `shotdetail_2025` | `dcb6c29e…6d33c` | 2,825,192 |
    | `shotdetail_po_2025` | `3c7cf568…ede34` | 191,764 |
  - Box logs, Bill Mill season 2026: team `78cb539a…`, player `df9cd24a…` (the #42 `r1-v1` pins).
  - Corroboration, in private storage at `data/raw/corroboration/eval-2025-26/`:
    - Bill Mill `game_rotations` season 2026: `8c9038a6…796b44`, 591,629 bytes.
    - Bentes `pbp_regular_2026`: `b89e4fb2…608c0e`, 20,404,823 bytes, release asset 582062741.
    - Bentes `pbp_playoffs_2026`: `9c0bcbed…702646e`, 1,497,344 bytes, release asset 582060654.
- **Conditional season.** Code refuses 2025 unless the explicit conditional opt-in (`--conditional-v3`) is given. Under the opt-in, it requires `--event-source v3` and marks every output `conditional_research: ADR-0044`.

## 4. Runs and limits

For each season type, into new directories, from the registration commit:

1. `pilot capture` for 2025 with the conditional opt-in, as snapshot `issue-133-r3-v1`. The pins must verify.
2. `pilot build --event-source v3`, conditional, with default flags as in revision 2, as build `issue-133-r3-v1`.
3. `pilot check` on that build.
4. `rapm_rows` in the canonical variant, conditional, as row set `issue-133-r3-v1-rows`.
5. `scripts/season_quality.py --run-checks --conditional-v3` on the build.
6. `scripts/v3_semantic_flopping.py` on the build and both 2025 V3 archives, regular season and playoffs, in one run.
7. `scripts/v3_corroboration.py` on the build, the row set and the pinned corroboration files.
8. `scripts/v3_r3_verdict.py`, which encodes the limits. Its verdict is the result. Where this table and the script differ, the script decides, and the difference is reported.

All limits must hold for 2025–26.

| ID | Limit |
| --- | --- |
| R1 | Every `check` invariant passes. That includes final and period scores, player minutes within tolerance and exact plus-minus against the box, lineup identity, contiguous stints and ordered possessions. |
| R2 | No ADR-0022 hard failure: at least 97% of expected games accepted per season type, and at most 0.1% unresolved possessions. |
| R3 | #138 decisive-control conflicts are at most 0.01% of accepted possessions. Every modeled conflict is quarantined. |
| R4 | Zero semantic flopping failures in accepted games, and every V3 flopping action in an accepted game matches a build event. |
| R5 | C1 compares at least 99% of accepted positive-span single-lineup possessions, with lineup agreement of at least 99.9%. Possessions in games absent from the rotation file count in the denominator. |
| R6 | C2 matches at least 90% of unique decisive-event keys, with ownership agreement of at least 99.9% and event-lineup agreement of at least 99.9%. |
| R7 | Accepted possessions per game within 187.2–207.0 (±5% of the development mean, 197.1). Single-lineup share of accepted possessions within 80–92%. |
| R8 | ADR-0044 T2 games are at least 97% of expected games per season type. |

### Tiering and quarantine

Every accepted possession that C1 or C2 contradicts is quarantined, and so is every modeled #138 conflict. Quarantined keys are listed and digest-pinned in the verdict output.

| Tier | Definition | Use |
| --- | --- | --- |
| T4 | Any hard check fails, or the build quarantines the game. | Excluded |
| T3 | Accepted, but more than 3 contradictions in the game, missing from either corroborating source, or containing a semantic flopping failure. | Excluded from the conditional rows |
| T2 | All other accepted games. | Conditional row set, minus the quarantined possessions |

No 2025–26 game reaches T1: no rights-cleared, independently captured stream has been qualified (ADR-0044).

## 5. Outcome rules

- **All pass.** The V3 path is adopted for 2025–26 into the separately versioned conditional research pipeline: T2 games minus quarantined keys, evidence tier `conditional_t2`.
  - #166 may then register its retrospective replay on those rows.
  - Canonical promotion and any change to #42 or #44 need separate review and approval.
- **Any fail.** The failure is reported and the path is not adopted for 2025–26. Revision 2's frozen adapter is not retuned on 2025–26. A later attempt needs a new registration on an unexposed cohort, for example 2026–27 games after their capture.
- **Single shot.** The verdict of the first complete run stands. A crash before an output file is written allows a rerun at the same commit, which is reported. A failed `check` is a result (R1), not a crash.

**Residual risk (Inferred).**
- **Shared lineage.** All three corroborating sources derive from NBA feeds. They can catch implementation errors in BIL's reconstruction, but not errors in the shared NBA upstream (ADR-0044 T2, not T1).
- **Mutable release assets.** Bentes's assets can be replaced, so the protocol pins bytes rather than URLs.
- **C2 coverage gap.** C2 compares about 95% of decisive events. Unmatched events, mostly same-clock duplicates, are not corroborated.
