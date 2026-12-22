# Agent run: lagged-gap regressions and the Market-Aware decision

- **Date:** 2026-12-22
- **Status:** Completed, negative result
- **Related issues:** #787, #788, parent #765
- **Branch / PR:** `claude/issue-787-lagged-features` (#854, protocol and code), `claude/issue-787-results` (results and decision)

## Objective and authorized scope

Finish BIL Market-Aware under ADR-0093 after the maintainer approved #849.

## Work completed

- #787: `bil.market_aware.regressions`, a team-context export, one registered run, and a [report](../research/m12-lagged-features.md).
- #788: `bil.market_aware.decision`, which reads the three sealed forecast files by hash and fits nothing; a [decision report](../research/m12-market-aware-decision.md) and ADR-0095.

## Key decisions and discoveries

- Lines from earlier games add 0.001 to 0.005 points at most. Not adopted, and no prospective test recommended.
- Small later-season gains came mostly from past results and may not be used to change Pure (ADR-0093).

## Verification performed

| Check | Actual result |
| --- | --- |
| Focused tests, ruff, mypy; CI on #854 | Pass |
| Review of #854 (GPT-6.3 Astra, medium) | 3 blockers and 3 nits fixed; re-review found no blockers |
| Review of the results PR (same reviewer) | 2 blockers and 5 nits in the reports, fixed; not reviewed again |
| Registered #787 run and #788 comparison | Complete; private outputs in `bil-frontier-out/787/run1` and `bil-frontier-out/788` |

## Next actions

- Parent #765 has no open work left after this.
- The #783 line logger, burn-ins and freeze still need separate written approval.
