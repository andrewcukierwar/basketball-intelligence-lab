# Issue #304 — Reconciled 2026–27 Silver Possessions & Daily #43 EI Refresh

- **Date:** 2026-12-02
- **Issue:** #304 (parent #159; follow-up to #167 / PR #295; consumes #303 / PR #311)
- **Branch:** `antigravity/issue-304-silver-ei-refresh`

## Work Done

- Extended `src/bil/refresh.py` minimally and backward-compatibly:
  - `check_origin` allows `origin >= FINAL_CUTOFF` only when a modern season (`>= 2025`) is explicitly passed in `seasons` (preserving default `OUTER_SEASONS = (2023, 2024)` holdout protection).
  - `resolution_for` allows `mode="strict_rolling"` when explicit `inputs.captures` are provided (preserving refusal when `captures` is empty).
- Added `src/bil/data/live_2027_reconciled.py` (`live-2027-reconciled-issue-304-v1`):
  - Emits consumer-exact `model_row_2026_27_reconciled.parquet` storing **raw** `model_points` (`0.0, 1.0, 2.0, 3.0, ...`) so `multiseason.assemble` multiplies by `100.0` (2-pt basket reaches `Rows.y` as `200.0`), with canonical 10-digit NBA `offense_team_id`, pre-possession `home_before`/`away_before`/`elapsed_before_ms`/`no_prior`, sorted `o1..o5`/`d1..d5`, and revision/provenance fields (`stream_revision`, `game_revision`, `source_sha256`, `observed_utc`), while leaving earlier `#167` builds untouched.
  - Reconciles all 303 games against both chronologically ordered final PBP scores (`period, secs_game, "order", event_num`) and independent `#303` ESPN box scores (`team_game_logs.parquet`), attributes all 52 within-tolerance games, reports completed regular-season schedule coverage, and publishes the full 26-check ADR-0051 source support matrix (honestly retaining `silver_preliminary` until primary `liveData`/`V3`+`GameRotation` feeds pass all 26 hard per-game checks).
- Added `src/bil/models/ei_2027_silver_refresh.py` (`ei-2027-silver-refresh-issue-304-v1`):
  - Feeds `2024-25` gold + `2025-26` silver + `2026-27` reconciled `silver_preliminary` possessions and `2025-26` + `2026-27` (`#303`) box logs through `#43` (`bil.refresh.refresh_origin`), comparing against the historical `2024-25` loader.
  - Replays two historical rehearsal origins (`2026-11-15`, `2026-12-01`) and one post-observation `strict_rolling` origin (`2026-12-03`), explicitly distinguishing rehearsal dates from genuine post-observation receipts, and runs `#43` operational drills for retry idempotence, partial/non-final capture exclusion, and late correction preservation.
- Added unit and integration tests in `tests/test_live_2027_reconciled.py`.

## Verification Results (December 2, 2026 Capture)

- **Units & historical loader comparison:**
  - `60,241` live rows (`18,881` 2-pt possessions → `[200.0]`, `two_pt_reaches_200 = true`; `29,886` scoreless → `[0.0]`; `313` overtime possessions with `min_elapsed_ms = 2,880,000.0`).
  - `live_mean_y_ppp100 = 113.36` vs `2024-25` historical loader `111.32`; column keys & 8 context columns identical; combined `282,181` rows all finite.
- **Reconciliation & ADR-0051 checks:**
  - `303 / 303` feed games agree with independent `#303` ESPN box scores (`0` score corrections vs `max(hs, vs)`).
  - Completed regular-season schedule denominator through capture time: `306` (`303` captured + `3` completed `2026-12-01` `espn_scoreboard` games) → `99.02%` coverage (`>= 95%` floor).
  - Breakdown of `52` within-tolerance games: `22` exact technical FTs (`msg_type=3, act_type=16`, including `0022600313` which also had 1 dropped 0-pt malformed-lineup possession), `28` subset of technical FTs, `2` unallocated 1-pt non-possession FTs (`0022600250`, `0022600267`).
  - 26 ADR-0051 checks matrix: `10 supported_verified`, `4 partially_supported`, `12 requires_primary_v3_livedata_source` → tier remains `silver_preliminary`.
- **#43 EI refresh replay & drills:**
  - `2026-11-15` (`historical_rehearsal`, `188` games, `744` players, #1 `1641705` `+8.24`), `2026-12-01` (`historical_rehearsal`, `303` games, `743` players, #1 `1641705` `+8.53`), `2026-12-03` (`genuine_post_observation_receipt`, `strict_rolling`, `303` games, `742` players, #1 `1641705` `+8.43`).
  - Operational drills: `retry_idempotence = true`, `partial_capture = true`, `late_correction = true` (Origin 1 reproduces exact prior `artifact_id` & `ratings.csv` SHA-256; Origin 2 sees revision 2 and updates ratings).
- **CI checks:** `ruff format --check`, `ruff check`, `mypy`, and `pytest` (including existing `test_refresh.py`, `test_refresh_sources.py`, `test_live_2027_silver.py`, and new `test_live_2027_reconciled.py`) all clean.
