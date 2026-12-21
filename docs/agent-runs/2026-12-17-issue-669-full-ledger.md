# Agent run: #669 full historical injury ledger after the maintainer fetch

- **Date:** 2026-12-17
- **Status:** Awaiting review
- **Related issues:** #669. Earlier run: [2026-12-15 handoff](2026-12-15-issue-669.md), PR #711.
- **Branch / commit / PR:** `claude/issue-669-full-ledger`; the PR is linked from #669.

## Objective and authorized scope

The maintainer ran the official-host fetch (ADR-0082) on 2026-12-16 and 2026-12-17 and asked Claude to review the result. The remaining #669 acceptance items are game-date coverage, a player join rate of at least 95% and the missing/malformed audit, now over all seasons.

## Work completed

- **Checked the store receipts.**
  - All 22,300 planned official URLs ended in a terminal outcome: 22,270 `stored` and 30 `not_published`, with 0 failures.
  - 14,365 downloads are byte-identical to the independent SHA-256 manifest, 0 mismatch it, and 7,905 had no manifest entry.
  - The store now holds 34,438 PDFs.
- **Built and audited** the full ledger `data/processed/injury-ledger-669/full-v6` (private), from receipts SHA-256 `e8079e40…`. An earlier full build, `full-v5`, exposed the defect below.
- **Fixed the printed game-time rule** in `bil.data.injury_history._game_time`. Reports print tips without AM/PM, and `11:xx` had been read as 11 AM. From 2025–26 the league schedules 11:00 PM ET tips: all 18 games printed `11:00` tipped at 23:00 ET per ESPN, and all 25 printed `12:xx` at noon. `11:xx` is now PM. This corrected `published_before_tip` and `minutes_before_printed_tip` for those games. Tip disagreements with ESPN fell from 32 to 14.
- **Corroborated against SportsDataverse** for all six seasons. The 2022, 2026 and 2027 parquet files were downloaded from the CC BY 4.0 GitHub release on 2026-12-17; the 2023–2025 files are the ones retrieved on 2026-12-15.
- **Updated the docs:** the [research record](../research/injury-backfill-669.md) (status, full audit, corroboration, clock observations, limitations, and a consumer note that schedule-derived columns are hindsight labels, never features) and the [data-sources](../data-sources.md) row.

## Key decisions and discoveries

- **Coverage (Documented).**
  - Every scheduled game date in 2021–22 to 2025–26 has a pre-tip report, play-in and playoffs included.
  - Every scheduled game does too, except BOS@NYK on 2023-10-25. None of that day's 31 official reports lists it; the source left it out.
  - 2026-10-20 to 2026-11-27 is complete: 37/37 dates and 281/281 games. #55 covers the rest of 2026–27.
- **Unpublished slots (Documented).**
  - On 2026-10-30, a 10-game day, the first report is the 4:00 PM ET file (printed 4:05 PM). The 28 slots from 9:00 AM to 3:45 PM answered `AccessDenied` more than two hours after their clocks.
  - Two 2026-04-30 playoff slots were also never published.
- **Clock behaviour (Documented).** Hourly-named files from 2025-12-19 to 2025-12-22 08:00 already print the :45 report (61 files). The ledger's printed-clock basis handles this.
- **Lost inter-word spaces.** Squeezed small-font reasons can lose spaces (`Health and SafetyProtocols`), in 1,068 rows (18 reasons). The ledger keeps the extracted text instead of inserting spaces, because inserting them would invent text. Status is unaffected, and a fused severity keyword falls to `unknown`, never to a different tier.
- **Environment.** The main checkout's `.venv` predates the current lockfile: `main` now imports numpy on the ledger path. The #170 launchd capture uses the main checkout, so it was left untouched. The builds used a separate `uv sync --locked` environment in the worktree.
- **Ember.** No Ember agents were used in this run (maintainer instruction of 2026-12-16).

## Verification performed

| Check | Actual result |
| --- | --- |
| Receipt summary of `store/receipts.jsonl` | 34,468 URLs. 34,438 stored, 30 not published, 0 failed, 0 SHA-256 mismatches. |
| `injury_ledger build` + `audit` (`full-v6`) | 34,438/34,438 parsed, 0 malformed. Join rates by season: 97.33%, 98.83%, 98.51%, 98.56%, 98.26% and 99.12%. Every game date covered (see the record). |
| SportsDataverse corroboration, 1,117,634 joined rows | Status 100% in every season. Exact reason agreement 99.60–99.99% by season. |
| `pytest tests/test_injury_history.py` | 23 passed (game-time cases for 11:00, 11:59, 12:30 and 00:30) |
| Full checks | See the PR (ruff, mypy, pytest) |
| Independent review (fresh Claude subagent, read-only, against the data) | The game-time rule was confirmed: no 11:xx tip is AM in the corpus. It found three number errors (scheduled team blocks, one 2023–24 game absent from every report, the lost-space count) and nits on the clock notes, the hindsight fields and the test edges. All fixed. |

## Blockers and remaining risks

- None blocking. Disclosed limitations are in the record: the overnight mirror files have only one byte source, historical publication lag is unmeasured, spaces are lost in 1,068 rows, and the DST fall-back clock is ambiguous.

## Next actions

1. After merge, #669's deliverable is complete. Close it as done, or leave it for the maintainer to close.
2. #644, #544 and #667 may consume `full-v6` only under their own protocols, with the report-at-or-before-origin rule.
