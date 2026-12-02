# Agent Run Handoff — Issues #282 & #170 (ADR-0051 Pragmatic Roster, Alias Ledger, Movement Intake & Minutes Benchmark)

- **Date:** 2026-12-01
- **Issues:** `#282` (completes ADR-0051 roster/movement/alias path), `#170` (benchmark scorer + opt-in resilient matching), `#240` (downstream expected rotations)
- **Branch:** `antigravity/issue-282-170-pragmatic-availability`

## Work Done

- **`src/bil/data/pragmatic_roster.py`:**
  - Encoded the ADR-0051 maintainer-approved 5-player alias ledger (`APPROVED_ALIASES_ADR51`, keyed strictly by `(player_id, team_id)` with `approved_at = 2026-12-01T21:00:00Z`), resolving DAL (`1643547`), LAC (`1642949`), SAS (`1642357`), POR (`1642905`), and ORL (`1641783`).
  - Added `build_snapshot_from_bill_mill` and `build_snapshot_from_sdv_parquet`, verified offline against the 4 pinned Nov 27–30 Bill Mill objects (**30/30 complete teams**, **0 unresolved players**, all 5 aliases applied).
  - Added `parse_movement_payload` and `load_local_capture_movements` to ingest timestamped `NBA_Player_Movement.json` snapshots from the Mac mini `local_capture` store (`available_at = observed_utc`, strictly `<= origin`).
  - Added `pragmatic_roster_at` which applies confirmed pre-tip movements and explicitly logs rare ambiguous same-clock movements in `unmatched_movements` rather than marking entire teams unknown (`0/33` failure mode).
- **`src/bil/models/availability_minutes.py`:**
  - Added opt-in `allow_unmatched_players: bool = False` (default strict behavior preserved unchanged) to `_adjust` and `forecast_minutes`, plus `unmatched_players: tuple[str, ...] = ()` on `TeamForecast`, so matched injuries apply cleanly while rare same-day two-way call-ups are explicitly logged.
- **`src/bil/models/availability_benchmark.py`:**
  - Added `#170` availability-aware pregame minutes benchmark scorer (`score_team_minutes`, `benchmark_forecasts`) reporting team/game coverage, unmatched player counts, and candidate vs. baseline minutes MAE/RMSE.
- **`tests/test_pragmatic_roster.py`:** 7 tests covering all 5 aliases, local capture movement ingestion, pragmatic fallback without dropping teams, opt-in resilient `_adjust`, `#170` benchmark scoring, playerless movement skipping, and 30/30 team verification on the 4 pinned Bill Mill objects.

## Verification

- `uv run pytest tests/test_pragmatic_roster.py tests/test_availability_minutes.py tests/test_roster_census.py tests/test_bill_mill_roster.py tests/test_audit_checkpoint2_lineage.py -q`: **45 passed**
- `uv run ruff check`, `uv run ruff format --check`, `uv run mypy`: clean across all 3 source files.

## Next Actions

1. As Mac mini `capture-pregame-rosters` + `#55` injury PDFs + `capture-postgame-live` accumulate 2026–27 games, run `benchmark_forecasts` on the live prospective cohort to score `#170` minutes MAE/RMSE and hand off verified pregame minutes to `#240` (expected rotations in game-optimized Estimated Skills).
