# Agent run: weekly mirror captures and prospective roster census (#256)

- **Date:** 2026-11-30
- **Status:** Awaiting review (implementation complete; no scheduler loaded; not pushed)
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
- **Cadence:** tracking and Shufinskiy weekly; roster daily as a 14-day trial. The 16:10Z probe saw hustle and rim replaced on consecutive days but the roster and matchups files unchanged, so daily roster refresh is unproven. Daily tracking needs a maintainer decision (ADR-0048 approved weekly).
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
