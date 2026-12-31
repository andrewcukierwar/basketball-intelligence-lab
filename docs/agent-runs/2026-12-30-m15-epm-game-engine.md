# Agent run: EPM replica & actual EPM game margin engine + minutes tightening

- **Date:** 2026-12-30
- **Status:** Completed; ready for maintainer review (#1047)
- **Related issues:** #1047
- **Branch:** `antigravity/issue-1047-epm-game-engine` (PR #1063) and follow-up `antigravity/issue-1047-minutes-t0-nonlinear`

## Follow-up completed (`antigravity/issue-1047-minutes-t0-nonlinear`)

- `src/bil/models/apex_upstream/minutes.py`: ported non-April (`month != 4`) 2-season-lookback prior MPG, non-April `team_hist_clean`, current-season-only `missed_streak`, early-season role blend in `ordered_team`, `career_mpg` + `draft_number` (coalescing `player_index.parquet` with `newcomers/draft.parquet` `overall_pick`), hard `st_out == 1` zeroing, and calibrated `p_play * cond_min` allocation. Rebuilt full 2017–27 panel with live-parity `newcomers=data/processed/m15-newcomers-2027-v1`: every minutes metric improved (`v2`: `4.702 -> 4.683`, `5.231 -> 5.188`, `4.523 -> 4.484`; `v3`: `4.650 -> 4.644`, `5.128 -> 5.110`, `4.477 -> 4.460`; 2026–27 G1–5 `v2: 4.762 -> 4.687`, `v3: 4.667 -> 4.623`). Pooled 2024–27 `engine_v2_t30` improved from `13.7881 -> 13.7803` (actual EPM) and `13.7910 -> 13.7828` (replica); `engine_v3_t0_late` (`666` newly downgraded rows) reached `13.7792` (2026–27 `13.9843`, `SD = 1.135`) and `13.7806` (2026–27 `13.9957`, `SD = 1.251`).
- `scripts/m15_epm_game_engine.py`: added `--snapshots` for December 2026 `availability-55` post-T−30 pre-tip scratches (`638 -> 668` on old panel; `666` on live-parity rebuild; negligible aggregate RMSE effect on 2026–27).
- `src/bil/models/epm_game_engine.py`: persisted `p_play_v3_t0` and added `apply_confirmed_starters_minutes` (defaults to `p_play_v3_t0`, excludes T−30 and T−0 `out` players, enforces `starters_override_out=False` by default; tested in `tests/test_epm_game_engine.py`).
- Screened nonlinear multi-star absence, usage shortage/crowding quadratics, bench floor tails, and `star_max`/`crowding` on the replica across 2022–24 DEV; all slightly worsened DEV RMSE (`13.3654 -> 13.3659..13.3752`) and were rejected.
- Independent review of follow-up branch: Claude Opus 5.6 (Round 1 found 3 blockers: `draft_number` missing from `newcomers/players.parquet`, `apply_confirmed_starters_minutes` resurrecting T−0/excluded OUT players, and incomplete doc reporting; all 3 fixed and re-verified, earning **`approve`** in Round 2 with 10 focused tests + 195 neighbouring APEX/availability tests passing).

## Objective and authorized scope

Evaluate Opus's daily EPM replica (`run3/daily.parquet`) and actual EPM exports (`exports.parquet`) separately on game margin prediction against EPM's published predictions (`2024–27`), diagnose whether our game engine and availability-based minutes prediction were the bottleneck, and tighten them. ADR-0084, ADR-0148, and ADR-0149 apply.

## Work completed

- `src/bil/models/epm_game_engine.py`: strictly causal non-April (`month != 4`) prior MPG history (2-season lookback), walk-forward `minutes_v3` LightGBM refiner with capped 240-min proportional allocation (`_waterfill_240` on all paths) and strictly incremental post-T−30 late-scratch overlay, causal day-by-day shrunk team residual, walk-forward game margin engine with scale-invariant standardized ridge (`lambda * sd^2`), and weekly-cluster bootstrap CI helper.
- `scripts/m15_epm_game_engine.py`: reproducible 2x2 factorial evaluation CLI comparing Actual EPM and Opus Replica (`o_held/d_held` on 2020–26, `o/d` on 2026–27) across 2024–27, with strict 2022–24 DEV ridge selection, fixed skill fallback constants, and paired CIs vs both baseline and EPM Published (non-market columns only).
- `tests/test_epm_game_engine.py`: unit tests covering April exclusion, 2-season return lookback, 240-min cap/fallback/infeasible-roster edge cases, zero same-day shared-team leakage in team residuals, standardized ridge scale invariance, and deterministic weekly bootstrap CIs.
- [Research report](../research/m15-epm-game-engine.md).

## Key results (corrected post-review)

- **Minutes RMSE (`v2 -> v3`, 100% EPM-free):** improved every season (`4.7016 -> 4.6500`, `5.2309 -> 5.1280`, `4.5233 -> 4.4772`), with 2025–26 G1–5 dropping `6.7536 -> 6.1119`.
- **2026–27 (`n = 477`, EPM Published `13.9205`, APEX v3 `14.2114`):**
  - Actual EPM: `14.0457 (+0.1252 [+0.017, +0.226])` -> **`13.9864 (+0.0660 [−0.024, +0.141])`** T−30 / **`13.9843 (+0.0638 [−0.026, +0.140])`** T−0 late (−49.0% gap reduction, `r = 0.9861`, `SD = 1.146`).
  - Opus Replica (`o`/`d` on 2026–27): `14.0597 (+0.1392 [+0.025, +0.254])` -> **`13.9983 (+0.0778 [−0.023, +0.167])`** T−30 / **`13.9972 (+0.0768 [−0.025, +0.166])`** T−0 late (−44.8% gap reduction, `r = 0.9833`, `SD = 1.253`).
- **Pooled 2024–27 (`n = 2,937`, EPM Published `13.8930`; retrospective caveat applies):**
  - Actual EPM `engine_v3_t30` / `engine_v3_t0_late`: `13.7855` / `13.7832` (`−0.0519 [−0.087, −0.018]` / `−0.0542 [−0.090, −0.020]` vs baseline).
  - Opus Replica `engine_v3_t30` / `engine_v3_t0_late`: `13.7881` / `13.7848` (`−0.0575 [−0.093, −0.023]` / `−0.0608 [−0.097, −0.025]` vs baseline).

## Verification performed

| Check | Result |
|---|---|
| `uv run ruff check` & `ruff format --check` | Pass |
| `uv run mypy src/bil/models/epm_game_engine.py` | Pass (0 issues) |
| `uv run pytest tests/test_epm_game_engine.py tests/test_apex_minutes.py -q` | 10 passed |
| `scripts/m15_epm_game_engine.py` end-to-end | Exit 0 |
| Independent review | Claude Opus 5.6 hit 5-hour quota limit (resets 12:50am ET); fell back to Codex `gpt-6.3-astra` (high thinking). Round 1 found 7 blockers; Round 2 confirmed 4 resolved and flagged 3 narrower blockers; Round 3 confirmed all resolved and returned **`approve`** (with independent re-run of `tests/test_epm_game_engine.py`: 5 passed). |
