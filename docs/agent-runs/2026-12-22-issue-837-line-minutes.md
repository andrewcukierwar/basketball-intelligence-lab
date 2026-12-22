# Agent run: learned minutes in the player stat lines

- **Date:** 2026-12-22
- **Status:** Completed, pending merge
- **Related issues:** #837 (follows #792 and #835)
- **Branch / commit / PR:** `claude/issue-837-line-minutes`

## Objective and authorized scope

Test whether better expected minutes improve the #792 stat lines. Offline, no odds or published ratings.

## Work completed

- Protocol first, then `m12_line_minutes.py`, tests and `docs/research/m12-line-minutes.md`. Status lines updated in the #792 report and the readiness page.

## Key decisions and discoveries

- Minutes learned only from players who appeared improve every stat in every period and are the new offline choice.
- They assume the player appears, so they cannot be summed into team totals. The simulator still uses #792's means.

## Verification performed

| Check | Actual result |
| --- | --- |
| #792's saved CRPS and RMSE, all stats, 2021-22 on | reproduced within 1e-9 (enforced) |
| Rescore after adding the export | identical |
| Full tests, ruff, mypy | Pass |
| Review by GPT-6.3 Astra (medium) | No defect in code or results. It asked whether the monthly cutoff also covers inputs: it covers fitting only, now stated in the protocol. Added its suggested check on the input file |

- **Private outputs:** `bil-frontier-out/837/run1` (`minutes.npz`, `results.json`, `lines.csv`).

## Next actions

Test whether the simulator gains from better minutes.
