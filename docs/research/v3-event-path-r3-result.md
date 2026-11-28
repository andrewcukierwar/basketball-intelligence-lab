# V2-free event path, revision 3: 2025–26 result

[#133](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/133), 2026-11-28. This is the single-shot evaluation of the [revision-3 protocol](v3-event-path-protocol-r3.md) under ADR-0044. Experimental, data-pipeline evidence only.

**Verdict: FAIL on R2. The V3 path is not adopted for 2025–26.** The frozen revision-2 adapter does not map a V3 action type that is new in 2025–26. As a result, 804 games are quarantined as `v3_unmapped_action`. Every other measured limit holds on the games that were accepted.

## Run record

- **Commits.** Registration commit `af70ad5d15f14c3e545b055e752eafba369c5309`, the squash merge of #188. All runs used a clean detached worktree at that commit. The protocol file's SHA-256 is `be4a282e6d2fe8c21c567ec5673c7ce969cd457230fbd03bcab8607b95245c24`.
- **Order and inputs.** Runs 1–5 ran in order on 2026-11-28 from 12:08 to 12:09 EST. All pins verified at capture, and the corroboration files matched their registered SHA-256 values before the run.
- **Directories.** §4 says "for each season type, into new directories". As in revision 2, one new snapshot, build and row set covers both season types. The pilot pipeline builds regular season and playoffs together and reports them separately. No directory was reused.
- **Outputs, private.** Snapshot `data/raw/2025-26/issue-133-r3-v1`. Build `data/processed/2025-26/issue-133-r3-v1` (manifest SHA-256 `75702c27…`). Rows `issue-133-r3-v1-rows` (manifest `ea493464…`, 81,930 model rows). Flopping and corroboration JSON are stored beside the build.

| Limit | Result | Value |
| --- | --- | --- |
| R1, hard invariants (run 3) | Pass | 26 of 26 checks |
| R2, ≥97% accepted per season type; ≤0.1% unresolved | **Fail** | Regular 448 / 1,230 (36.4%); playoffs 32 / 85 (37.6%). Unresolved 54 of 95,862 (0.056%) |
| R3, #138 conflicts ≤0.01% | Pass | 0 control conflicts |
| R4, flopping semantics | Pass | 22 V3 flops in the archives; 6 in accepted games, all matched, 0 failures |
| R5, C1 vs Bill Mill rotations | Pass | Compared 81,566 of 81,567 (99.9988%; 1 ambiguous instant, 0 games absent from the rotation file). Agreement 99.9988% (1 of 81,566 disagrees) |
| R6, C2 vs Bentes | Pass | Matched 95.4%; ownership 99.996%; event lineups 99.999% |
| R7, possessions per game and single-lineup share | Pass (hand-computed) | 94,988 accepted possessions in 480 games, 197.9 per game (limit 187.2–207.0). Single-lineup share 81,930 / 94,988 = 86.3% (limit 80–92%) |
| R8, T2 ≥97% per season type | **Fail** (bound) | T2 games are a subset of accepted games, so at most 36.4% regular and 37.6% playoffs |

The verdict script (run 8) could not run, because it reads run 5's output. The R1–R8 values above are computed by hand from the same build, row set and comparator outputs, using the script's formulas (`scripts/v3_r3_verdict.py`), and are Experimental. No script verdict exists to override them.

## Cause

- **The new action (Documented from the quality issues).** Every one of the 804 `v3_unmapped_action` quarantines (776 regular, 28 playoff) has the same unmapped action: `('Heave', 'Team Field Goal Attempt')`.
- **Rule change (Inferred).** For 2025–26 the NBA began recording some end-of-period heaves as team attempts rather than player field goal attempts. Earlier seasons have no such action, so development on 2023–25 could not reveal it.
- **Remaining quarantines (Documented from the build manifest).** The other 31 quarantined games (6 regular, 25 playoff) are ordinary: 25 missing from liveData, 2 parser errors, and one each of invalid lineup size, plus-minus mismatch, box-final mismatch and unpaired substitution. Separately, 27 accepted games carry the 54 unresolved possessions.

## Deviations, reported as required

- **Run 5 crashed before writing any file.** `src/bil/data/season_quality.py:163` raises `TypeError`, because a score margin is null in this build.
  - **Rerun.** §5 allows one rerun at the same commit after such a crash. It ran at 12:15 EST from the same clean worktree, into the new directory `issue-133-r3-v1-quality-rerun1`, because the first run had already created its output directory. It crashed with the same `TypeError` and wrote no file.
  - **No fix.** Changing a frozen file would be a deviation, so run 5 has no complete output.
  - **Consequence.** R2 is read from the run-2 build manifest's coverage, which is the count R2 is defined on. The verdict is FAIL whatever the remaining script checks would show, because R2 and R8 fail on counts the script cannot change.
- **Runs 6 and 7.** They do not depend on run 5 and ran afterwards at the same commit and clean tree, as registered.

## Consequences

- **No adoption.** Under protocol §5, the path is not adopted for 2025–26, and the frozen adapter is not retuned on 2025–26 data.
  - 2025–26 V3 and corroboration values are now exposed, so 2025–26 can only be development evidence for a revised adapter (ADR-0044).
  - #166 stays blocked.
- **Next attempt.** A revision-4 adapter needs to map the heave action and test it on 2025–26 as development data. It then needs a new registration on an unexposed cohort, for example 2026–27 games after capture.
- **Separate defect.** The `season_quality` null-margin crash is a defect to fix on its own.
- **Unchanged.** The box-only #42 shadow protocol and canonical eligibility.
