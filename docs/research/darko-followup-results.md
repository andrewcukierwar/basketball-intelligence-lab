# DARKO follow-up replays

These experiments use NBA data and compare against the frozen BIL models from #125, #298 and #305. The 2023–25 box and Gold possession panels were inspected in earlier M9 work. The experiments support historical model comparisons. A prospective evaluation would require a later cohort.

## #306 Career history and stat-level boosting

The archive contributes 451,551 positive-minute appearances from 2001–02 through 2017–18. In the 56,190 scoring player-games, 19,309 from 185 distinct players gain earlier evidence. A player's first appearance in the 2018 panel can therefore occur well into their career. The 2001 archive boundary can still left-censor careers.

The day-clock decay reuses the #32 ratio-of-discounted-counts form, with five units of shrinkage toward the strictly earlier league rate. Each stat chooses among eight half-lives from 30 to 3,840 days using expanding development windows. The outer Kalman parameters come from the frozen #298 run. Within each fold, forecasts use box rows from earlier dates. Boosting learns from the 2021–22 and 2022–23 out-of-fold forecasts. Its two-input arm sees the target stat's decay and Kalman predictions. The cross-stat arm sees both predictions for all 13 stats. The frozen #125 comparator uses its registered inputs and reports the common support subset. The rolling baseline uses the last 10 appearances with a league fallback.

The selection rule uses 2023–24 and starts from the 2018-start Kalman baseline. A candidate advances when it reduces exposure-weighted MSE and the upper endpoint of its paired player-bootstrap interval is below zero. The next season scores the selected rates and tests the substitution in the frozen #305 Box DPM head. Holding the head and companion inputs fixed tests whether the rate substitution transfers to impact prediction.

Only defensive rebounds advanced, using Kalman with the longer warm-up. Its 2024–25 exposure-weighted MSE was 8.66264 versus 8.66274 for the 2018-start forecast. Substituting it into Box DPM changed possession MSE by +0.00211 [−0.00015, +0.00581] over 208,155 matched Gold possessions. The frozen #305 skill inputs remain the better-supported impact default. The #125 comparator reproduced canonical rate snapshots to floating-point precision on five audited dates.

## #307 Rookie prior

The calibration period ends on July 1, 2019. The outer cohort covers the 2019–20 through 2022–23 debut seasons. The crosswalk uses exact normalized names within the season to join the NBA bio archive to NBA IDs in the season's roster. It uses the #217 birth-date ledger and same-season roster height. A collision or an incomplete record receives the common prior. Explicit undrafted records form their own group. The analysis excludes debut records from the first three archive seasons because earlier NBA service is uncertain there.

| Debut season | Lottery | Later pick | Explicitly undrafted | Draft field missing | All three inputs |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2019–20 | 14 | 39 | 50 | 15 | 103 |
| 2020–21 | 14 | 41 | 21 | 18 | 76 |
| 2021–22 | 14 | 40 | 31 | 41 | 86 |
| 2022–23 | 13 | 29 | 24 | 19 | 66 |

The ridge prior improved first-25-game exposure-weighted MSE on 9 of 13 lottery stats, 10 of 13 later-pick stats and 11 of 13 undrafted stats. FGA per 36 coverage over those games was 95.6%, 96.1% and 95.7% respectively under nominal 95% Gaussian predictive intervals. The 93 fallback players in the FGA comparison received identical estimates from both arms. The replay updates the prior through the first 25 appearances and reports the debut and first 10 separately. It remains distinct from the in-career aging ablation. Subsequent appearances from 2023–25 follow the eligible debut cohort where available. One 2021–22 player was flagged for earlier bio evidence and excluded from the rookie evaluation.

The retrospective height archive provides season-level evidence. It lacks timestamped releases for historical pregame roster membership. The historical crosswalk is dated at debut for this reason. The live as-of API can accept separately dated pre-debut attributes and uses the common prior before those attributes become eligible.

The source was the NBA Stats season bio export mirrored by [NBA Players Data](https://www.kaggle.com/datasets/justinas/nba-players-data). The pinned CSV ends in 2022–23. Its SHA-256 is `993129eeb859a053103d3db24cc85da7350a389de324e2f0345eed8656d8c096`.

## #308 Separate on/off component and the career blend

The reference arm estimates H730 zero-prior RAPM independently of Box DPM with the #305 O/D penalties, then applies the published career-possession weights. Both O/D ratings use positive values for favorable impact. The components share a league translation so the combined rating is exposure-centered, the formula holds exactly, and the zero-exposure player retains their Box DPM. Career exposure is the mean of the offensive and defensive row counts, in the per-side units used by the published curve. It includes 2,302,674 eligible rows from 11 pre-2018 seasons in the #168 registration audited by #171. Seasons with coverage gaps still truncate careers. The last cutoff identifies 441 rated players with pre-2018 box service.

Compared weekly on 418,479 Gold regular-season possessions and 2,455 team games, the explicit blend improved over Box DPM alone. It fell behind the incumbent prior-centered estimator by 6.07 possession MSE [4.87, 7.31] and 0.297 points of team margin RMSE [0.217, 0.373] using week-cluster intervals for margin. All team arms use the same #39 minutes and pace and the same #305 calibration. Keep the prior-centered model.

Separately, the last-cutoff Box DPM and on/off agreement is approximately 0.64 on offense, 0.38 on defense and 0.57 on total. Lineup standardized predictive residual RMS is near 1 across comparable future exposure bands. The nominal 95% Gaussian possession interval covers roughly 99.9% across those bands. The observations are discrete and the working diagonal variance ignores coefficient covariance. This is a lineup predictive diagnostic. There is no future outcome for the 35,439 known-player weeks with zero new Gold possessions.

## #309 Next-game box forecasts

The historical replay fits context adjustments in 2023–24 and scores 2024–25. Per-stat context arms use #239 state for home/away, rest, opponent and season phase. Team change marks an appearance within the first five appearances after a roster move observed in box history. Rest/travel uses a venue-change proxy with strictly earlier team venue history. All arms share the same prior-ten-game pace and frozen #39 expected minutes. The role-based minutes candidate has 8.02 minutes MAE across the matched candidate pool, versus 6.95 for #39. Forecasts retain #39 for expected box totals and report role probabilities and minutes conditional on playing as separate fields. The actual-minutes calculation is a separately labeled diagnostic.

| Context arm | Points RMSE | Rebounds RMSE | Assists RMSE | Threes RMSE |
| --- | ---: | ---: | ---: | ---: |
| Neutral | 6.5285 | 2.6583 | 1.8346 | 1.1487 |
| Opponent | 6.5275 | 2.6579 | 1.8359 | 1.1490 |
| All context | 6.5287 | 2.6575 | 1.8356 | 1.1491 |
| All context plus shot mix | 6.5272 | 2.6575 | 1.8356 | 1.1485 |

With #39 minutes held fixed, the opponent arm reduced points and rebound MSE by small amounts with paired game-cluster intervals below zero. Neutral rates had lower assist error. Rim and corner-three history helped relative to the full context arm among 36,036 candidates with at least 20 earlier charted attempts. Its paired MSE changes were −0.01986 [−0.03083, −0.00817] for points and −0.00146 [−0.00210, −0.00077] for threes. The corresponding intervals against neutral included zero. The dated forecast file retains neutral rate projections, with the opponent and shot results available as separate historical comparisons. The #306 rate substitution did not qualify as a replacement for the #297 parent used here.

Move-specific points intervals were wider than stable-player intervals at the same expected minutes. Empirical coverage was 86.6% after moves and 88.9% otherwise against the 90% target.

Historical role evaluation covered 38,405 recent-team candidates. Opening-stint lineup coverage supported a starting proxy for 37,620. The play and starting Brier scores were 0.1711 and 0.1017, compared with 0.2217 and 0.2169 for the respective historical base rates. Positive-minute conditional minutes MAE was 5.54. The 12,732 historical nonappearances represent recent-team candidates. The dated roster path supports eligibility when a verified roster is supplied. The replay did not compute eligible DNP scores. Across both seasons 1,266 observed appearances fell outside the historical candidate pool.

A separate November 27–30, 2026 replay used the archived #170 rosters at 09:00 ET. The roster clock uses the archive's HTTP Last-Modified timestamps, as in #170. The schedule-at-origin files were unavailable locally, so the replay produced team forecasts before linking the finalized #303 game calendar for scoring. #303 supplied only the calendar and outcomes. Prior-season box and opening-lineup history provided the forecast inputs. This linked 1,160 roster-game rows across 66 team-games. There were 848 ESPN outcomes, including 152 explicitly labeled DNPs, and 312 rows without a joined label. Mean predicted play probability for explicit DNPs was 0.296. Play Brier was 0.357, start Brier was 0.227, and conditional minutes MAE was 7.28 on this small archive slice. This is a retrospective roster-clock evaluation. The dates and cohorts are distinct from the 2024–25 historical replay.

Shot charts contained 1,312 games in 2023–24 and 1,314 in 2024–25 including playoffs. They matched 24,380 and 24,323 positive-minute regular-season candidate rows. Minutes, starts, pace, basic shot mix and box skills are represented. Remaining families include play-type and touch context, rebound chances and contested rebounds, and defensive matchup/tracking details. The [#257 aggregate preflight](tracking-aggregate-preflight.md) provides historical coverage by season and a limited path for rebounding. For example, its 2017–18 regular-season sample joined 527 of 540 box players and covered 23,167 of 26,104 box player-games by reported tracking counts. Those season-level totals cannot be used as a pregame player-game feature. The next addition should use dated player-game rebounding chances after coverage can be measured by season.

## Replay commands

Run from the repository root with its local `data/raw` and `data/processed` archives available. Place result receipts and forecast artifacts outside tracked source.

```sh
uv run python -m bil.models.darko.career_projection --box-dpm --output /tmp/bil-306-results.json
uv run python -m bil.models.darko.rookie_prior --bios /tmp/all_seasons.csv --output /tmp/bil-307-results.json
uv run python -m bil.models.darko.oncourt_blend --output /tmp/bil-308-results.json --ratings /tmp/bil-308-ratings.csv.gz
uv run python -m bil.models.darko.box_forecast --output /tmp/bil-309-results.json --forecasts /tmp/bil-309-forecasts.csv.gz
uv run python -m bil.models.darko.verified_box_forecast --output /tmp/bil-309-roster-results.json --forecasts /tmp/bil-309-roster-forecasts.csv.gz
```
