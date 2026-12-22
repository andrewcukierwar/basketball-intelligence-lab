# Agent run: opponent, form and home court in the stat lines

- **Date:** 2026-12-22
- **Status:** Completed, pending merge
- **Related issues:** #845 (follows #837)
- **Branch / commit / PR:** `claude/issue-845-line-context`

## Objective and authorized scope

Test three simple inputs in the player stat lines. Offline, no odds or published ratings.

## Work completed

- Protocol first, then `m12_line_context.py`, tests and `docs/research/m12-line-context.md`.

## Key decisions and discoveries

- `all` passes and is the new offline choice for stat lines: about 0.2% lower CRPS, in every season. The opponent gives nearly all of it.
- A first draft of the opponent input sized its prior from today's actual minutes. It was caught before any run, and a test now guards it.

## Verification performed

| Check | Actual result |
| --- | --- |
| #837's CRPS and RMSE, every stat, period and season | reproduced within 1e-9 (enforced) |
| Full tests, ruff, mypy | Pass |
| Review by GPT-6.3 Astra (medium) | No leakage or calculation problem. One rounding error in the report, fixed; its suggested formula test added |

- **Private outputs:** `bil-frontier-out/845/run1`.

## Next actions

The simulator could take these lines. The expected gain is small.
