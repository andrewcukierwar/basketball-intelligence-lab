# Game margin engine & minutes tightening for the EPM replica (#1047)

**Tightening pre-game minutes (`minutes_v3` + upstream `minutes.py`) and the walk-forward game margin head cuts the 2026–27 RMSE gap to EPM's published predictions by ~60–64% (in-sample for design choices; see Limitations)—from `+0.1138` to `+0.0405` for actual EPM exports (−64.4%) and from `+0.1260` to `+0.0512` for Opus's daily EPM replica (−59.4%) on the live-parity panel, with 2026–27 95% weekly CIs spanning zero (`[−0.042, +0.118]` and `[−0.035, +0.124]`; `r = 0.987` and `0.9847`, `SD = 1.113` and `1.200`). Across all 2,937 common games of 2024–27, the tightened pipeline significantly beats both the 1-weight `minutes_v2` baseline (`−0.049` and `−0.056` RMSE) and EPM Published (`−0.114` and `−0.113` RMSE), with an observed difference of `0.0013` RMSE between actual EPM and the replica (`13.7791` vs. `13.7804`).**

Evidence: **Experimental**, retrospective diagnostic. No market/Vegas columns were read (ADR-0084). EPM values are from [Dunks & Threes](https://dunksandthrees.com), private exports, non-commercial, aggregates only (ADR-0148, ADR-0149). The game-engine module and replica ratings are not adopted into live or frozen trial models; the upstream `minutes.py` source fixes in the follow-up branch will affect future APEX upstream builds only when a runtime is re-pinned (the pinned Jan 1 trial runtime is unaffected).

## Provenance & causality scope

- **What is strictly walk-forward/causal here:** the `minutes_v3` refiner (`2017..eval_s-1`), the day-by-day shrunk team residual, predetermined skill fallbacks, 2022–24 ridge selection, and the game margin regression (`2020..eval_s-1`).
- **What is NOT end-to-end point-in-time causal (retrospective diagnostic caveat):**
  - *Opus daily replica (`run3/daily.parquet`):* on 2020–26, `o_held`/`d_held` are cross-fitted by player across all teaching seasons (`2019–26`) and skill weights saw `2019–26`; on 2026–27 (`o`/`d`, matching `m15_epm_daily.py:824–828`), matchup/tracking unit scaling uses full-season aggregates through December 26 ([upstream replica report](m15-epm-daily-replica.md)).
  - *Actual EPM exports:* historical exports were recomputed by D&T with a later model version ([gap audit](m15-epm-audit.md)).
  - *Pooled 2024–27 comparison:* mixes exposed seasons, different generations of EPM's published game system (2026–27 was the first live season of the remodeled system), and non-point-in-time rating provenance.

## Diagnosis: why the naive baseline trailed EPM on 2026–27

Running actual EPM exports or Opus's daily replica through a 1-weight sum with `minutes_v2` (T−30) produced similar aggregate RMSEs (within `0.006–0.014` RMSE of each other), while both significantly trailed EPM's published 2026–27 forecasts (`+0.1252 [+0.017, +0.226]` and `+0.1392 [+0.025, +0.254]`, `SD(diff) = 1.48–1.61`). Decomposing the residual identified four concrete issues:

1. **Offense vs. defense weighting, COVID-era HCA, and separate home/away B2B (`od_clean_v2_t30`, `−0.042` RMSE on 2026–27).** A single weight on `o + d` (`0.81`) under-weights defense (`~0.96`) and over-weights offense (`~0.72–0.73`). Pooling 2020–21 empty-arena games into one `court` term depressed normal HCA from `~1.95` to `~1.69`, while `home_alt` (`+1.23`) over-weighted altitude relative to EPM (`+0.05`).
2. **Game-engine context (`engine_v2_t30`, `−0.006` to `−0.009` on 2026–27; `−0.014` to `−0.017` pooled).** Adding a strictly causal day-by-day shrunk within-season team residual, lineup skill terms (`p_usg`, `p_tov_100`, `p_fg3a_100`, with fixed fallback constants `{0.18, 2.5, 5.5}`), and elimination stakes reduced `SD(diff vs EPM)` on 2026–27 from `1.296` to `1.202` (actual EPM) and `1.412` to `1.293` (replica).
3. **Minutes & availability defects in `minutes_v2` (`−0.010` to `−0.012` on 2026–27 under both baseline and upgraded engines).**
   - *April garbage-time contamination:* `prev_th[-15:]` pulled late-April rest/tanking games into early-season `ewma_u10`, `act3`, and `missed_streak`, depressing healthy stars who rested in April while promoting April/preseason bench players.
   - *Returning-from-injury star amnesia:* `player_prev_season_min` only checked `season_end - 1`, defaulting players returning from a full-season absence (e.g., Tyrese Haliburton) to `10.0` mpg.
   - *Missing player quality & exponent distortion:* `minutes_v2` lacked a causal player-quality signal for early-season ranking/redistribution, and `p_play ** 1.15 * cond_min` slightly distorted expected minutes vs. proportional `p_play * cond_min` capped at 48 min.
4. **Incremental post-T−30 late scratches (`−0.001` to `−0.002` on 2026–27).** Applying strictly incremental downgrades (`tip - 30m < published_at <= tip`, status newly `out` or `doubtful`, using the same ESPN-prioritized + schedule-mirror played-ET-date tip validation as `minutes.py`; `638` newly downgraded player-game rows across 2020–27 out of `25,626` loaded late-report rows; historical ledgers carry publication timestamps without independently witnessed capture timestamps; `full-v6` covers Oct 20–Nov 28 in 2026–27) gave a small further gain.

## Minutes & availability improvement (100% EPM-free, walk-forward)

`fit_predict_minutes_v3` (trained strictly on `2017..eval_s-1`, using `month != 4` regular-season prior MPG with a 2-season lookback and fallback to all regular-season games when `< 10` non-April games exist, current-season-only EWMAs, and strictly pre-game APEX daily ratings) improved player-minute RMSE on every evaluation season:

| Season | `minutes_v2` RMSE | `minutes_v3` RMSE | `v2` G1–5 RMSE | `v3` G1–5 RMSE |
|---|---:|---:|---:|---:|
| 2024–25 | 4.7016 | **4.6500** | 4.2895 | **4.2096** |
| 2025–26 | 5.2309 | **5.1280** | 6.7536 | **6.1119** |
| 2026–27 | 4.5233 | **4.4772** | 4.7616 | **4.6673** |

## Factorial walk-forward game margin results (2024–27)

Game-head weights are fit strictly walk-forward on `2020..(eval_s - 1)`. Standardized ridge penalty (`lambda * sd^2` on extra features) was selected strictly on 2022–24 DEV seasons (`grid = {50, 200, 500, 1500}`; `1500.0` won for both actual EPM at `13.3710` and replica at `13.3645`). Missing offensive-rating share weighted by `v2` minutes across the full 2020–27 panel was `0.047%` for both sources. Negative `vs EPM` / `vs Base` favors our model; 95% CIs are paired weekly-cluster bootstraps (4,000 draws).

Reference EPM Published RMSE: **2024–25** `13.7151` (`n=1,230`), **2025–26** `14.0581` (`n=1,230`), **2026–27** `13.9205` (`n=477`), **Pooled 2024–27** `13.8930` (`n=2,937`). (APEX v3 Published on 2026–27: `14.2114`, `+0.2909`.)

### Actual EPM exports

| Arm | 2024–25 | 2025–26 | 2026–27 (vs EPM, 95% CI) | 2026–27 r / SD | Pooled 2024–27 (vs Base, 95% CI) |
|---|---:|---:|---|---:|---|
| `baseline_1wt_v2_t30` | 13.6789 | 13.9135 | 14.0457 (+0.1252 [+0.017, +0.226]) | 0.9768 / 1.475 | 13.8374 (+0.0000) |
| `baseline_1wt_v3_t30` | 13.6949 | 13.9008 | 14.0347 (+0.1142 [+0.010, +0.208]) | 0.9778 / 1.444 | 13.8369 (−0.0005 [−0.013, +0.012]) |
| `od_clean_v2_t30` | 13.6346 | 13.8887 | 14.0039 (+0.0835 [−0.017, +0.176]) | 0.9822 / 1.296 | 13.8018 (−0.0357 [−0.064, −0.008]) |
| `engine_v2_t30` | **13.6210** | 13.8718 | 13.9981 (+0.0777 [−0.019, +0.163]) | 0.9847 / 1.202 | 13.7881 (−0.0494 [−0.082, −0.018]) |
| `engine_v3_t30` | 13.6334 | **13.8580** | 13.9864 (+0.0660 [−0.024, +0.141]) | 0.9860 / 1.150 | 13.7855 (−0.0519 [−0.087, −0.018]) |
| `engine_v3_t0_late` | 13.6284 | 13.8584 | **13.9843 (+0.0638 [−0.026, +0.140])** | **0.9861 / 1.146** | **13.7832 (−0.0542 [−0.090, −0.020])** |

Pooled 2024–27 vs EPM Published for `engine_v3_t30` / `engine_v3_t0_late`: `−0.1075 [−0.197, −0.021]` / `−0.1097 [−0.197, −0.024]`.

### Opus daily EPM replica (`o_held`/`d_held` on 2020–26; `o`/`d` on 2026–27)

| Arm | 2024–25 | 2025–26 | 2026–27 (vs EPM, 95% CI) | 2026–27 r / SD | Pooled 2024–27 (vs Base, 95% CI) |
|---|---:|---:|---|---:|---|
| `baseline_1wt_v2_t30` | 13.6853 | 13.9209 | 14.0597 (+0.1392 [+0.025, +0.254]) | 0.9725 / 1.613 | 13.8455 (+0.0000) |
| `baseline_1wt_v3_t30` | 13.7007 | 13.9083 | 14.0501 (+0.1296 [+0.022, +0.238]) | 0.9732 / 1.594 | 13.8450 (−0.0005 [−0.013, +0.012]) |
| `od_clean_v2_t30` | 13.6380 | 13.8947 | 14.0179 (+0.0974 [−0.018, +0.208]) | 0.9787 / 1.412 | 13.8080 (−0.0375 [−0.066, −0.010]) |
| `engine_v2_t30` | **13.6207** | 13.8750 | 14.0088 (+0.0883 [−0.022, +0.190]) | 0.9822 / 1.293 | 13.7910 (−0.0545 [−0.088, −0.022]) |
| `engine_v3_t30` | 13.6322 | 13.8607 | 13.9983 (+0.0778 [−0.023, +0.167]) | 0.9833 / 1.255 | 13.7881 (−0.0575 [−0.093, −0.023]) |
| `engine_v3_t0_late` | 13.6264 | **13.8590** | **13.9972 (+0.0768 [−0.025, +0.166])** | **0.9833 / 1.253** | **13.7848 (−0.0608 [−0.097, −0.025])** |

Pooled 2024–27 vs EPM Published for `engine_v3_t30` / `engine_v3_t0_late`: `−0.1049 [−0.192, −0.018]` / `−0.1082 [−0.194, −0.022]`.

## Limitations & remaining gap

- **Point estimate on 2026–27 still trails EPM Published:** A CI spanning zero does not prove equivalence; on the latest live-parity pass, point estimates remain `+0.0405` (actual EPM, `SD = 1.113`) and `+0.0512` (replica, `SD = 1.200`) behind EPM Published on `n = 477`. Remaining sources include EPM's undocumented per-game skill conditioning layer, late-breaking news outside `availability-55` hourly snapshots, and 477-game sampling variance.
- **In-sample design selection on 2024–27 (ADR-0149 §2):** The follow-up passes (items 4 and 5 below) were motivated by diagnosing the largest 2026–27 misses against EPM Published, and candidate combinations of bench-trimming, L2 `cond_min_v3`, early-season blending, causal HCA, and positional/spread features were compared with 2024–27 scores visible (item 5's adoption rests on minutes RMSE and 2024–27 margins rather than DEV). In addition, the `0.90` probability floor for T−0 upgraded questionable/doubtful players reflects their observed 2020–27 play rate (`90.0%`, 686 of 762). Accordingly, the resulting `+0.0405` / `+0.0512` 2026–27 (and item 5's 2024–27) point estimates are **in-sample for design choices**; genuine prospective proof requires unseen future games.
- **ADR-0149 boundary:** Opus's daily replica was fit to 2019–26 EPM exports; using its ratings in live/trial models requires explicit maintainer authorization.

## Follow-up: upstream `minutes.py` source fixes, December T−0 snapshots & nonlinear DEV screen

1. **Upstream `minutes.py` source fixes (`src/bil/models/apex_upstream/minutes.py`):** Ported non-April (`month != 4`) regular-season prior MPG with 2-season return lookback, non-April `team_hist_clean`, current-season-only `missed_streak`, early-season role ranking, `career_mpg` + `draft_number` (coalescing `player_index.parquet` with `newcomers/draft.parquet` `overall_pick` so live builds with `newcomers` set work cleanly and the 53 of 60 2026 picks present in the player tables receive their real draft picks), hard `st_out == 1` zeroing, and `p_play * cond_min` allocation. Rebuilt with live-parity configuration (`newcomers = data/processed/m15-newcomers-2027-v1`):
   - **Minutes RMSE improved on every season (ALL and G1–5, both `v2` and `v3`):** `2024–25` `v2: 4.7016 -> 4.6825` (G1–5 `4.2895 -> 4.2228`), `v3: 4.6500 -> 4.6442` (G1–5 `4.2096 -> 4.1783`); `2025–26` `v2: 5.2309 -> 5.1877` (G1–5 `6.7536 -> 6.4411`), `v3: 5.1280 -> 5.1104` (G1–5 `6.1119 -> 5.9172`); `2026–27` `v2: 4.5233 -> 4.4843` (G1–5 `4.7616 -> 4.6872`), `v3: 4.4772 -> 4.4600` (G1–5 `4.6673 -> 4.6229`).
   - **Game margins (live-parity rebuild):** under `engine_v2_t30` (pure fixed upstream `minutes.py`, no Level-2 refiner), pooled 2024–27 RMSE improved from `13.7881 -> 13.7803` (actual EPM, 2026–27 `13.9903`, `+0.0699 [−0.021, +0.154]`, `SD = 1.163`) and `13.7910 -> 13.7828` (replica, 2026–27 `13.9992`, `+0.0788 [−0.026, +0.178]`, `SD = 1.264`). Under `engine_v3_t0_late` (`666` newly downgraded T−0 rows), pooled 2024–27 improved to `13.7792` (actual EPM, 2026–27 flat at `13.9843`, `+0.0639 [−0.019, +0.134]`, `SD = 1.135`; gains came mainly from 2024–26) and `13.7806` (replica, 2026–27 `13.9957`, `+0.0752 [−0.022, +0.158]`, `SD = 1.251`).
2. **December `availability-55` T−0 snapshots & confirmed starters:** Added `--snapshots` support in `scripts/m15_epm_game_engine.py` (strictly `tip - 30m < max(published_at, available_at) <= tip`, adding 30 newly downgraded Dec 2026 rows on the old panel: `638 -> 668`; `666` on the rebuilt live-parity panel). On aggregate 2026–27 RMSE, adding December snapshots had negligible measurable effect (`13.7832 -> 13.7832` pooled actual EPM on the old panel; `13.9972 -> 13.9974` replica 2026–27). Added `apply_confirmed_starters_minutes` in `src/bil/models/epm_game_engine.py` (defaults to `p_play_v3_t0`, excludes both T−30 and T−0 `out` players, and enforces `starters_override_out=False` by default so hard availability exclusions win unless explicitly overridden).
3. **Negative DEV result on naive nonlinear multi-star terms (not adopted):** Screened `out_pos_epm` / `out_pos_epm^2`, usage shortage/crowding quadratics, deep-bench EPM floor tails, and APEX H2 `star_max`/`crowding` on the replica across 2022–24 DEV (`ridge = 1500.0`). Every candidate slightly worsened 2022–24 DEV RMSE (`13.3654` baseline vs. `13.3659`–`13.3752`), so none were added to the game head.
4. **2026–27 gap-closing pass (bench-first 240-min trimming, L2 `cond_min_v3`, causal rolling HCA, T−0 incremental upgrades, neutral-site target fix, and 2026 rookie matching):**
   - *Upstream `minutes.py` (scoped to zero 2024–26 regression):* added `preseason-nba-stats-938-v2/box.parquet` (`season_end = 2027`) to `name_to_pids` (cutting unmatched `availability-55` rookie rows from `487 -> 67`, matching Darryn Peterson, Koa Peat, Chris Cenac Jr., etc.) and extracted `_load_players_with_draft` so `test_apex_minutes.py` tests the real helper. Earlier prototypes that also switched upstream `minutes.py` to L2 and gated `prev_th[-15:]` significantly degraded 2024–26 `baseline_1wt_v2_t30` game margins (`+0.0155` pooled) and were rejected (ADR-0145). On the retained `minutes.py`, 2024–25 and 2025–26 `v2` minutes RMSE are identical to the prior live-parity run (`4.6825` and `5.1877`).
   - *`epm_game_engine.py` & `scripts/m15_epm_game_engine.py`:* added `bench_trim_team_minutes_240` (`exp(-x/12)` overflow trimming off the end of the bench before water-filling under `cap_minutes=42.0`, relaxing up to `48.0` when 5 positive-weight/eligible players remain while strictly preserving hard availability exclusions), switched `cond_min_v3` to L2 mean (`regression`) with causal early-season `clean_mpg` blending (`0.5 * exp(-(team_gnum - 1) / 3)`), added strictly incremental post-T−30 pre-tip upgrades (`t0_status == 'available'` on T−30 questionable/doubtful players -> `p_play >= 0.90`, never overriding `st_out == 1`; `762` upgraded rows + `666` downgraded rows across 2020–27), replaced static `court_clean` with strictly causal exponentially decayed league-wide HCA (`compute_causal_hca`, `decay=0.9992`, `prior_k=400`, `prior_mean=1.85`), and fixed 10 neutral-site training games in `scripts/m15_epm_game_engine.py` whose null `home` flag previously corrupted `y` (joining `logs_2027` to `designated_home` instead).
   - *Results vs. prior live-parity run (consistent single baseline, `newcomers` + `--snapshots`, `selected_ridge = 1500.0`):*
     - **Player minutes RMSE (`v3` improved every season):** `2024–25` `v2: 4.6825` / `v3: 4.6442 -> 4.6151` (G1–5 `4.1783 -> 4.1581`); `2025–26` `v2: 5.1877` / `v3: 5.1104 -> 5.0649` (G1–5 `5.9172 -> 5.7630`); `2026–27` `v2: 4.4843 -> 4.5030` overall (adds 263 Dec 30 rows from the newer refresh; on shared rows `v2` improves `4.4843 -> 4.4729` as 28 newly matched rookie OUTs drop from 4.8m to 0m) / `v3: 4.4600 -> 4.4499` (G1–5 `4.6229 -> 4.6156`).
     - **2022–24 DEV (`engine_v3_t0_late`, `ridge = 1500.0`):** Actual EPM `13.3728 -> 13.3705` (`−0.0023`; T−30 `min_v3` DEV `13.3712 -> 13.3721`); Opus Replica `13.3658 -> 13.3637` (`−0.0021`; T−30 `min_v3` DEV `13.3643 -> 13.3650`).
     - **2026–27 game margins (`n = 477`, EPM Published `13.9205`, in-sample for design choices):** Actual EPM `engine_v3_t0_late` improved `13.9843 -> 13.9633` (`+0.0428 [−0.038, +0.120]`, `r = 0.9873`, `SD = 1.099`); Opus Replica improved `13.9957 -> 13.9731` (`+0.0526 [−0.033, +0.127]`, `r = 0.9851`, `SD = 1.183`).
     - **Full per-season tradeoff disclosure (`engine_v3_t0_late` vs. prior live-parity run):** `2024–25` worsened `13.6257 -> 13.6385` (`+0.0128`, actual) and `13.6236 -> 13.6362` (`+0.0126`, replica); `2025–26` is essentially flat (`13.8514 -> 13.8507` actual, `13.8526 -> 13.8521` replica, with the slight drop driven by the neutral-site target fix); pooled 2024–27 moved slightly from `13.7792 -> 13.7807` (`+0.0015`, actual) and `13.7806 -> 13.7820` (`+0.0014`, replica). On pooled 2024–27 RMSE, the simpler `engine_v2_t30` arm (causal HCA + neutral-site fix without `v3`) wins at `13.7769` (actual) and `13.7789` (replica).

5. **Positional vacancy, pre-game expected spread & rejected screens (`epm_game_engine_results_v5_pos.json`, all of 2024–27 in-sample for design choices per ADR-0149 §2):**
   - *Adopted (`minutes_v3`, 100% EPM-free, strictly causal):* added positional vacancy (`pos_g`, `vac_same_pos_clean`, `vac_other_pos_clean`, `pos_rank_clean`) and pre-game expected spread magnitude (`pre_spread_abs`, using `p_play > 0.15` active `_act_clean` weights). Compared to `v3` (`epm_game_engine_results_v3.json`), `v3` player-minute RMSE improved in every season (`2024–25`: `4.6151 -> 4.6087`, `2025–26`: `5.0649 -> 5.0497`, `2026–27`: `4.4499 -> 4.4395`; G1–5 `2024–25`: `4.1581 -> 4.1543`, `2026–27`: `4.6156 -> 4.6134`, while `2025–26` G1–5 worsened `5.7630 -> 5.7796`). 2022–24 DEV is slightly worse/flat within seed noise (`DEV_t0`: `13.3705 -> 13.3711` actual, `13.3637 -> 13.3640` replica; `DEV_t30`: `13.3721 -> 13.3732`, `13.3650 -> 13.3659`), so the case for adoption rests on minutes RMSE and 2024–27 margins rather than DEV. On `engine_v3_t0_late`, every evaluation season improved across seeds 42 and 7: `2024–25` (`13.6385 -> 13.6357` actual; `13.6362 -> 13.6337` replica), `2025–26` (`13.8507 -> 13.8505`; `13.8521 -> 13.8514`), `2026–27` (**`13.9609`**, `+0.0405 [−0.042, +0.118]` actual; **`13.9716`**, `+0.0512 [−0.035, +0.124]` replica), and pooled 2024–27 (`13.7807 -> 13.7791` actual; `13.7820 -> 13.7804` replica; pooled `SD` tightened `1.994 -> 1.988` / `2.062 -> 2.056`, while 2026–27 `SD` widened slightly `1.099 -> 1.113` / `1.183 -> 1.200`). Note that the simpler `engine_v2_t30` arm still has the lowest pooled 2024–27 RMSE (`13.7769` / `13.7789`).
   - *Screened & rejected (not adopted):* pairwise teammate with/without minute lift (`ww_min_lift` — 3-seed ablation by Opus 5.6 showed dropping it improved both DEV T−0 and pooled RMSE across seeds 42, 7, and 11 for both sources), player-level box-skill Game-Optimized interaction shifts (`DEV 23–24`: `13.2104 -> 13.2114`, `2026–27`: `13.9633 -> 13.9643`), causal opponent-adjusted SRS team residual (`DEV 23–24`: `13.2104 -> 13.2131`; improved 2026–27 `13.9633 -> 13.9594` but rejected on DEV), daily league centering of `o`/`d` (invariant under home-minus-away differencing), and excluding 2020–21 COVID seasons from game-head training (`DEV 23–24`: `13.2104 -> 13.2821`, `2026–27`: `13.9633 -> 13.9752`; improved pooled actual EPM `13.7807 -> 13.7780` but rejected on DEV).

## Run it

```sh
uv run python scripts/m15_epm_game_engine.py [--snapshots SNAPSHOTS] UPSTREAM RUN3 FORECASTS OUT
```
