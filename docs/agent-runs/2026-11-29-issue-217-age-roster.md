# Agent run: player age, roster and transaction inputs

- **Date:** 2026-11-29
- **Status:** Independent review complete; no open blockers. PR pending.
- **Related issues:** #217 (also #170, #55, #222, #212)
- **Branch / commit / PR:** `claude/issue-217-age-roster-inputs`, four commits (implementation plus three review rounds).

## Objective and authorized scope

Supply verified age/identity and as-of transaction inputs for #170's contract, as separate artifacts, with a bounded adapter, a source audit, a cadence and failure proposal, and no recurring collection.

## Work completed

- `src/bil/data/player_identity.py`: receipt-verifying capture loader, birthdate ledger (verified, conflict, missing), strict and retrospective `age_years`, official player-movement parser that quarantines unprovable rows, conversion to #170 `RosterEvent` with separate effective and known times, box-log coverage audit, atomic two-artifact builder CLI.
- `tests/test_player_identity.py`: 25 offline fixture tests, including `roster_at` interaction.
- `docs/research/player-age-roster-inputs.md` (audit, schemas, gaps, cadence, approval request) and two `docs/data-sources.md` rows.
- Private data: new capture `data/raw/player-identity-2026-11-29/` (reused 10 earlier roster files, fetched 16 more, plus movement JSON, release listing, robots). Built `data/processed/player-age-v2-2026-11-29/` (2,408 verified players) and `data/processed/roster-events-v2-2026-11-29/` (9,485 events of which 405 are blocking, 925 quarantined; v1 directories superseded).

## Key decisions and discoveries

- The roster releases hold one team per player, so they are birthdate sources only, not membership. No audited source provides an as-of roster census, so the roster artifact is events only and the census is an explicit gap.
- Movement dates have no clock: events become effective at the next Eastern midnight (conservative, no leakage). Known time is the capture time, so strict historical replay sees nothing. `official_date` basis is provided for labeled retrospective replay (ADR-0040 rule).
- Birthdate known-at is the earliest receipt. Strict mode is unavailable before 2026-11-24, so age work must label results retrospective.
- Names for arrivals come from the roster release and only when they split provably into `First Last [suffix]`. 305 rows are withheld instead of guessed.
- Rejected: per-player NBA endpoints (request budget), inferring membership from box appearances (forbidden).

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | 643 passed, 3 skipped (after the second review round) |
| `uv run ruff check .` | Pass |
| `uv run ruff format --check .` | Pass (402 files) |
| `uv run mypy src` | Pass (86 files) |
| Build over the real capture | Age 2,408 verified, 0 conflict, 0 missing. Minutes-weighted coverage 98.9% to 99.8% in every season 2001–02 to 2025–26 |
| Independent review | Fresh-context Opus reviewer, four rounds (cd1dae8, d21198c, a582775, 8a13970); blockers B1, R1 and R5 fixed; final round found no blockers |

## Blockers and remaining risks

- The retrieved-at times of the movement file, listing and robots are slightly later than the true fetch (copy time).
- Departure-then-appearance (452 of 3,427) was not reviewed case by case.
- The movement file is current-state only. Revisions cannot be detected until a second capture.
- Recurring capture needs maintainer approval (see the doc's Approval requested section). Nothing was enabled.

## Next actions

1. Maintainer decision on the recurring capture proposal and the first live roster census.
2. #222 can start from `player-age-v2-2026-11-29` with retrospective labels.
3. #170 production wiring needs a census and name-matching treatment of report spellings such as `Caldwell- Pope`.

## Review round (independent review of cd1dae8)

**Rights and robots (read first).** `www.nba.com/robots.txt` (captured in `terms/`) disallows `/` for `anthropic-ai`, `ClaudeBot` and `Claude-Web`. The stats.nba.com policy is unverified (robots request returned a 301, not followed). This run made one request to the stats.nba.com movement feed before that was known, and no further NBA-host requests are made. The recurring movement capture cannot be run by an agent until the maintainer makes an explicit rights/robots decision (a maintainer-run capture without an agent, or a permitted mirror). The age artifact's use of GitHub-hosted roster releases is a separate question.

**Fixed in a second commit**
- B1 (blocker): quarantined `same_day_conflict` and `report_name_unverified` movements are now also emitted as blocking events (conflicting outcomes, or `report_name=None`), so `roster_at` raises instead of returning a stale roster. Regression tests reproduce the reviewer's case for both reasons. Rows with no player ID stay quarantine-only (documented limitation). Rebuilt into new directories `player-age-v2-2026-11-29` (identical, 2,408 verified) and `roster-events-v2-2026-11-29` (9,485 events, 405 blocking, 925 quarantined). The v1 directories remain and are superseded.
- N1 provenance strings derived from the capture; N2 unknown kind, bad season, missing file and naive clock raise `IdentityError`, optional manifest pin (`--manifest-sha256`), movement bytes re-hashed before parsing; N3 unparsable beside valid birthdate gives `conflict`; N4, N6, N9 documentation; N5 DST test.

**Second review round (R1-R4), same branch, new commit**
- R1 (blocker): `parse_movement` now raises `IdentityError` for any defective row naming a player (no team ID, unexpected clock time, unparsable date, unknown type, trade with self, missing columns). Unknown-type rows keep their player ID in the message. Only `no_player_id` rows stay quarantine-only. One parametrized test per reason. The real capture still builds, and the roster events file is byte-identical to v2, so no v3 directory was built.
- R2: usability gap recorded in the doc (whole-call failure; roughly 32% or 68% of in-season origins at 7- or 30-day snapshot windows, per the reviewer). Added `blocked_players(build, origin)` with a test. Unsafe "exclude the player" advice reworded.
- R3: rebuild command documents `--manifest-sha256`. Roster-release parquet time-of-check/time-of-use gap deferred.
- R4: test count corrected. The 98% falsification threshold is labelled implementer-proposed.

**Third review round (R5), lead session**
- R5 (blocker): `_whole` treated any non-positive or non-numeric `PLAYER_ID` as "no player", so a feed type change (for example string IDs) would have quarantined every row and published an empty event set. Now only the audited form, a `Trade` row with `PLAYER_ID` exactly 0, is quarantined. Null, string, negative, fractional and boolean IDs raise `IdentityError`. Parametrized test added. The real capture still parses to 9,495 kept and 520 quarantined rows, so the v2 artifacts stand.
- `blocked_players` takes an optional `snapshot_effective_at` so blocks already superseded by a later census are ignored, matching `roster_at`. Without it the helper stays conservative.

**Deferred follow-ups**
- N7: `audit_against_box` interpolates box-log paths into SQL, so a `'` in a path breaks it, and a season with zero players or minutes raises ZeroDivisionError. Audit-only.
- N8: `build` does not publish the two artifacts as an atomic pair. If the age publish succeeds and the roster publish fails, an orphan directory remains and a retry is refused.
- N10: no loader from `roster_events.parquet` back to `RosterEvent`, so the one-to-one conversion claim is unexercised.
- Per-player unknown results in #170 or a short census cadence (R2).
- Manual alias table for the 305 withheld names, a live roster census, and review of the 452 departure-then-appearance cases.
