# Issue #303 — ESPN-to-NBA Box Score Crosswalk & Consumer Verification

- **Date:** 2026-12-02
- **Issue:** #303 (parent #159; consumers #170, #304, 2026–27 on-court refresh)
- **Branch:** `antigravity/issue-303-espn-box-crosswalk`

## Work Done

- Added `src/bil/data/espn_box_crosswalk.py` (`espn-box-crosswalk-issue-303-v1`):
  - SHA-256 verifies all captured `postgame_github` Parquets (`bentes_pbp_regular`, `bentes_lineup_stats_regular`, `sdv_nba_rosters`, `sdv_espn_player_box`, `sdv_espn_team_box`) and bounded `pregame` objects (`nba_player_movement`, `espn_scoreboard`, bounded `<= postgame captured_utc` unless explicitly passed).
  - Crosswalks games 1-to-1 on `(game_date, home_team_abb, away_team_abb)` with explicit ESPN-to-NBA abbreviation normalization (`GS→GSW`, `NO→NOP`, `NY→NYK`, `SA→SAS`, `UTAH→UTA`, `WSH→WAS`), verifying internal ESPN team/player row consistency and retaining both `nba_game_id` and `espn_game_id` plus earliest `observed_utc` clocks (`available_at_utc` includes `movement_obs` and is separated from `game_date`).
  - Crosswalks all ESPN athletes to NBA `player_id`s using tiered deterministic corroboration (`game_lineup` → `sdv_nba_rosters` team match → `NBA_Player_Movement.json` team match → unique global fallbacks), enforcing global 1-to-1 `espn_athlete_id ↔ nba_player_id` uniqueness and treating inactive/null-minutes `active=False` zero-stat rows as DNPs.
  - Emits schema-compatible `player_game_logs.parquet` and `team_game_logs.parquet` (`PLAYER_COLUMNS`/`TEAM_COLUMNS` from `bil.data.live_silver_bridge`, OT-aware team minutes `48 + 5*(max_period-4)`, `total_turnovers` in `team_game_logs.tov`, and `NULL` for unobserved `blka`/`pfd`), plus `game_crosswalk.parquet`, `player_crosswalk.parquet`, and `crosswalk_manifest.json`.
  - Quarantines any game with conflicting team identity, player row inconsistency, score, player identity, minute total, or box total.
  - Exercises `bil.features.box_build.load_appearances`, `bil.models.team_outcomes.team_games`, `bil.models.availability_benchmark.score_team_minutes`, and `bil.models.availability_minutes.box_at` (verifying outcome-date vs observation-clock separation).
- Added unit and falsification tests in `tests/test_espn_box_crosswalk.py`.

## Verification Results (December 2, 2026 Capture)

- **Games:** 303 / 303 exact matches (`admitted_games = 303`, 0 score conflicts, 0 box total mismatches across all 15 stat categories, 0 minute conflicts; 14 OT games = 13 1OT + 1 2OT; 6,728 player-games compared against Bentes `lineup_stats_regular` seconds with max diff 2.78 min and 5 rows > 1.0 min, all in `0022600009 SAS`).
- **Schedule audit:** 15 sequential NBA game ID gaps (`0022600010–14`, `0022600075–84` future/reserved slots); 8 games from the `2026-12-01` captured `espn_scoreboard` (3 completed at capture time) are not yet in the Nov 30 box capture.
- **Players:** 503 / 503 ESPN athletes resolved with team corroboration (`exact = 503`: 484 `game_lineup`, 11 `roster_team_name`, 8 `movement_team_name`; 0 global fallbacks; 8 multi-team/traded athletes; 19 DNP-only athletes; 22 zero-min non-DNP appearances).
- **Consumer verification:**
  - `box_build.load_appearances`: 6,728 appearances across 303 games (all contract & stat-identity checks pass).
  - `team_outcomes.team_games`: 303 games (0 excluded, 0 malformed, 0 unflagged home).
  - `availability_benchmark.score_team_minutes`: 606 team-games (`zero_error_self_check = true`).
  - `availability_minutes.box_at`: `max_game_date = 2026-11-30`, `available_at_utc = 2026-12-02T03:21:53.308584Z` (earliest observation preserved across later 304 retries); 0 usable team-games at `2026-12-02T03:21:52Z` (`ET date = 2026-12-01 > max_game_date`), 606 usable team-games at `2026-12-02T03:21:54Z` (`clock_separation_enforced = true`).
- **CI checks:** `ruff check`, `ruff format --check`, `mypy`, and `pytest tests/test_espn_box_crosswalk.py` (9/9 passed) all clean.
