# Agent run: injury reports back to 2018, reasons and severity

- **Date:** 2026-12-24
- **Status:** Reviewed and approved
- **Related issues:** #937, #669, #835, tracker #947
- **Branch:** `claude/issue-937-injuries`

## Objective and authorized scope

Join the injury report sources of 2018-19 to 2025-26 in one ledger with ids, and test reasons, severity and a separate availability model on
minutes and margins. No live or sealed input was changed.

## Work completed

- `bil.data.injury_unified` builds the ledger (`data/processed/injury-unified-v1`, 2.4 million rows).
- `bil.evaluation.m12_absence_reasons` runs #835's harness with five new arms, under a protocol committed first.

## Key decisions and discoveries

- ADR-0128, with the numbers in [the results](../research/absence-reasons-937.md).
- Most rows "without an id" in the issue are teams that had not submitted a report.
- The PDF set lacked 719 reports, and 388,939 rows had old severity tiers. Both were found by comparing with the harness, before scoring.

## Verification performed

| Check | Actual result |
| --- | --- |
| Rows without an id | At most 0.12% in every season |
| Statuses the v10 harness reads | All 88,188 at 30 minutes and all but two of 59,940 at 24 hours are in the ledger |
| #835's `base` and `trees` | Reproduced to 1e-9 |
| First review (Astra 6.3, medium) | Four blockers: submission states mixed two match-ups, a 2026-27 list was read, one team keeps v10's minutes against the protocol, and a wrong sentence on training. Fixed or disclosed |

## Blockers and remaining risks

- The reasons are tested on v10's own minutes, not on #170's model.

## Next actions

- Add the reason inputs when a minutes model is next trained, under its own protocol.
