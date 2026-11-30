# Agent run: weekly mirror captures and prospective roster census (#256)

- **Date:** 2026-11-30
- **Status:** Awaiting re-review (review round 1 fixed; no scheduler loaded; not pushed)
- **Related issues:** #256 (ADR-0048); builds on #216, #217, #170, #55
- **Branch / commit / PR:** `claude/issue-256-mirror-captures`; commit SHA in the final report; no PR opened

## Objective and authorized scope

Implement the capture command, roster census and cadence proposal approved in ADR-0048, confirm permitted use of both mirrors, prepare (not load) the launchd files and run one manual capture. No NBA host may be contacted; GitHub requests bounded and logged; no 2026–27 value analysed.

## Work completed

- `src/bil/data/mirror_capture.py`: idempotent, content-addressed capture of the SportsDataverse 2026–27 matchups, hustle, rim and roster assets, their release inventories and the Shufinskiy tree listing. Receipts follow the #217 manifest fields plus release asset ID, `updated_at`, rows and schema digest. Falling rows, size and schema changes are flagged; HTTP failures are recorded gaps. GitHub-only host allow-list also applied to redirects.
- `src/bil/data/roster_census.py`: each roster capture becomes a `RosterSnapshot` (effective and available at retrieval), with `unknown_players`, a stale-mirror fail-closed rule, a series builder and `roster_from_census`, which combines a census with #217 events and `blocked_players`.
- `scripts/launchd/*.plist.in` and `scripts/install_mirror_capture_launchd.sh` (dry run by default; nothing loaded).
- `tests/test_mirror_capture.py` and `tests/test_roster_census.py` (17 tests, fixtures only).
- `docs/research/mirror-captures-and-roster-census.md` (permitted use, design, census contract, cadence, manual capture) and a paragraph in `docs/data-sources.md`.
- One manual capture into `data/raw/mirror-captures/store-v1/` (10 requests, 0 failures) and one metadata-only refresh probe.

## Key decisions and discoveries

- **Flags, not aborts**, per #256, replacing the #216 plan that aborted on size or schema change.
- **Census dated at retrieval**, as required. The mirror itself was 23 hours old at the first capture, so the census is accurate to the mirror's refresh interval. `stale_mirror` (more than 36 hours) yields no complete teams.
- **Per-player unknowns** in `roster_from_census` because `roster_at` fails a whole call on one blocking event. A census supersedes blocks at or before its `effective_at`; later blocks stay unknown.
- **Cadence:** both jobs weekly on Mondays (roster 15:35, tracking 15:50), as ADR-0048 approved. The 16:10Z probe saw hustle and rim replaced on consecutive days but the roster and matchups files unchanged, so daily roster refresh is unproven. A 14-day daily roster trial and daily tracking are options needing a maintainer decision.
- **Source quirks:** the 2026–27 roster file's `season_type` column holds team IDs (ignored); the SportsDataverse README shows CC BY 4.0 while its LICENSE file is MIT.
- **Rejected:** reusing `load_capture` (it rejects unknown kinds); aborting on a falling row count; putting census logic in the scheduled runtime (kept the job to one stdlib-plus-DuckDB module).
- ADR-0048 is in open PR #258, so no ADR was added here. A lasting decision record for the cadence is for the lead to add.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | 721 passed, 3 skipped |
| `uv run ruff check .`, `uv run ruff format --check .` | Pass |
| `uv run mypy src` | Pass (92 files) |
| Plists | `plutil -lint` passes on both rendered files; dry run only, nothing loaded (`launchctl list` shows no mirror job) |
| Runtime copy | The three-file runtime imports and runs with the `box-shadow-44` Python |
| Live capture | 10 requests, all 200; receipt verifies with `load_mirror_capture` and the census builds from it |
| Independent review | **Not done.** Required before merge |

## Review round 1 (reviewer findings at 6f9c69c, fixed in the follow-up commit)

- **B1 lag window:** `RosterCensus` carries `updated_at`; events effective in (`updated_at`, retrieval] make the player unknown; a pre-census block is superseded only when the census agrees with its outcome. `updated_at` as upload time and the producer and NBA lags are labelled **Not established**.
- **B2 teams:** unknown or blocked players' teams (census team and event destinations) leave `RosterAt.teams`; rows with a null player ID make their team incomplete; a null team ID empties `complete_teams`. Live census now has 26 complete teams.
- **B3 cadence:** roster plist is weekly (Monday 15:35); daily trials are options only.
- **N1** receipt names carry groups and pid; **N2** season derived from the date (October rollover) and passed explicitly by the plists; **N3** season column and malformed `updated_at` checks; **N6** redirect-guard, `size_fell`, unreadable-receipt and `latest_census` fallback tests; **N7** redirect log, and the 4 license/README requests (`gh api`) were not logged; **N8** data-sources wording; **N9** overstated doc claims softened; **N10** read-only receipts, stale temporaries cleaned.
- The existing live receipt `20261130T150012Z` keeps the old name format and has no redirect log; both remain readable.

## Blockers and remaining risks

- No independent review yet. The census-supersession logic and the 13-member and 36-hour thresholds are implementer proposals.
- Launchd jobs are not installed. They run from the external volume path and fail cleanly if it is unmounted.
- No schema baseline for the 2026–27 files before this capture, so the first schema change is flagged only from the second capture.

## Next actions

1. Independent review of the diff (focus: census supersession, thresholds, host allow-list).
2. Maintainer decision on tracking cadence (weekly approved; daily supported).
3. After approval, run `scripts/install_mirror_capture_launchd.sh --store <store> --install`.
4. Add the cadence decision to `docs/DECISIONS.md` once ADR-0048 has merged.
5. #221 consumers use the first-capture-contains-game revision rule from the #216 audit.

## Review round 2 (lead session)

- N-B1 (blocker): `roster_from_census` removed the destination teams of an unknown player's events even when those events were not yet available or effective at the origin, so future transactions could change an as-of result. That loop now applies the same `available_at`/`effective_at <= origin` filter as the classification loop, with a regression test that fails without the fix.
- NB2: rendered plists no longer pin the install-time season unless `--season-end-year` is passed, so the capture CLI's date-based rollover applies.
- Deferred: NB1 (supersession compares each blocked event alone rather than the player's latest known event at or before `updated_at`), NB3 (receipt names changed format; ordering is unaffected).

