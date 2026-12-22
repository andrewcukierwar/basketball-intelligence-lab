# Agent run: market-data contract, ready for a decision

- **Date:** 2026-12-22
- **Status:** Awaiting maintainer approval
- **Related issues:** #784 (follows PR #822; blocks #785–#788)
- **Branch / commit / PR:** `claude/issue-784-approval`. **Do not merge without the maintainer's approval.**

## Objective and authorized scope

Design only: the ADR, the isolated contract and synthetic leakage tests. No real market-informed experiment and no change to ADR-0084 before
the maintainer approves.

## Work completed

- The contract now requires each line to say it is a closing line. Before, an opening line could have passed, which matters if #783 logs them.
- ADR-0093 and the contract page state exactly what merging approves and what stays closed.

## Key decisions and discoveries

- PR #822 already merged the first version as a proposal not in force. This PR is the approval step.
- The approved source and forecast lists stay empty even after merging. #785 needs its own reviewed PR.
- **For the maintainer to judge:** the recommended file's publisher says its open license does not cover the odds.

## Verification performed

| Check | Actual result |
| --- | --- |
| Full tests, ruff, mypy | Pass |
| Review by GPT-6.3 Astra (medium) | Two findings, both fixed: the page contradicted itself on when sources are added, and the join did not recheck the refresh time. A test covers the second. Not re-reviewed |

## Next actions

If approved: unblock #785 and write its protocol. If refused: close #785–#788.
