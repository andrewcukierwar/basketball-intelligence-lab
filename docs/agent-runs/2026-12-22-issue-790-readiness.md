# Agent run: multi-head readiness gates

- **Date:** 2026-12-22
- **Status:** Awaiting review
- **Related issues:** #790 (parent), #791–#796 (done), #49 and #797–#804 (untouched)
- **Branch / commit / PR:** `claude/issue-790-readiness`

## Objective and authorized scope

Close #790: check the shared rules across the six finished heads and write the gates each M13 slice must pass. No M13 work.

## Work completed

- `docs/research/m12-heads-readiness.md`: status, shared rules and gates. No new numbers were computed; all come from the head reports.

## Key decisions and discoveries

- Gate sizes (eight weeks, 300 games, 95% coverage) reuse #283's registered minimum. They are proposals until a slice is approved.

## Verification performed

| Check | Actual result |
| --- | --- |
| Numbers against each head's report | Pass, by reading |
| Review by GPT-6.3 Astra (medium) | Six blockers, all wording or gate fit; fixed, not re-reviewed |
| Tests | Not run locally; documentation only |

## Next actions

Maintainer: approve or change the gates when choosing the first M13 slice.
