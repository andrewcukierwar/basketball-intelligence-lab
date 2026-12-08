# Agent run: published BPM agreement audit (#339)

- **Date:** 2026-12-08
- **Status:** Complete, pending review and merge
- **Related issues:** #339 (parent #335; spec #336; ratings #337 and #414)
- **Branch / PR:** `claude/issue-339-bpm-audit`; PR to follow

## Objective and authorized scope

Compare BIL's descriptive BPM, OBPM, DBPM and VORP with Basketball-Reference's published values, using the maintainer-supplied table. Report MAE, maximum difference and correlation. Attribute the discrepancies without tuning anything.

## Work completed

- `scripts/bpm_manual_audit.py` joins the private table (`data/raw/external/bpm/manual-audit-sample.csv`, 210 rows) to the `bpm-rating-v4` `bpm2` season and stint files.
  - It writes aggregates only to `docs/research/bpm-manual-audit-v1.json`.
  - `--show` prints player rows to the terminal and saves nothing.
- `tests/test_bpm_manual_audit.py` (3 tests): baseline-shift recovery, the aggregate-only statistics, and team-code relocations.
- New section in `docs/research/bpm-validation.md`: "Published BPM agreement audit (#339)". The gaps-report rows for Unknowns 2 and 11 and for published agreement are updated, and a pointer is added in `bpm-methodology.md` §1.

## Key findings

- **Agreement:** clean full-season BPM MAE 0.37, maximum 1.26, correlation 0.995, n = 164. Minutes match within 9.
- **Falsification:** the 0.3 test fired (51% of clean rows exceed it). The diagnosis:
  - About 60% of the squared difference is usage-shaped and enters through the adjusted-points term. BPM and OBPM imply the same shift (0.0493 and 0.0492), which probably points to baseline B (Unknown 1). **This shift is not adopted.**
  - The residual (MAE 0.24) is unexplained. Candidate causes are game-level summation, Unknown 3 and the possession estimator. Possession reconciliation is filed as #433.
  - No formula defect was found, so the rating code is unchanged.
- **Review fix:** the audit's box data was not filtered to regular-season games, which inflated multi-team stint VORP. The filter now matches `rating.py`, and a self-check confirms that stint VORP sums to season VORP.
- **New S8 detail:** B-Ref's post-1985 BPM is the sum of game-level values (S8 "Coverage"). Spec §1 had listed game-level BPM as out of scope but had not tied it to the #339 differences.

## Verification

| Check | Result |
| --- | --- |
| `pytest -q` (full suite) | 1420 passed, 4 skipped |
| `ruff check`, `ruff format --check`, `mypy src` | Pass |
| Audit run on v4 | 210 of 210 rows matched |
| Independent review (Opus, high effort) | Two blockers: the regular-season filter, and overstated attribution wording. Both fixed. |

## Risks and follow-ups

- The possession reconciliation (NBA possessions vs B-Ref's box estimate) was not run. It is filed as #433.
- The implied ΔB must not inform `bpm-freeze-v2` (#414). Any change to B needs a rationale that does not use published BPM.
- The table is larger than #339's suggested 15–25 player-seasons. It was supplied by the maintainer, and only aggregates are committed.
