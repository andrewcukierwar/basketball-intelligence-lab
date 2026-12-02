# Agent Run Handoff — Issue #167 (Live 2026–27 `silver_preliminary` Possession Pipeline)

- **Date:** 2026-12-01
- **Issue:** `#167` (ADR-0051)
- **Branch:** `antigravity/issue-167-live-2027-silver-pipeline`

## Work Done

- Verified live Mac mini `postgame-github` capture (`data/raw/local-captures/captures/postgame_github/20261202T032201Z/manifest.json`): **6/6** 2026–27 Parquets captured with `0` failures and working ETag 304 caching (`bentes_pbp_regular`, `bentes_possessions_regular`, `bentes_lineup_stats_regular`, `sdv_nba_rosters`, `sdv_espn_player_box`, `sdv_espn_team_box`).
- Verified live Track 1 (`#282`/`#170`) inputs end-to-end on real 2026–27 data:
  - `pragmatic_roster.build_snapshot_from_sdv_parquet` on live `rosters_2027.parquet`: **30/30 complete teams**, **0 unresolved players**, all 5 ADR-0051 aliases applied.
  - `pragmatic_roster.load_local_capture_movements` on live `NBA_Player_Movement.json` (`10,156` rows): **28/28** Nov 2026+ NBA transactions parsed with **0 skipped**.
- Implemented `src/bil/data/live_2027_silver.py` and `tests/test_live_2027_silver.py`, and executed on live 2026–27 captures (`data/processed/2026-27/issue-167-silver-v1`):
  - **303 / 303 (100.0%)** 2026–27 regular-season games (`2026-10-20` through `2026-11-30`) accepted (`251` exact `0`-pt matches, `52` within `<= 2` pt technical-FT tolerance, `0` quarantined), passing ADR-0051's `≥ 95%` silver floor.
  - **60,241** eligible 10-man NBA `player_id` possessions written atomically to `model_row_2026_27.parquet` with `game_reconciliation.parquet` and `silver_2026_27_manifest.json`.

## Verification

- `uv run pytest tests/test_live_2027_silver.py tests/test_audit_checkpoint2_lineage.py -q`: **8 passed**
- `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src/bil/data/live_2027_silver.py`: clean.
- Live Mac mini build (`uv run python -m bil.data.live_2027_silver data/raw/local-captures data/processed/2026-27/issue-167-silver-v1`): `303/303` games, `60,241` eligible possessions.
