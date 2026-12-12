# Agent run: Offline paired minutes loss

- **Date:** 2026-12-12
- **Status:** Scoring arithmetic awaiting review. Enrollment blocked.
- **Related issues:** #544 (partial), #542, #543, #540
- **Branch / commit / PR:** codex/m12-544 from 4303162, integration PR to follow

## Objective and authorized scope

Isolate and test the [protocol §6](../research/m12-minutes-protocol.md)
primary calculations using synthetic pairs. No trial dates, prospective
registration, live activity, outcomes or decisions.

## Work completed

Added bil.evaluation.m12_minutes_loss and tests for player union, overtime,
unequal team sizes, fallback, equality of game weights, week boundaries,
bootstrap draws, invalid inputs and duplicate games. The caller must supply
verified complete actuals and emitted predictions for both teams, dated by
the registered Eastern schedule. Paired games alone cannot establish coverage.

## Key decisions and discoveries

Use proportional and role positives plus actual participants. A player with
only zeros contributes nothing to the denominator. Keep uncapped #170
fallbacks. Average squared error within team and across games before taking
the square root. The interval resamples clusters but keeps each sampled game
equally weighted. Nonparticipant counts are diagnostics, never evidence
of a late scratch without separately timed status records.

## Verification performed

With PYTHONPATH=src and the main virtual environment:

| Check | Actual result |
| --- | --- |
| python -m pytest -q tests/test_m12_minutes_loss.py tests/test_availability_role_minutes.py | 29 passed |
| mypy src/bil/evaluation/m12_minutes_loss.py | clean |
| ruff check . and ruff format --check . | clean |

## Blockers and remaining risks

No rolling current-season #484 qualification, independent external witnesses
or enrollment authorization. No scoring on real or prospective games.

## Next actions

Keep #544 open. After review and readiness checks, join the signed, eligible
three-arm records to verified #538 labels, account for every expected game,
test secondary game mapping and slices, then obtain separate registration
approval before any prospective enrollment.
