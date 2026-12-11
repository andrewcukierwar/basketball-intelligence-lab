# Agent run: #506 historical_box fixes (Era-1 box ingest + capture script)

- **Date:** 2026-12-10
- **Status:** Awaiting review (Draft PR; do not merge)
- **Related issues:** #506 (parent #492/PR #503; prerequisite for #502 maintainer pilot)
- **Branch / commit / PR:** `fix/506-historical-box` / Draft PR linked from #506

## Objective and authorized scope

Fix the six verified defects in `src/bil/data/historical_box.py` and
`scripts/capture_era1_nba_stats.py`: the MM:SS minutes unit bug, the crosswalk duplicate-key
fan-out, ESPN/native schema parity, the fail-open manifest check, missing native sanity checks /
unflagged ESPN defect games, and the capture script's Counter/verbatim/dead-code defects.
Constraints: tightly scoped to #506; generated `data/` outputs are gitignored/private and are
regenerated locally for verification (the PR carries code/tests/docs).

## Work completed

- `minutes_expr` → module-level `_minutes_expression()`: `MM + SS/60.0` (decimal minutes,
  plain passthrough, NULL-safe); regression test asserts the old `2052.0` is now `34.2`,
  plus `"34"`, `"0:00"`, NULL, `"45:15"` edges. Pinned raw files contain no colon minutes,
  so regenerated values are unchanged.
- Crosswalk: strictly one row per `athlete_id`. Athlete-seasons are grouped with an
  inconsistency check (differing `(person_id, status)` across seasons raises rather than
  silently picking); `report.json` now separates `crosswalk_athletes_total` /
  `crosswalk_distinct_athletes` (both 582 on the pinned tail) from
  `crosswalk_athlete_seasons` (1,246). Audit doc §4 updated to distinct-athlete counts.
- Schema parity: both canonicalizers emit the identical 35-column schema (names, order,
  types), including `nba_game_id` on ESPN rows (NULL) and `CAST(NULL AS DOUBLE)` for
  placeholder `plus_minus`. Team ids renamed `team_id_espn` → `source_team_id` /
  `source_opp_team_id` under a new `source_system` (`espn`/`nba_stats`) column; native
  `athlete_id` is NULL (ESPN namespace absent) instead of duplicating `person_id`. A test
  proves DESCRIBE equality and a successful `UNION ALL`.
- `_verify_manifest` fails closed: missing `manifest.json` raises unless the explicit
  test-only `allow_missing_manifest=True` is passed (only synthetic test dirs use it; the
  CLI never does); a present manifest must cover exactly the expected pins (missing/extra/
  duplicate refused), artifacts must match manifest + pin, and unpinned `*.parquet` files
  in `raw_dir` are refused. Unit tests cover each refusal; both real snapshot dirs pass.
- Native sanity checks (fail-closed, pre-publish): exactly 2 teams per game, team total
  minutes in [240, 390] (1e-6 epsilon), non-negative minutes/stats. The synthetic native
  fixture is now a complete 2-team game; new tests cover single-team and minutes-range
  refusals. ESPN `_reconcile` additionally returns the explicit per-game defect list
  (`defect_team_games` in `report.json`): 1994–95 flags exactly the 34 Minnesota team-games.
- `scripts/capture_era1_nba_stats.py`: `--counter` exposed (default 0, nba_api default),
  threaded into `build_url`; the exact HTTP response bytes are stored verbatim with the
  manifest SHA-256 over those bytes; the dead canonical-row transformation in `main` is
  removed (the `parse_payload` count/shape check remains; era null-map helpers retained
  as the downstream-ingest spec and documented as such). New test proves byte-identical
  storage (whitespace/key order preserved) and manifest hashes over the fake response.

## Key decisions and discoveries

- Chose crosswalk dedup-to-one-row (over `(season, athlete)` keying): schema unchanged for
  the crosswalk file, joins on `athlete_id` alone can no longer fan out, and the pinned
  data verifies every athlete resolves identically in all 3 seasons (0 conflicts), so the
  strict inconsistency raise is unreachable on pinned data but catches future surprises.
  Tradeoff accepted: a legitimate cross-season match-tier change would now refuse the whole
  canonicalize instead of keeping the strongest tier (reviewer note; revisit at #502 ingest).
- Native sanity refusal (raise) over report-only counts, matching the existing
  unknown-`season_type_id` precedent; the minutes bound doubles as a tripwire for unit bugs.
- Schema rename is a breaking change for any external consumers of the private parquets
  (none exist in-repo; verified by grep). Regenerated outputs use the new schema.
- No freeze binds `historical_box.py` (checked all `*freeze*.json`), so no freeze rebind
  was needed for this PR. (The pre-existing BPM v2 breakage on main is handled by #505/PR #510.)

## Verification performed

| Check | Actual result |
| --- | --- |
| `ruff check .` / `ruff format --check .` | Pass |
| `mypy src` | Pass (242 files) |
| `pytest -q` (full, local) | Pass — 1634 passed, 4 skipped |
| Regeneration from pinned raw snapshots (worktree `data/`) | ESPN 86,260 rows, native 73,218 rows (unchanged counts); schemas identical (35 cols, `plus_minus` DOUBLE both); `UNION ALL` = 159,478 |
| Crosswalk on disk | 582 rows = 582 distinct `athlete_id`; `crosswalk_athlete_seasons` = 1,246 |
| Defect flag on disk | `defect_team_games`: 1993–94 = 0, 1994–95 = 34 (all source_team_id 16/MIN), 1995–96 = 0 |
| Capture script | Offline test only (no network run, per ADR-0051 maintainer route); no legacy capture outputs exist to migrate |
| Independent review (fresh context, exact diff) | APPROVE-WITH-NOTES, no blockers; epsilon + 3 branch tests added in response |
| CI (Draft PR) | Pending at commit time; see PR checks |

## Blockers and remaining risks

- None blocking. The regenerated `data/processed/historical-box/` in the main checkout must
  be refreshed by the maintainer after merge (commands in the PR body / audit §7); this PR's
  worktree copy is gitignored and not part of the diff.
- External (non-repo) consumers of the private canonical parquets must migrate the renamed
  columns (`source_team_id`, `source_system`, native `athlete_id` → NULL).

## Next actions

- Maintainer review of the Draft PR. Do not merge without separate authorization (per tasking).
- After merge: regenerate main-checkout processed outputs; proceed with #502 pilot prep
  (`--counter 0` vs `1000` comparison now possible).
