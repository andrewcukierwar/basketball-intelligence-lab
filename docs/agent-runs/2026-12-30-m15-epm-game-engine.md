# Agent run: EPM replica & actual EPM game margin engine + minutes tightening

- **Date:** 2026-12-30
- **Status:** Completed; ready for maintainer review (#1047)
- **Related issues:** #1047
- **Branch:** `antigravity/issue-1047-epm-game-engine` (PR #1063) and follow-up `antigravity/issue-1047-minutes-t0-nonlinear`

## Follow-up completed (`antigravity/issue-1047-minutes-t0-nonlinear`)

- `src/bil/models/apex_upstream/minutes.py`: kept PR #1064's live-parity fixes (`v2` 2024–26 RMSE unchanged at `4.6825` / `5.1877`), added 2027 preseason box rookie name matching (`availability-55` unmatched `487 -> 67`), and extracted `_load_players_with_draft` for direct unit testing. (Upstream L2 and `prev_th` gating were tested and rejected after Opus 5.6 showed they degraded 2024–26 `baseline_1wt_v2_t30` by `+0.0155` pooled.)
- `src/bil/models/epm_game_engine.py` & `scripts/m15_epm_game_engine.py`: added bench-first 240-min trimming (`bench_trim_team_minutes_240`, `tau=12.0`, `cap_minutes=42.0`, relaxing up to `48.0` for 5 positive-weight/eligible players), L2 `cond_min_v3` + causal early-season `clean_mpg` blend, strictly incremental post-T−30 pre-tip upgrades (`t0_status == 'available'` on T−30 questionable/doubtful players -> `p_play >= 0.90`, never overriding `st_out == 1`; `762` upgraded + `666` downgraded rows), causal rolling league HCA (`compute_causal_hca`), `--snapshots`, `apply_confirmed_starters_minutes`, and fixed 10 neutral-site training targets (`y` joined to `designated_home`).
- **Latest results vs. PR #1064 live-parity baseline (`epm_game_engine_results_v3.json`, ADR-0149 §2: 2026–27 point estimates are in-sample for design choices):** `v3` minutes RMSE improved every season (`4.6442 -> 4.6151`, `5.1104 -> 5.0649`, `4.4600 -> 4.4189`); 2022–24 DEV T−0 improved (`13.3728 -> 13.3705` actual, `13.3658 -> 13.3637` replica; T−30 DEV `13.3712 -> 13.3721`, `13.3643 -> 13.3650`); 2026–27 `engine_v3_t0_late` improved to **`13.9633` (`+0.0428 [−0.038, +0.120]`, `r = 0.9873`, `SD = 1.099`)** actual EPM and **`13.9731` (`+0.0526 [−0.033, +0.127]`, `r = 0.9851`, `SD = 1.183`)** replica; 2025–26 improved (`13.8514 -> 13.8507`, `13.8526 -> 13.8521`); 2024–25 worsened (`13.6257 -> 13.6385`, `13.6236 -> 13.6362`), shifting pooled 2024–27 by `+0.0015` / `+0.0014` (`13.7807` / `13.7820` vs. `13.8930` EPM Published).
- Screened nonlinear multi-star absence, usage shortage/crowding quadratics, bench floor tails, and `star_max`/`crowding` on the replica across 2022–24 DEV; all slightly worsened DEV RMSE (`13.3654 -> 13.3659..13.3752`) and were rejected.
- **Positional vacancy & pre-game spread pass (`epm_game_engine_results_v5_pos.json`, 2026–27 in-sample for design choices per ADR-0149 §2):** added strictly causal positional vacancy (`pos_g`, `vac_same_pos_clean`, `vac_other_pos_clean`, `pos_rank_clean`) and pre-game expected spread (`pre_spread_abs`) to `minutes_v3` (dropping `ww_min_lift` after Opus 5.6's 3-seed ablation showed dropping it improved DEV T−0 and pooled RMSE on every seed). Improved `v3` minutes RMSE in every season (`4.6151 -> 4.6087`, `5.0649 -> 5.0497`, `4.4189 -> 4.4076`; `2025–26` G1–5 worsened `5.7630 -> 5.7796`); DEV is flat within seed noise (`DEV_t0`: `13.3705 -> 13.3711` actual, `13.3637 -> 13.3640` replica); `engine_v3_t0_late` improved in all three eval seasons (`2024–25`: `13.6357` / `13.6337`, `2025–26`: `13.8505` / `13.8514`, `2026–27`: `13.9609` [`+0.0405`] / `13.9716` [`+0.0512`], pooled `13.7791` / `13.7804`, pooled `SD` `1.988` / `2.056`, 2026–27 `SD` widened `1.099 -> 1.113` / `1.183 -> 1.200`). Screened and rejected `ww_min_lift`, player-level box-skill Game-Optimized interaction shifts, causal SRS team residual, daily rating centering, and `min_train_season=2022`.
- **Full T−30 availability, 3-seed CatBoost, true T−0 re-scoring, `injury-quarters`, and `tipoff/lineups` pass (`epm_game_engine_results_v6_cb_r2.json`, all of 2024–27 in-sample for design choices per ADR-0149 §2):** persisted 30 already-computed T−30 availability/activity columns in `minutes.py` (`0.00e+00` bit-for-bit parity on all `567,820` `minutes_v2` rows and `engine_v2_t30`), added 26 `EXTRA_T30_MINUTES_V3_FEATURES` + 3-seed CatBoost (`seeds=(42, 7, 11)`, `tau=6.0`, `p_play_cut=0.10`) + true T−0 model re-scoring on games with genuinely new post-T−30 updates (requiring `st_available == 0` so repeated `available` rows do not trigger re-scoring and clearing `st_probable`), restricted `min_metrics` to games with real box logs (excluding 263 synthetic Dec 30 rows; real-log 2026–27 minutes RMSE: `v2=4.4729`, `v3=4.4100`, `v3_t0=4.3892`), and wired `--injury-quarters` and `--lineups` (strictly pre-tip). DEV T−0 improved on both sources and across all 3 seeds (`13.3711 -> 13.3685` actual, `13.3640 -> 13.3621` replica); 2026–27 `engine_v3_t0_late` improved to **`13.9531` (`+0.0326 [−0.0591, +0.1213]`, `r = 0.9871`, `SD = 1.1061`)** actual EPM and **`13.9651` (`+0.0446 [−0.0479, +0.1261]`, `r = 0.9847`, `SD = 1.2004`)** replica; `2024–25` improved (`13.6325` / `13.6303`), `2025–26` worsened (`13.8505 -> 13.8588` / `13.8514 -> 13.8601`), pooled `engine_v3_t0_late` moved slightly (`13.7799` / `13.7816`), and T−30-only `engine_v3_t30` regressed on pooled (`13.7793 -> 13.7827` actual, `13.7817 -> 13.7856` replica; `engine_v2_t30` still leads pooled at `13.7769` / `13.7789`).
- Independent review of follow-up branch (Claude Opus 5.6):
  - Pass 1 (PR #1064): Round 1 found 3 blockers (`draft_number` missing from `newcomers/players.parquet`, `apply_confirmed_starters_minutes` resurrecting T−0/excluded OUT players, incomplete doc reporting); all 3 fixed and earned **`approve`** in Round 2.
  - Pass 2 (`09859371`): Round 1 found 3 blockers (upstream `minutes.py` L2/`prev_th` gating regressed 2024–26 game margins, mixed doc baselines, missing ADR-0149 §2 disclosure); reverted upstream L2/`prev_th`, fixed 10 neutral-site training targets and 5-positive-weight cap relaxation, and earned **`approve`** in Round 2.
  - Pass 3 (`v5_pos`): Round 1 returned `request_changes` after a 3-seed ablation showed dropping `ww_min_lift` improved DEV T−0 and pooled RMSE across all seeds; dropped `ww_min_lift`, fixed `vac_other_pos_clean` for OUT rows and `p_play > 0.15` filtering, updated docs with full disclosures, and earned **`approve`** in Round 2.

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
| `uv run pytest tests/test_epm_game_engine.py tests/test_apex_minutes.py -q` | 15 passed |
| `scripts/m15_epm_game_engine.py` end-to-end | Exit 0 |
| Independent review | Claude Opus 5.6 hit 5-hour quota limit (resets 12:50am ET); fell back to Codex `gpt-6.3-astra` (high thinking). Round 1 found 7 blockers; Round 2 confirmed 4 resolved and flagged 3 narrower blockers; Round 3 confirmed all resolved and returned **`approve`** (with independent re-run of `tests/test_epm_game_engine.py`: 5 passed). |
