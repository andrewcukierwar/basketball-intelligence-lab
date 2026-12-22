# Agent run: prior history for the M12 v2 rating

- **Date:** 2026-12-22
- **Status:** Reviewed; waiting for the maintainer to approve the merge
- **Related issues:** #699 (parent #666), #684
- **Branch / commit / PR:** `claude/issue-699-prior-history`

## Objective and authorized scope

Answer #699's three questions under a new protocol. No change to the enrolled config, live jobs or v10.

## Work completed

- Protocol committed first, then `src/bil/evaluation/m12_prior_history.py`, tests and `docs/research/m12-prior-history.md`.
- #684's module is imported and not edited. Its prior-weight constant is changed inside a context manager only.

## Key decisions and discoveries

- Chosen on 2014-15 to 2020-21, which #684 never used to choose.
- A longer residual window (Y−3) and more shrinkage (4000) win. Prior end and residual start move together, so the cause is not separated.
- `start_1` has no 2025-26 score, because #684's season targets stop at 2022-23. This was found during the run, after the other
  seasons were scored, and does not touch the choice.

## Verification performed

| Check | Actual result |
| --- | --- |
| Focused tests, ruff, mypy | Pass |
| Review by GPT-6.3 Astra (medium) | Four findings. Selection code, attribution and wording fixed, not re-reviewed; no number or choice changed |

- **Private outputs:** `bil-frontier-out/699/run1`.

## Blockers and remaining risks

The maintainer parked #699 on 2026-12-15 until after the 2027-01-01 trial. The lead missed that until review, so this work ran
early. Nothing enrolled or live was touched. The PR stays unmerged until the maintainer decides.

## Next actions

Use Y−3 and 4000 in any later version of #684's model. Earlier starts are untested.
