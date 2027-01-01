# Game margin engine & minutes tightening for the EPM replica (#1047)

**Tightening pre-game minutes (`minutes_v3`) and the walk-forward game margin head cuts the 2026–27 RMSE gap to EPM's published predictions nearly in half—from `+0.1252` to `+0.0638` for actual EPM exports (−49.0%) and from `+0.1392` to `+0.0768` for Opus's daily EPM replica (−44.8%), with 2026–27 95% weekly CIs spanning zero (`r = 0.986` and `0.983`). Across all 2,937 common games of 2024–27, the tightened pipeline significantly beats the 1-weight `minutes_v2` baseline (`−0.054` and `−0.061` RMSE), with an observed difference of `0.0016` RMSE between actual EPM and the replica (`13.7832` vs. `13.7848`).**

Evidence: **Experimental**, retrospective diagnostic. No market/Vegas columns were read (ADR-0084). EPM values are from [Dunks & Threes](https://dunksandthrees.com), private exports, non-commercial, aggregates only (ADR-0148, ADR-0149). Nothing here is adopted into live or frozen trial models.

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

- **Point estimate on 2026–27 still trails EPM Published:** A CI spanning zero does not prove equivalence; point estimates remain `+0.0638` (actual EPM) and `+0.0768` (replica) behind EPM Published on `n = 477`, with `1.15–1.25` pt residual SD. Remaining sources include post-T−30 December scratches not in `full-v6`, EPM's undocumented per-game skill conditioning layer, and 477-game sampling variance.
- **Retrospective / exposed seasons:** 2024–27 EPM exports and published forecasts were inspected during diagnosis; genuine prospective proof requires unseen future games.
- **ADR-0149 boundary:** Opus's daily replica was fit to 2019–26 EPM exports; using its ratings in live/trial models requires explicit maintainer authorization.

## Run it

```sh
uv run python scripts/m15_epm_game_engine.py UPSTREAM RUN3 FORECASTS OUT
```
