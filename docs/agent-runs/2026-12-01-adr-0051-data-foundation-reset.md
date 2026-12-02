# Agent Run Handoff — ADR-0051 Data Foundation Reset & Mac Mini Collector Suite

- **Date:** 2026-12-01
- **Branch:** `antigravity/adr-0051-data-foundation-reset`
- **Related issues:** `#45`, `#46`, `#162`, `#163`, `#166`, `#167`, `#170`, `#191`, `#212`, `#219`, `#224`, `#228`, `#240`, `#282`

## Objective & Authorized Scope

Execute maintainer-authorized operational reset (**ADR-0051**) to clear non-scientific bottlenecks:
1. Authorize user-operated polite Mac mini `launchd` collectors for public NBA (`cdn.nba.com`, `stats.nba.com`), GitHub mirrors (`SportsDataverse`, `Bentes`), `#55` injury PDFs, and optional ESPN JSON (`site.api.espn.com`) for private noncommercial research (no redistribution; never scrape anti-bot sites like Basketball-Reference).
2. Establish tiered `gold` / `silver` warehouse admission (`≥ 95%` regular-season floor with all 26 per-game accounting checks), decouple `#166`/`#167` from `#191` Shufinskiy Stage R, activate ADR-0048 3-tier next-day finality immediately, and adopt a pragmatic daily roster/movement contract for `#282` → `#170` / `#240`.
3. Authorize `#228` Option B (scoped maintainer waiver for historical R2 DARKO `#45` / LEBRON `#46` development on the verified 2004–25 dataset).
4. Close `#162`, `#163`, and `#191` as `not planned` (preserving all prior results/ADRs).

## Work Completed

- **Policy & Docs:** Added `ADR-0051` to `docs/DECISIONS.md` and updated the status header in `docs/PROJECT_PLAN.md`.
- **Mac Mini Local Collector Suite:**
  - `src/bil/data/local_capture.py`: stdlib-only, host-allow-listed (`cdn.nba.com`, `stats.nba.com`, `site.api.espn.com`), rate-limited/retrying client with content-addressed `0444` raw store, per-job ETag/Last-Modified caching, payload schema validation, `postgame` liveData PBP+boxscore collector (skips already-finalized games), and `pregame` collector (`NBA_Player_Movement.json` with transaction diffing + scoreboard + ESPN injuries/scoreboard).
  - `scripts/launchd/com.basketball-intelligence-lab.capture-postgame-live.plist.in` (daily 03:30 local) and `scripts/launchd/com.basketball-intelligence-lab.capture-pregame-rosters.plist.in` (daily 11:00 & 16:30 local).
  - `scripts/install_local_capture_launchd.sh`: dry-run by default with `plutil -lint` and Python `>= 3.11` check; copies runtime and bootstraps `launchd` jobs only when maintainer passes `--install`.
- **Tests & Independent Review:**
  - `tests/test_local_capture.py`: 12 offline unit tests covering host allow-list, redirect guard, immutable storage & corruption check, completed-game extraction, finalized-game skipping, ETag 304 + transaction diffing, malformed HTTP 200 handling, premature finalization rejection, 429 retry/backoff, and `plutil -lint` dry-run rendering.
  - Fresh-context independent review caught 1 blocker (malformed HTTP 200 crashing before manifest write / poisoning cache) + non-blocking hardening items; all fixed and approved on re-review with 0 blockers.

## Verification

- `uv run pytest tests/test_local_capture.py tests/test_audit_checkpoint2_lineage.py -q`: `18 passed`
- `uv run ruff check src/bil/data/local_capture.py tests/test_local_capture.py`: clean
- `uv run ruff format --check src/bil/data/local_capture.py tests/test_local_capture.py`: clean
- `uv run mypy src/bil/data/local_capture.py`: clean

## Next Actions

1. Maintainer runs `scripts/install_local_capture_launchd.sh --store "<repo>/data/raw/local-captures" --python "<venv-python>" --install` on the Mac mini to enable nightly postgame and daily pregame captures.
2. Wire `#219` → `#166` (2025–26 `silver` backfill) and `#167` (2026–27 daily on-court refresh).
3. Wire `#282` daily movement diffs + alias ledger → `#170` minutes benchmark → `#240` expected rotations.
4. Begin historical R2 DARKO (`#45`) and LEBRON (`#46`) development on the verified 2004–25 dataset.
