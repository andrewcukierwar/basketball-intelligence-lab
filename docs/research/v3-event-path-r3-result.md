# V2-free event path, revision 3: 2025–26 result

[#133](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/133), 2026-11-28. This is the single-shot evaluation of the [revision-3 protocol](v3-event-path-protocol-r3.md) under ADR-0044. Experimental, data-pipeline evidence only.

**Verdict: FAIL on R2. The V3 path is not adopted for 2025–26.** The frozen revision-2 adapter does not map a V3 action type that is new in 2025–26. As a result, 804 games are quarantined as `v3_unmapped_action`. Every other measured limit holds on the games that were accepted.

## Run record

- **Commits.** Registration commit `af70ad5d15f14c3e545b055e752eafba369c5309`, the squash merge of #188. All runs used a clean detached worktree at that commit. The protocol file's SHA-256 is `be4a282e6d2fe8c21c567ec5673c7ce969cd457230fbd03bcab8607b95245c24`.
- **Order and inputs.** Runs 1–5 ran in order on 2026-11-28 from 12:08 to 12:09 EST. All pins verified at capture, and the corroboration files matched their registered SHA-256 values before the run.
- **Outputs, private.** Snapshot `data/raw/2025-26/issue-133-r3-v1`. Build `data/processed/2025-26/issue-133-r3-v1` (manifest SHA-256 `75702c27…`). Rows `issue-133-r3-v1-rows` (manifest `ea493464…`, 81,930 model rows). Flopping and corroboration JSON are stored beside the build.

| Limit | Result | Value |
| --- | --- | --- |
| R1, hard invariants (run 3) | Pass | 26 of 26 checks |
| R2, ≥97% accepted per season type; ≤0.1% unresolved | **Fail** | Regular 448 / 1,230 (36.4%); playoffs 32 / 85 (37.6%). Unresolved 54 of 95,862 (0.056%) |
| R3, #138 conflicts ≤0.01% | Pass (diagnostic) | 0 control conflicts |
| R4, flopping semantics | Pass (diagnostic) | 22 V3 flops in the archives; 6 in accepted games, all matched, 0 failures |
| R5, C1 vs Bill Mill rotations | Pass (diagnostic) | 99.9988% compared; agreement 99.9988% (1 of 81,566 disagrees) |
| R6, C2 vs Bentes | Pass (diagnostic) | Matched 95.4%; ownership 99.996%; event lineups 99.999% |
| R7, R8 | Not evaluated | Run 5 crashed, so the verdict script (run 8) could not run. R8 cannot pass, because T2 games are bounded by accepted games (37%) |

## Cause

- **The new action.** Every one of the 804 `v3_unmapped_action` quarantines (776 regular, 28 playoff) has the same unmapped action: `('Heave', 'Team Field Goal Attempt')`.
- **Rule change (Inferred).** For 2025–26 the NBA began recording some end-of-period heaves as team attempts rather than player field goal attempts. Earlier seasons have no such action, so development on 2023–25 could not reveal it.
- **Remaining quarantines.** The other quarantines are ordinary: 25 games missing from liveData, 27 with unresolved possessions, and a few single-game reasons.

## Deviations, reported as required

- **Run 5 crashed before writing any file.** `src/bil/data/season_quality.py:163` raises `TypeError`, because a score margin is null in this build. The protocol allows a rerun at the same commit after such a crash. A rerun would fail the same way, and changing a frozen file is a deviation, so run 5 was not rerun. R2 is read directly from the run-2 build manifest's coverage, which is the count R2 is defined on.
- **Runs 6 and 7 ran separately.** They do not depend on run 5. They ran afterwards at the same commit and clean tree, as registered. Their results are diagnostics only.

## Consequences

- **No adoption.** Under protocol §5, the path is not adopted for 2025–26, and the frozen adapter is not retuned on 2025–26 data.
  - 2025–26 V3 and corroboration values are now exposed, so 2025–26 can only be development evidence for a revised adapter (ADR-0044).
  - #166 stays blocked.
- **Next attempt.** A revision-4 adapter needs to map the heave action and test it on 2025–26 as development data. It then needs a new registration on an unexposed cohort, for example 2026–27 games after capture.
- **Separate defect.** The `season_quality` null-margin crash is a defect to fix on its own.
- **Unchanged.** The box-only #42 shadow protocol and canonical eligibility.
