# Agent Run Handoff — Issues #219 & #167 (Mac Mini `local_capture` -> `silver_preliminary` Bridge)

- **Date:** 2026-12-01
- **Issues:** `#219`, `#167` (ADR-0051)
- **Branch:** `antigravity/issue-219-167-live-silver-bridge`

## Work Done

- **`src/bil/data/live_silver_bridge.py`:**
  - Reads finalized 2026–27+ games from `data/raw/local-captures/state/finalized_games.json`, verifies every raw PBP and boxscore object's SHA-256 digest on disk before parsing, and emits ADR-0051 `silver_preliminary` outputs:
    - `player_game_logs.parquet` and `team_game_logs.parquet` (matching exact canonical column names and types, including ISO-8601 duration parsing `PT34M12.00S` -> `34.2` minutes, Eastern game date, `home`/`win`, `plus_minus`, and DNP filtering).
    - `cdnnba_live_<season>.csv` (exact 57-column `CDNNBA_HEADERS` schema compatible with `pilot_v3_events` / `pilot_v3_r4`) and `live_actions.parquet`.
    - `silver_manifest.json` binding every included `game_id`, raw input digest, and output Parquet/CSV SHA-256 digest.
- **`tests/test_live_silver_bridge.py`:** 3 offline tests covering ISO duration parsing, full `run_postgame_capture` -> `build_silver_from_local_capture` roundtrip + DuckDB schema/value verification, and SHA-256 tamper detection.

## Verification

- `uv run pytest tests/test_live_silver_bridge.py tests/test_local_capture.py tests/test_audit_checkpoint2_lineage.py -q`: **21 passed**
- `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src/bil/data/live_silver_bridge.py`: clean.

## Next Actions

1. Maintainer triggers an immediate Mac mini capture (`launchctl kickstart gui/$(id -u)/com.basketball-intelligence-lab.capture-postgame-live` and `capture-pregame-rosters`) or waits for the next scheduled run (`03:30` / `11:00` / `16:30`).
2. Run `uv run python -m bil.data.live_silver_bridge data/raw/local-captures data/interim/live-silver-2026-27 --season 2026` to generate live 2026–27 `silver_preliminary` tables for `#167` daily on-court EI refresh and `#170` minutes scoring.
