# Agent run: per-game tracking and hustle capture (#672)

- **Date:** 2026-12-16
- **Status:** Awaiting maintainer capture. Code and docs are complete. No data has been captured.
- **Related issues:** #672 (related #48, #216, #483, #486, #548, #666)
- **Branch / commit / PR:** `claude/issue-672-boxscore-tracking-capture`

## Objective and authorized scope

The maintainer asked the lead session to tackle #672, an optional issue whose criteria apply "when authorized". The three acceptance criteria:

1. Audit the permitted mirrors for per-game `BoxScorePlayerTrackV3` and `BoxScoreHustleV2` before writing a guarded maintainer-run capture.
2. Capture and pin 2020–26 (plus optional 2026–27) keyed to `(game_id, player_id)`, with strictly-earlier dates.
3. Run an earlier-only ablation in #666.

Constraints: agents never request NBA hosts (ADR-0051, robots.txt), and nothing changes before the 2027-01-01 trial freeze.

## Work completed

- **Mirror audit, criterion 1.** GitHub only, about 25 API calls and 10 file downloads. No permitted mirror has player-game grain. SportsDataverse has only season totals, and its per-game player box scores carry traditional columns only. Shufinskiy has neither table. The one GitHub hit is team grain, unlicensed and stops at 2025-03-27. Details are in [the record](../research/boxscore-tracking-hustle-capture.md#1-mirror-audit-2026-12-16).
- **`src/bil/data/boxscore_tracking.py`.** It adds a guarded `capture` command (`BIL_MAINTAINER_CAPTURE=1` plus `--confirm-maintainer-run`).
  - It reuses `local_capture`'s `PoliteClient` and immutable store, and `local_capture.py` itself is unchanged.
  - Every attempt goes into an append-only observations log.
  - It is resumable, with request-cap and consecutive-failure stop rules.
  - Validation is the same check the build parser applies.
- **Offline `build` and the clock.** `build` writes a declared-schema `player_game.parquet` and `coverage.json`. `rows_as_of` applies `game_date < origin` and, for the strict tier, `received_utc < origin_utc`.
- **`tests/test_boxscore_tracking.py`.** 23 offline tests on synthetic payloads.
- **Docs.** The research record and a `docs/data-sources.md` ledger row.

## Key decisions and discoveries

- **Game list comes from local files.** It uses the pinned SportsDataverse schedules, so no NBA request is needed. That gives 7,737 games and 15,474 requests for 2020–26, about 7 capped sessions at 2.5 s spacing.
- **Back-capture tier.** Back-captured seasons form a retrospective, capture-bound tier. Strict as-of rows exist only from prospective nightly captures.
- **Criterion 2 is maintainer work.** The capture itself is left to the maintainer. No daily launchd job is proposed before the 2026-12-31 freeze, because the burn-in is running.
- **Criterion 3 is deferred.** #666 is closed, and the maintainer decided on 2026-12-15 not to re-tune before the trial. The ablation needs the captured data and a new issue.
- **No ADR.** ADR-0051 already authorizes maintainer-run capture of NBA Stats tracking and hustle tables, so no new ADR was needed.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q tests/test_boxscore_tracking.py tests/test_local_capture.py` | 38 passed (23 new) |
| `uv run pytest -q` (full suite, before review fixes) | 3,553 passed, 3 skipped, 3 failed. All 3 failures are `ModuleNotFoundError: pyarrow` in `test_m12_panels` and `test_m12_possession_grading`. They also fail on `origin/main` in this environment and are unrelated. |
| `uv run ruff check .`, `ruff format --check .`, `mypy src` (strict) | Pass |
| Offline game count from `data/raw/m12-sdv/nba_schedule_202[1-7].parquet` | 1,165 / 1,317 / 1,314 / 1,312 / 1,314 / 1,315 games, plus 382 for 2026–27 |
| Independent review (fresh Claude Opus `Explore` subagent, exact staged diff) | 2 blockers: inferred parquet types could null out columns, and the validator was weaker than the parser. 4 suggestions: queue stall, manifest on exception, received-time clock, naive datetimes and docs. All were fixed with regression tests. A re-review in the same reviewer context confirmed all six were resolved, with no new blockers. Its one new suggestion (NaN stored as non-null) was then fixed in the lead with a test, and that last change was not re-reviewed. |
| Live capture or pilot | **Not run.** Agents may not request stats.nba.com. |

## Blockers and remaining risks

- **Unverified request headers.** Whether stats.nba.com needs more headers than the ADR-0051 client sends is not established. The pilot (3 games) decides.
- **Revisions unknown.** Whether tracking and hustle box scores are revised after publication is not established.
- **The 2027 schedule copy is stale.** 40 of its 382 games have no score, so refresh the schedule before a live run.

## Next actions

1. Maintainer: run the pilot, then the capped back-capture sessions (commands in [§4](../research/boxscore-tracking-hustle-capture.md#4-maintainer-run)). Report the pilot manifest and `coverage.json`.
2. After the trial freeze, decide whether to start a nightly capture for a strict as-of tier.
3. Open an issue for the criterion 3 ablation once the data exist (target M12 v3).
