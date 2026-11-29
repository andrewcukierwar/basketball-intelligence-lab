# Agent run: player age, roster and transaction inputs

- **Date:** 2026-11-29
- **Status:** Awaiting review
- **Related issues:** #217 (also #170, #55, #222, #212)
- **Branch / commit / PR:** `claude/issue-217-age-roster-inputs`, one commit. No push or PR.

## Objective and authorized scope

Supply verified age/identity and as-of transaction inputs for #170's contract, as separate artifacts, with a bounded adapter, a source audit, a cadence and failure proposal, and no recurring collection.

## Work completed

- `src/bil/data/player_identity.py`: receipt-verifying capture loader, birthdate ledger (verified, conflict, missing), strict and retrospective `age_years`, official player-movement parser that quarantines unprovable rows, conversion to #170 `RosterEvent` with separate effective and known times, box-log coverage audit, atomic two-artifact builder CLI.
- `tests/test_player_identity.py`: nine offline fixture tests, including `roster_at` interaction.
- `docs/research/player-age-roster-inputs.md` (audit, schemas, gaps, cadence, approval request) and two `docs/data-sources.md` rows.
- Private data: new capture `data/raw/player-identity-2026-11-29/` (reused 10 earlier roster files, fetched 16 more, plus movement JSON, release listing, robots). Built `data/processed/player-age-v1-2026-11-29/` (2,408 verified players) and `data/processed/roster-events-v1-2026-11-29/` (9,080 events, 925 quarantined).

## Key decisions and discoveries

- The roster releases hold one team per player, so they are birthdate sources only, not membership. No audited source provides an as-of roster census, so the roster artifact is events only and the census is an explicit gap.
- Movement dates have no clock: events become effective at the next Eastern midnight (conservative, no leakage). Known time is the capture time, so strict historical replay sees nothing. `official_date` basis is provided for labeled retrospective replay (ADR-0040 rule).
- Birthdate known-at is the earliest receipt. Strict mode is unavailable before 2026-11-24, so age work must label results retrospective.
- Names for arrivals come from the roster release and only when they split provably into `First Last [suffix]`. 305 rows are withheld instead of guessed.
- Rejected: per-player NBA endpoints (request budget), inferring membership from box appearances (forbidden).

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | 633 passed, 3 skipped |
| `uv run ruff check .` | Pass |
| `uv run ruff format --check .` | Pass (402 files) |
| `uv run mypy src` | Pass (86 files) |
| Build over the real capture | Age 2,408 verified, 0 conflict, 0 missing. Minutes-weighted coverage 98.9% to 99.8% in every season 2001–02 to 2025–26 |
| Independent review | Not run |

## Blockers and remaining risks

- No independent review yet. Required before merge.
- The retrieved-at times of the movement file, listing and robots are slightly later than the true fetch (copy time).
- Departure-then-appearance (452 of 3,427) was not reviewed case by case.
- The movement file is current-state only. Revisions cannot be detected until a second capture.
- Recurring capture needs maintainer approval (see the doc's Approval requested section). Nothing was enabled.

## Next actions

1. Independent review of the diff against the acceptance criteria.
2. Maintainer decision on the recurring capture proposal and the first live roster census.
3. #222 can start from `player-age-v1-2026-11-29` with retrospective labels.
4. #170 production wiring needs a census and name-matching treatment of report spellings such as `Caldwell- Pope`.
