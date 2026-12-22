# Agent run: learned minutes for v10

- **Date:** 2026-12-22
- **Status:** Completed, pending merge
- **Related issues:** #835 (follows #793 and #833, parent #763)
- **Branch / commit / PR:** `claude/issue-835-minutes`

## Objective and authorized scope

Test whether learning expected minutes from absence risk improves v10. Offline, no odds as inputs.

## Work completed

- Protocol first, then `m12_expected_minutes.py`, tests and `docs/research/m12-expected-minutes.md`. `m12_early.py` was split so any minutes can be
  run through v10; its 30-minute and 24-hour outputs are unchanged.

## Key decisions and discoveries

- Minutes improve in every season. Margins do not, at 30 minutes or 24 hours. v10 stays.

## Verification performed

| Check | Actual result |
| --- | --- |
| Base runs against #833 | margins within 1e-9 (enforced) |
| Full tests, ruff, mypy | Pass |
| Review by GPT-6.3 Astra (medium) | One blocker: a v10 scale factor kept the old minutes. Fixed and rerun as run2; not re-reviewed |

- **Private outputs:** `bil-frontier-out/835/run2`.

## Next actions

Try the learned minutes in the player stat lines (#792).
