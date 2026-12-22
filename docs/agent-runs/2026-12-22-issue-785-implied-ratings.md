# Agent run: market-implied ratings and disagreement monitor

- **Date:** 2026-12-22
- **Status:** Completed
- **Related issues:** #785, #784, #783, parent #765
- **Branch / PR:** `claude/issue-785-implied-ratings` (#850, protocol and code), `claude/issue-785-results` (results)

## Objective and authorized scope

The maintainer approved #848 and #849, asked for #785 next, and authorized one fast-forward of the main checkout.

## Work completed

- Merged #848 and #849. Fast-forwarded the main checkout to `5b38b2b1` after its environment passed the sealer check. Untracked files unchanged.
- Added `bil.evaluation.m12_pure_export` and, in `bil.market_aware`, `importer`, `ratings`, `monitor` and `study`.
- Registered one source and one v10 snapshot. One run; see the [report](../research/m12-implied-ratings.md).

## Key decisions and discoveries

- Listed start times run about 11 minutes before real tips, so 85% of quotes looked late. Tip-off now comes from play-by-play clocks.
- 14 games had event clocks from corrections made a day later. The dry run with made-up lines caught this before any price was read.
- **The live jobs do not import the main checkout.** `availability-170-daily` and `capture-*` use its `.venv`, but run frozen code copies under
  Application Support. The #709 and #721 handoffs say otherwise. A merged live fix needs its copy reinstalled, with maintainer approval.

## Verification performed

| Check | Actual result |
| --- | --- |
| Full tests, ruff, mypy, CI on #850 | Pass |
| Review of #850 (GPT-6.3 Astra, medium) | 5 blockers and 3 nits fixed; the re-review left 1 blocker and 1 nit, fixed but not reviewed again |
| Accuracy check of the report (same reviewer) | Numbers correct; three overclaims reworded |
| Registered run | Pass; forecasts, monitor and results in private `bil-frontier-out/785/run1` |

## Blockers and remaining risks

All history is retrospective. Two filter settings sit on the edge of their grid. The archive cannot show whether a publisher corrected an old line.

## Next actions

#786, then #787 and #788. The #783 line logger, burn-ins and freeze still need separate written approval.
