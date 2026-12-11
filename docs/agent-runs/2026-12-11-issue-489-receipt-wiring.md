# Agent run: #489 receipt wiring, appearance ledger production, win log-loss

- **Date:** 2026-12-11
- **Status:** Completed (reviewed; PR pending CI)
- **Related issues:** #489 (follow-up to merged PR #519)
- **Branch / commit / PR:** `claude/issue-489-receipt-wiring` (Codex started it as uncommitted work on `codex/issue-489-receipt-wiring`; Claude finished it after Codex hit its usage limit)

## Objective and authorized scope

Close the gaps PR #519 left open in the infrastructure:
- Wire production for the appearance ledger.
- Add a builder that turns receipts into evaluator records.
- Add win log-loss.

This run does not include the live ≥95% join rate or the 50–100-game prospective ablation. Both need maintainer-run captures over a registered window, so #489 stays open.

## Work completed

- `src/bil/data/appearance_ledger.py` (new): builds the postgame appearance sidecar from a pinned #303 crosswalk and its exact ESPN player-box receipt.
- `src/bil/models/availability_489_eval.py`:
  - `assemble_capture_records` joins the schedule to lineup and market receipts, with explicit per-game lineup statuses.
  - Win log-loss.
  - Outcome deltas use paired games only, and bootstrap clusters are built per arm pair.
  - Closing spreads must have `details` basis.
  - New CLI flags.
- `src/bil/data/market_eval.py`:
  - Records ESPN home/away team IDs per quote.
  - `load_market_lines` now enforces the content-addressed path, row count and receipt clock.
- `src/bil/data/local_capture.py`:
  - Parses nested box lineups.
  - Refuses summaries for a different event ID or with a non-`pre` state.
  - `starter`/`didNotPlay` must be literal `true`.
  - The manifest gains `lineup_observed_utc_by_event`.
- Tests: `tests/test_appearance_ledger.py` (new). `tests/test_pregame_lineup_capture.py` adds a receipt-builder regression: the latest lineup at origin, a quote after actual tip that is still before scheduled tip is rejected, and an empty fetch supersedes an earlier roster. `tests/test_availability_489_eval.py` covers paired deltas and log-loss.
- `docs/research/issue-489-pregame-availability.md`: verdict row updated; added §6 and the reproduction command.

## Key decisions and discoveries

- **Documented:** ESPN's season-box `active` flag is false on 3,688 of 6,706 positive-minute regular-season rows in capture `20261202T083005Z`. The ledger therefore uses #303 reconciled playing evidence and ignores `active`.
- Closing quotes are filtered strictly before **actual** tip at record-build time. Capture still uses scheduled tip, since actual tip is unknowable before the game.
- The ledger refuses the newer capture `20261211T083005Z`, because crosswalk v1 pinned other box bytes. Rebuild the crosswalk before using later captures.
- `not_on_roster` is not derivable from a final box. It still needs a roster snapshot taken at origin.

## Verification performed

| Check | Actual result |
| --- | --- |
| `ruff format --check .`, `ruff check .`, `mypy src` | Pass |
| Focused tests (ledger, 489 eval, lineup capture, market eval, lineage, appearance) | 46 passed |
| Full `pytest -q` at `a3e31cd` | 1814 passed, 3 skipped |
| Ledger build on the pinned capture and crosswalk | 303/303 games; played 6,728 (equal to the canonical rows), dnp_cd 1,172, inactive_injured 61, unknown 45; object `866cfe5e…` |
| Independent review, cycle 1 (OpenCode Ember, fresh context, `d58cc73`) | REQUEST CHANGES. One blocker: manifests without `lineup_observed_utc_by_event` let an empty fetch leave a stale roster selected. Fixed by refusing such manifests and requiring every row's event to be in the map; regression test added. Non-blocking: market tamper tests were added. A strict games-covered assertion was rejected, because the crosswalk may legitimately exclude non-admitted games, and the summary reports both counts. Malformed nested summary shapes raise rather than return `[]` (fail-closed); left as is. |
| Independent re-review, cycle 2 (same Ember reviewer, `a3e31cd`) | APPROVE. Reproduced the fail-closed behaviour; confirmed rows whose event is missing from the map are rejected; agreed the strict coverage assertion would false-fail valid builds. |

## Blockers and remaining risks

- AC1 (live join rate) and AC4 (prospective ablation) need the maintainer to install the launchd job, collect over a registered window, and register the origin. #170's tip−30 origin predates starter announcements.
- Severity multipliers and the starters floor are still unregistered experimental constants.

## Next actions

- Maintainer: install the `pregame-lineups` job with `--market-store`, register the origin and window, then run `availability_489_eval --lineup-store … --market-store … --athlete-map … --market-provider …` once enough games have accumulated.
- Rebuild the #303 crosswalk for later postgame captures before running the ledger on them.
