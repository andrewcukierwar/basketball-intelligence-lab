# M12 foundation: v10 reproduction, v6 replay, protocol and scorecards

- **Date:** 2026-12-21 · **Issues:** #766, #767, #768 (parents #763, #764)
- **Branch:** `claude/issue-766-v10-repro`

## Done
- v10 reproduced byte-identically at `3236c12`; timing audit and reproduction note (#766).
- Ten arms and the Ten replayed on exact `Return-EB-v6` minutes and a common head (#767).
- Data tiers, budgets, common game contract and both scorecards, fixed before any Plus or
  Pure candidate is scored (#768).

## Findings
- On equal minutes and context the Ten scores 13.776 against v10's 13.706.
- Most selected injury reports are stamped exactly at T−30; live delivery is unproven.

## Verification
`ruff check`, `ruff format --check`, `mypy src` and `tests/test_m12_frontier.py` pass. The
runs are `retrospective_exposed`; no market input; no frozen module edited.

## Private outputs (not committed)
`/Volumes/Mini SSD/bil-frontier-out/`: `env.sh`, `reference/` (copy of the #536 fixture),
`shared/shared.pkl`, `766/`, `767/`.

## Next
#769–#778, then #779, #780, #781.
