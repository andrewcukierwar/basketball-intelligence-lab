# Historical T−0 margin challenger · #1029

**Latest test: [round 26](#round-26-learned-persistence), 0/12 above 0.5.** No model adopted.

## Round 1: last published report

**Target missed.** No season beat the selected closing spread by more than 0.5 RMSE points. Six of twelve had a positive gain. No promotion, no trial change. These are exposed historical NBA regular seasons with #671 closing coverage, not witnessed T−0 forecasts. No 2026–27 games. The archive has no verified pre-tip starting fives for this study; the new tip-time information is limited to timestamped injury updates. **Every qualifying late list was published exactly 15 minutes before scheduled tip** (6 team-games in 2022–23, 6 in 2024–25, 1,640 in 2025–26). This tests the last published report, not complete T−0 information. Nine seasons test the base forecast alone.

## Paired margin RMSE (points)

Gain = close RMSE minus candidate RMSE, **positive favors candidate**. Test `> 0.5` separately on every season, not the rounded values or the pooled result. Parentheses: descriptive 95% percentile intervals, 10,000 resamples of whole Monday–Sunday weeks, paired across arms, seed 1029. Not adjusted for development searches or multiple comparisons. Revised = games whose predicted margin changed by more than 1e−8 from late news.

| Season | Games | Close | Candidate | Gain (95% interval) | Revised |
|---|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.725 | 12.092 | −0.367 (−0.592, −0.160) | 0 |
| 2015–16 | 1,230 | 11.573 | 11.669 | −0.096 (−0.226, +0.035) | 0 |
| 2016–17 | 1,230 | 12.404 | 12.549 | −0.145 (−0.292, +0.010) | 0 |
| 2017–18 | 1,230 | 12.230 | 12.420 | −0.190 (−0.370, −0.031) | 0 |
| 2018–19 | 1,230 | 12.810 | 12.793 | +0.018 (−0.090, +0.120) | 0 |
| 2019–20 | 1,057 | 12.750 | 12.765 | −0.015 (−0.161, +0.108) | 0 |
| 2020–21 | 1,080 | 13.580 | 13.691 | −0.111 (−0.245, +0.015) | 0 |
| 2021–22 | 1,230 | 13.637 | 13.464 | +0.174 (+0.062, +0.280) | 0 |
| 2022–23 | 1,230 | 12.490 | 12.445 | +0.045 (−0.073, +0.164) | 1 |
| 2023–24 | 1,230 | 13.572 | 13.523 | +0.049 (−0.098, +0.206) | 0 |
| 2024–25 | 1,230 | 13.558 | 13.478 | +0.079 (−0.030, +0.195) | 2 |
| 2025–26 | 1,230 | 13.912 | 13.844 | +0.068 (−0.048, +0.192) | 36 |
| **All** | **14,437** | **12.870** | **12.905** | **−0.035 (−0.078, +0.007)** | **39** |

All 14,439 calendar games predicted. Only `0021900419` and `0021900591` lack selected closes. The ten games without JALEN in the last two seasons are retained, unlike the narrower [earlier benchmark](m15-historical-market.md). The scorer negates the home handicap for home-minus-away margin, using only the pinned #671 line of record under ADR-0084. Historical quotes are not necessarily timestamped at the scheduled tip.

## Model and limitations

- 2012–14 warmup; team strength updates after the whole date, opponent and schedule adjusted, discounting some three-point and free-throw variance. Carry 60% through the offseason. In 2014–15 use this alone. Without JALEN but with H2, blend 30% team with 70% H2 shrunk a quarter toward schedule. In 2015–16 this scored 11.669 vs H2's 12.119, still behind close.
- From 2018–19 use the archived H2/JALEN v1 mean where both exist. Estimate a single correction for the difference in teams' decaying residual form, by ridge on **earlier seasons only** starting in 2018–19. Development through 2023–24 included alternative rates, roster strength, shooting discounts and calibration regressions against actual margins. Final specification frozen at `321f1a7c` before adding the last two seasons and scoring against prices. All seasons previously exposed in the project. Archived model training, roster and timestamp lineage not independently certified here.
- From 2018–19 take the earlier scheduled tip from the mirror and same-ET-date ESPN crosswalk. When the archived ESPN-first T−30 cutoff could reach tip (`0022200503`, `0022400703`), revert to team alone. Four postponed 2025–26 games retained earlier, stale archived cutoffs. Compare last reported lists at or before T−30 and strictly between T−30 and tip, preferring official PDFs on ties. Only explicit new or changed **out** or **available** marks change play weights to zero or one. Reallocate 240 minutes capped at 48, add change in daily net rating weighted by minutes/48. This is an approximate adjustment, not a refit. No postgame starters, actual minutes or inactive lists used as tip-time news. Publication time does not prove ingestion. No verified last-minute input before 2018–19.
- The 54 qualifying marks changed just 39 game forecasts. Pooled RMSE before the update: 12.90551; after: 12.90492. Even setting squared error to **zero** on just those games while holding all others fixed would give at best −0.011 pooled gain and +0.328 in 2025–26. This is a bound for this subset, not for all possible new information. On the 9,517 matched games from 2018–19 the archived control with fallbacks scored 13.26090 vs candidate 13.26074 and close 13.30289. The candidate trailed the control in both final seasons. Additional tuning on these closing results is not warranted.

## Reproduce privately

From the research checkout, with its `src` first on `PYTHONPATH`, the project's Python environment and `ROOT` pointing to the checkout holding private archives:

```sh
export PYTHONPATH="$PWD/src"
build="$ROOT/artifacts/apex-upstream/check-1000-82e80533"
out=$(mktemp -d)
python scripts/tip_margin_replay.py "$ROOT/data" "$build" "$out/predictions.csv" --end 2026
python scripts/tip_margin_score.py "$out/predictions.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

The replay defaults to development only. It will not overwrite the output. Scoring requires the exact full ledger and prices by SHA-256; differing environments may change CSV bytes. Do not commit or redistribute the private files.

## Round 2: possession state plus workload (2026-12-29)

**0/12 pass, 7/12 smaller wins.** This is an exposed follow-up, not a fresh holdout. The earlier results were known. No closing spread enters the model or loss. Locked model `4f10eef0` before the through-2026 run, scorer `6caebd3c`. Same paired games and intervals as above. No extension to the last-report information set.

| Season end | Round 1 | Physical only | Round 2 | Gain vs close (95% interval) |
|---|---:|---:|---:|---:|
| 2015 | 12.092 | 12.082 | 12.077 | −0.352 (−0.575, −0.145) |
| 2016 | 11.669 | 11.664 | 11.660 | −0.087 (−0.227, +0.055) |
| 2017 | 12.549 | 12.547 | 12.544 | −0.140 (−0.282, +0.012) |
| 2018 | 12.420 | 12.418 | 12.406 | −0.176 (−0.374, +0.008) |
| 2019 | 12.793 | 12.780 | 12.771 | +0.039 (−0.069, +0.145) |
| 2020 | 12.765 | 12.758 | 12.733 | +0.017 (−0.117, +0.138) |
| 2021 | 13.691 | 13.679 | 13.668 | −0.088 (−0.224, +0.040) |
| 2022 | 13.464 | 13.455 | 13.451 | +0.186 (+0.071, +0.296) |
| 2023 | 12.445 | 12.448 | 12.459 | +0.031 (−0.096, +0.158) |
| 2024 | 13.523 | 13.503 | 13.501 | +0.071 (−0.083, +0.233) |
| 2025 | 13.478 | 13.480 | 13.483 | +0.074 (−0.044, +0.195) |
| 2026 | 13.844 | 13.836 | 13.836 | +0.077 (−0.035, +0.188) |
| **Pooled** | **12.905** | **12.898** | **12.893** | **−0.023 (−0.067, +0.019)** |

The physical arm corrects the original predictions using the prior four days' excess minutes and distance weighted by player minutes, plus the prior 60 days' open-shot share differential (#672). The full arm adds an intercept, schedule density, proximity to the playoff cutoff late in the season, and the difference between fast and slow opponent-coupled Kalman filters. The filters downweight blowouts and blend actual and shooting-regressed possession outcomes. All teams update together after each game date. Per-season ridge fits use prior seasons only; 2014 alone seeds the 2015 correction using the raw filter instead of a round-one prediction. No same-day tracking rows. Exertion also partly counts games because the fixed centering constant does not follow changing league averages. Tracking publication times are not proven, and the schedule is as played.

Five filter speeds, shot-clock transition tendencies, lineup-adjusted strength, rest/travel, ball movement, incentives, ridge and boosted residuals were screened against actuals through 2024. The final model improved on round one in 10 of 12 seasons, but by 0.0139 pooled in development vs just 0.0017 in the two subsequent seasons. It trailed physical alone in 2023, 2025 and 2026 (13.83589 vs 13.83570 in the last). No promotion.

After the commands above, with the same environment:

```sh
python scripts/tip_state.py "$build" "$ROOT/data/processed" "$out/predictions.csv" "$out/round2.csv" --end 2026
python scripts/tip_margin_score.py "$out/round2.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

## Rounds 3 and 4: prior player impact × rotation (2026-12-29)

Both **0/12**. These are exposed historical fits. The new component only covers the first four seasons, which lack comparable official injury lists. This limit was chosen **after** screening against observed margins: a half blend hurt in all six seasons ending 2019–24. The weight and target blend were also screened on the reported early seasons. All seven smaller wins and the best gain (+0.186 in 2022) come unchanged from round two. No new T−0 feed or adoption.

| Ending | Close | R2 | R3 regular history | R4 + preseason | R4 gain vs close |
|---|---:|---:|---:|---:|---:|
| 2015 | 11.725 | 12.077 | 11.975 | 11.971 | −0.246 |
| 2016 | 11.573 | 11.660 | 11.606 | 11.601 | −0.028 |
| 2017 | 12.404 | 12.544 | 12.480 | 12.494 | −0.090 |
| 2018 | 12.230 | 12.406 | 12.417 | 12.415 | −0.185 |
| **All 12 pooled** | **12.86988** | **12.89322** | **12.87656** | **12.87686** | **−0.00698** |

The player arm estimates opponent-adjusted player impact from up to 36 earlier months of fractional possession segments (80% actual, 20% shooting-regressed). The 2012–13 panel ends one day early. A boosted tree fits minutes on earlier seasons only. The rotation uses earlier dates only and cannot see same-day trades. Relative minute weights sum to five. The player forecast gets 40%, reduced when the thinner team projects under 200 minutes. Missing ratings default to −2.5.

**Correction:** R3 used prior regular-season boxes only. A supplementary preseason source had no relevant rows. Opus caught this; the default now explicitly skips preseason and reproduces R3 byte for byte. Opening candidate pools covered only about 69% of minutes. R4 is a corrected follow-up after seeing R3, not an independent confirmation. It keeps the same formula but includes dated #938 `stats-mirror-936-v2` boxes and v3 dates before season debut. Six team boxes under 235 minutes were discarded. The remaining 15,725 player rows cover 30 teams in each of six training/scoring years. `--preseason` refuses missing team-opener feature coverage; it does not guarantee every game is recorded. R4 improves three seasons slightly but worsens 2017 enough to offset that.

```sh
python scripts/tip_rotation.py "$build" "$ROOT/data/processed" "$out/round2.csv" "$out/round3.csv"
python scripts/tip_rotation.py "$build" "$ROOT/data/processed" "$out/round2.csv" "$out/round4.csv" --preseason
for n in 3 4; do
  python scripts/tip_margin_score.py "$out/round$n.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
done
```

## Round 5: separate offense and defense with a learned box prior

**Miss: 0 of 12 gains >0.5.** Retrospective and repeatedly exposed, not a claim of parity. Pooled on the 14,437 pairs: model **12.87003**, #671 **12.86988**, gain **−0.00015** (paired week interval −0.041 to +0.040). The seven smaller wins and the best season (+0.186 in 2021–22) carry over unchanged from round 2. The arm changes only the four seasons before the injury archive. It loses all four to the close and makes 2017–18 worse than rounds 2–4.

| Season | R2 | R3 | R5 | Close − R5 | 95% paired week interval |
|---|---:|---:|---:|---:|---:|
| 2014–15 | 12.077 | 11.975 | 11.909 | −0.184 | −0.380 to −0.006 |
| 2015–16 | 11.660 | 11.606 | 11.594 | −0.021 | −0.136 to +0.094 |
| 2016–17 | 12.544 | 12.480 | 12.464 | −0.059 | −0.214 to +0.094 |
| 2017–18 | 12.406 | 12.417 | 12.428 | −0.198 | −0.374 to −0.049 |

This keeps R3's regular-only player pools (about 69% of actual opening-game minutes covered) and allocation, replacing its single player coefficient with separate offensive and defensive estimates. Each month, using **only earlier months**, center each player's effects on a ridge prediction from lagged box profiles. Fit the mapping on player lineups explaining fractional possession outcomes with a monthly intercept absorbed. Shrink to this prior with 4,000 possession-equivalents per role. Use the same 80/20 raw/adjusted target combination as R3. No postgame lineup or actual playing time for the predicted game.

Screened multiple variants on development outcomes through 2023–24 (box-only, two penalties with and without learned priors, mixed role penalties and alternative minutes). Modern seasons didn't support replacing the existing blend. Prior lines and results were already seen. Intervals do **not** account for repeated selection. On the build and environment above, with a fresh output path:

```sh
PYTHONPATH=src python scripts/tip_rotation.py "$build" "$ROOT/data/processed" "$out/round2.csv" "$out/round5.csv" --split
python scripts/tip_margin_score.py "$out/round5.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

Forecast code `a65fa175`, scorer `6ada0887`, ledger SHA-256 `ebf54c26b836da5517c206af17f02975270080b6ab1e3166c2cdfe944d439efc`. Opus 5.6 independently reproduced the ledger and scores, perturbed future inputs and confirmed the sign and scale with a separate calculation. No adoption.

## Round 6: simulated stakes before injury coverage

**Still 0/12 over 0.5; no adoption.** Pooled 12.86644 versus 12.86988, paired gain +0.00343 (95% weekly interval −0.036 to +0.044). This is not evidence of parity or superiority. The same seven positive seasons from round 2 carry over unchanged, as does the 2020–21 loss. Only these four change:

| Season | R5 | R6 | Close − R6 |
|---|---:|---:|---:|
| 2014–15 | 11.909 | 11.897 | −0.172 |
| 2015–16 | 11.594 | 11.602 | −0.029 |
| 2016–17 | 12.464 | 12.443 | −0.039 |
| 2017–18 | 12.428 | 12.409 | −0.179 |

For teams with at most 28 games left, simulate 512 finishes given pre-day wins and losses, a 14–14 prior and the regular season length. Compare a win tonight to a loss on the same draws. A team's features are (probability of missing the top eight even if it wins)⁴ and (probability of making the top eight even with a loss) × (probability its rank is unchanged). Ramp up over 12 games. Learn the coefficients −1.605 and −2.699 against a simple strength baseline on seasons ending 2005–2014 only, then apply the home-minus-away difference to the R5 forecast. The fit uses team sums of player points, not independently audited official scores. No market features. Approximation: independent remaining wins, random tiebreakers, no divisions or future schedules. This also assumes one extra game for Boston and Indiana in 2012–13. Possible overlap with R2's race term.

Retrospective and exposed: screened ten sets of stakes terms and three penalties (20, 100, 500) on seasons ending 2015–24; chose two terms, penalty 100 and the earlier no-report arm with results in view. Intervals ignore this selection. All three penalties hurt 2015–16. Opus 5.6 independently reproduced `a0eb97d2..62d02ecb`, found three other seeds at 12.8659–12.8660 pooled and verified that perturbing margins from 2017-03-15 or dropping later games left earlier features intact. Model `d71ea884`, SHA-256 `24444448c6a538703247f6cafd3e7b868f8158e8fab3747efd76d10d307bd0ce`.

```sh
PYTHONPATH=src python scripts/tip_stakes.py "$build" "$out/round5.csv" "$out/round6.csv"
python scripts/tip_margin_score.py "$out/round6.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

## Round 7: matching projected scorers to defenders

**0 of 12 over 0.5.** Retrospective, previously exposed, not adopted. Pooled +0.00451, paired 95% weekly interval [−0.03498, +0.04445]. **Worse after development**: pooled across seasons ending 2025 and 2026, R6 13.6607 → R7 13.6620, while 2020–24 improved by 0.0031. Intervals ignore selection. The development screen compared six options for seasons ending 2020–24. The selected interaction helped on all five; it helped 2024–25 but hurt 2025–26. These last two already had published scores. The seven seasonal wins originate in round two; not evidence of a prospective edge.

| Season | Games | Close | R7 | Gain | Error² reduction still needed¹ |
|---|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.725 | 11.897 | -0.172 | 10.98% |
| 2015–16 | 1,230 | 11.573 | 11.602 | -0.029 | 8.92% |
| 2016–17 | 1,230 | 12.404 | 12.443 | -0.039 | 8.48% |
| 2017–18 | 1,230 | 12.230 | 12.409 | -0.179 | 10.64% |
| 2018–19 | 1,230 | 12.810 | 12.771 | +0.039 | 7.09% |
| 2019–20 | 1,057 | 12.750 | 12.731 | +0.020 | 7.41% |
| 2020–21 | 1,080 | 13.580 | 13.667 | -0.087 | 8.40% |
| 2021–22 | 1,230 | 13.637 | 13.441 | +0.196 | 4.47% |
| 2022–23 | 1,230 | 12.490 | 12.458 | +0.032 | 7.37% |
| 2023–24 | 1,230 | 13.572 | 13.500 | +0.072 | 6.24% |
| 2024–25 | 1,230 | 13.558 | 13.479 | +0.078 | 6.16% |
| 2025–26 | 1,230 | 13.912 | 13.842 | +0.070 | 6.11% |
| Pooled | 14,437 | 12.870 | 12.865 | +0.005 | 7.55% |

¹ Fraction of **remaining** mean squared error to remove just to tie the threshold, `1 − ((close_RMSE − 0.5) / R7_RMSE)²`. Need strictly more. This describes the size of the gap, not an irreducible-error estimate.

Historical assignment and box totals from 520 to 3 days before the game describe defensive roles, opponent difficulty, offensive creation and a size proxy. Pair projected T−30 players by size and offensive load versus assignment difficulty. Iteratively normalize the matrix to approximate projected minute shares and subtract a random matching with the same budgets. Home-minus-away differences in six load-weighted assignment statistics predict round-six residuals by ridge regression on earlier seasons (2018–19 onward). There are no verified pre-tip assignments or publication clocks here. No claim that historical matchup records were delivered on this schedule. No market information in the model. One statistic combines the other five, so individual ridge coefficients are not separately interpretable. These later snapshots can include revisions.

Leave 2014–15 through 2018–19 unchanged, skip two clock exceptions and zero the adjustment for 26 games with the same player projected on both teams. No deletion or postgame resolution. Parent scores including any inherited roster error stay in the denominator. The development prefix through 2023–24 exactly matches the full ledger's first 11,979 forecasts. Model `31ae81f9`, scorer `7c7e80df`, SHA-256 `d2d9eeaeca492362c6ce97a792d000a047f21804ca0a1e3b7b921d77c179ee73`.

```sh
PYTHONPATH=src python scripts/tip_assignments.py "$build" "$ROOT/data/processed" "$out/round6.csv" "$out/round7.csv" --end 2026
python scripts/tip_margin_score.py "$out/round7.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

Opus 5.6 independently reproduced the ledger and scores, confirmed the 26 cross-team fallbacks plus both clock conflicts, and perturbed assignment and box counts from 2023-01-08: January 11 was the first date to change. No blockers to recording a negative result.

## Round 8: defensive shooting by location

**0/12 above 0.5; seven smaller wins.** Pooled gain +0.00668 (paired weekly 95% interval −0.03321 to +0.04665). No evidence of a reliable advantage. The same seasons are exposed, not a prospective test. No new tip-time facts, no 2026–27 games, no market inputs. The parent is R6, **not** the assignment experiment.

| Season | Games | Close | R6 | R8 | Gain vs close |
|---|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 11.89749 | 11.89749 | -0.17236 |
| 2015–16 | 1,230 | 11.57261 | 11.60195 | 11.59996 | -0.02734 |
| 2016–17 | 1,230 | 12.40432 | 12.44342 | 12.44395 | -0.03962 |
| 2017–18 | 1,230 | 12.23005 | 12.40862 | 12.40735 | -0.17730 |
| 2018–19 | 1,230 | 12.81026 | 12.77107 | 12.76628 | +0.04398 |
| 2019–20 | 1,057 | 12.75021 | 12.73282 | 12.72296 | +0.02725 |
| 2020–21 | 1,080 | 13.58005 | 13.66762 | 13.66709 | -0.08704 |
| 2021–22 | 1,230 | 13.63715 | 13.45108 | 13.44481 | +0.19234 |
| 2022–23 | 1,230 | 12.48998 | 12.45927 | 12.45555 | +0.03443 |
| 2023–24 | 1,230 | 13.57195 | 13.50059 | 13.50464 | +0.06731 |
| 2024–25 | 1,230 | 13.55752 | 13.48320 | 13.47663 | +0.08088 |
| 2025–26 | 1,230 | 13.91243 | 13.83589 | 13.82734 | +0.08509 |
| All | 14,437 | 12.86988 | 12.86644 | 12.86320 | +0.00668 |

We screened six groups at three half-lives (5, 20, 55 games) through 2023–24, including separate rim protection and shot-contest tracking. The best development mean came from the five-game defensive chart features only. Relative to R6, pooled RMSE fell by 0.00229 through 2023–24 and by 0.00757 across the last two previously exposed seasons. The search is not reflected in the interval.

The #740 pinned regular-season shot charts start in 2011–12. For regulation attempts, estimate baseline scoring by distance, action, value, corner and late-clock bucket. Separately estimate prior shooter skill relative to the league by area. Both estimates use earlier seasons only (0.75 carry). Split actual minus estimated points into rim, other twos and threes. Assign these three rates and the two estimated components to the opposing defense per 100 attempts. Average only earlier team games, carrying across summers. Fit home-minus-away corrections to R6 errors with ridge penalty 7,500 on previous seasons only; 2014–15 stays unchanged. Game dates, not archive delivery timestamps, govern the historical observations. The archives may contain revisions; shot action is recorded after the play. None of these are live T−0 captures.

Model `c7581ba9`, scorer `301ae452`, SHA-256 `7ded4658b3c8e4de9bbf6c662695a0df47b0ad4db89ea0e9b4e020433c92b738`. The `--end 2024` replay and the first 11,979 rows of the complete forecast matched byte for byte.

```sh
PYTHONPATH=src python scripts/tip_spatial.py "$ROOT/data" "$build" "$out/round6.csv" "$out/round8-schedule.csv"
python scripts/tip_margin_score.py "$out/round8-schedule.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

Opus 5.6 found a reproducibility blocker in the first implementation: ten games in the last two seasons lacked home flags in player logs. Row order could reverse a correction and affect the following season's fit. Retired the original `013193bd…` ledger. Use the same designated calendar as R1 from 2012–13 onward, use team logs only for the 2011–12 warm-up and reject missing flags. The two complete corrected runs are byte-identical. This changes the reported gain from +0.00662 to +0.00668 without changing the outcome.

Opus 5.6 then reproduced `7ded4658…` in four fresh runs, one with default thread settings. Independent rescoring matched every row. No blockers remain for recording this negative result.

## Round 9: opponent graph and venue effects

**0/12 over 0.5, seven smaller wins; no adoption.** R9 compared with the #671 close: +0.01153 RMSE pooled (paired weekly 95% interval −0.02832 to +0.05173). Against R8 it gained 0.00734 on the first ten seasons but **lost 0.00643** over the latest two (13.65954 vs 13.65311), worsening both. The interval ignores prior selection. All seasons are exposed; this is not a verified T−0 or prospective test.

| Season | Games | Close | R8 | R9 | Gain vs close |
|---|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 11.89749 | 11.88046 | -0.15533 |
| 2015–16 | 1,230 | 11.57261 | 11.59996 | 11.61057 | -0.03796 |
| 2016–17 | 1,230 | 12.40432 | 12.44395 | 12.44368 | -0.03935 |
| 2017–18 | 1,230 | 12.23005 | 12.40735 | 12.41120 | -0.18115 |
| 2018–19 | 1,230 | 12.81026 | 12.76628 | 12.74294 | +0.06733 |
| 2019–20 | 1,057 | 12.75021 | 12.72296 | 12.71246 | +0.03775 |
| 2020–21 | 1,080 | 13.58005 | 13.66709 | 13.65856 | -0.07851 |
| 2021–22 | 1,230 | 13.63715 | 13.44481 | 13.43417 | +0.20297 |
| 2022–23 | 1,230 | 12.48998 | 12.45555 | 12.45274 | +0.03724 |
| 2023–24 | 1,230 | 13.57195 | 13.50464 | 13.49137 | +0.08058 |
| 2024–25 | 1,230 | 13.55752 | 13.47663 | 13.47672 | +0.08079 |
| 2025–26 | 1,230 | 13.91243 | 13.82734 | 13.83994 | +0.07249 |
| All | 14,437 | 12.86988 | 12.86320 | 12.85835 | +0.01153 |

One design, no variant sweep. After each game date, add clipped R8 errors (±30 points) as directed edges between the teams. Use 55-day half-lives for net errors, opponent errors excluding the reverse edge, and previous meetings. Use 365-day half-lives for each team's prior errors as host; neutral sites neither update nor use those host features. Learn the five coefficients jointly by regularized least squares after each completed slate, using the original unclipped R8 errors as targets. Only the host term starts with a nonzero prior mean. No prices or new game-night inputs. The corrected R8 ledger and designated calendar are required. The two unpriced games remain in history but are not scored.

Diagnostic only: for forecast change `d` and R8 error `e`, allocate the squared-error reduction `d(2e−d)` to terms by replacing the first `d` with each term's contribution. Divide the period mean by the sum of the two RMSEs. The direct rematch component contributed +0.00503 RMSE over the first ten seasons and −0.00653 in the last two. The visiting team’s prior home-performance term contributed another −0.00524 in the last two, partly offset by other terms. This is an accounting split, not the effect of refitting without that term.

Model `911282e8`, scorer `a7eef1b0`, SHA-256 `4f81b0d5c2562e9852cdbb3fb98eff90d52aa42ff1fbf9d19dc535b7ae5fc998`. Two replays matched byte for byte, including the 11,979-game prefix from `--end 2024`.

```sh
PYTHONPATH=src python scripts/tip_network.py "$build" "$out/round8-schedule.csv" "$out/round9.csv"
python scripts/tip_margin_score.py "$out/round9.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

Opus 5.6 independently reproduced the score table, verified side/date assignments on all 14,439 games and reconstructed 406 individual forecasts using earlier dates only. Four future-result perturbations left predictions through each cutoff unchanged. The +0.00484 pooled change over R8 is not statistically established either.

## Round 10: creator staggering

**Reject.** A separate adjustment to the corrected R8 (not stacked with R9) made pooled RMSE 0.00284 worse than R8, despite a 0.00210 improvement over the final two seasons combined. Seven smaller wins, 0/12 above +0.5 vs the selected close. The pooled gain +0.00384 (paired weekly 95% interval −0.03605 to +0.04409) is inconclusive. All years were previously exposed; no adjustment for repeated research. This does not add verified T−0 information.

| Season | Priced | Close | R8 | R10 | Gain |
|---|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 11.89749 | 11.89749 | -0.17236 |
| 2015–16 | 1,230 | 11.57261 | 11.59996 | 11.61172 | -0.03911 |
| 2016–17 | 1,230 | 12.40432 | 12.44395 | 12.46490 | -0.06057 |
| 2017–18 | 1,230 | 12.23005 | 12.40735 | 12.41008 | -0.18003 |
| 2018–19 | 1,230 | 12.81026 | 12.76628 | 12.76895 | +0.04131 |
| 2019–20 | 1,057 | 12.75021 | 12.72296 | 12.72411 | +0.02610 |
| 2020–21 | 1,080 | 13.58005 | 13.66709 | 13.66470 | -0.08464 |
| 2021–22 | 1,230 | 13.63715 | 13.44481 | 13.44369 | +0.19346 |
| 2022–23 | 1,230 | 12.48998 | 12.45555 | 12.45592 | +0.03405 |
| 2023–24 | 1,230 | 13.57195 | 13.50464 | 13.50820 | +0.06375 |
| 2024–25 | 1,230 | 13.55752 | 13.47663 | 13.47150 | +0.08601 |
| 2025–26 | 1,230 | 13.91243 | 13.82734 | 13.82818 | +0.08424 |
| All | 14,437 | 12.86988 | 12.86320 | 12.86604 | +0.00384 |

One design, no sweep. Rank creators before each historical game by FGA + 0.44 FTA + assists + turnovers in the previous 20 team games this season. Using fractional offensive possessions, measure how much more often at least one of the leading two (or three) played than their individual shares imply under independence. Today's forecast uses only earlier measurements: average the last 20 usable observations with five zero pseudo-games, home minus away. Refit both coefficients only between seasons on prior R8 errors, starting with no change in 2014–15. No current participation, actual playing time or prices are inputs. Team rosters can go stale after trades and the model doesn't isolate garbage time. Coverage includes 386 missing team-game histories; skip missing or sub-60-possession updates, not forecasts. Historical publication times remain unverified. Of 14,439 forecasts, 12,901 changed; median absolute adjustment 0.084 points across all forecasts.

Model `32019a61`, pinned scorer `2c50ab50`, SHA-256 `0e9fd24e1c1a02d8f055fcefe63a5b44bb6d7e78ff9828a143e119cb7685d194`. Two full runs and the earlier `--end 2024` prefix agreed byte for byte.

```sh
PYTHONPATH=src python scripts/tip_stagger.py "$build" "$out/round8-schedule.csv" "$out/round10.csv"
python scripts/tip_margin_score.py "$out/round10.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

Opus 5.6 independently reconstructed all features and scores and verified slate shuffling and three future-data perturbations. The first coefficient changed from −8.4 in 2015–16 to +3.8 in 2025–26. The latter season alone was 0.00084 worse than R8, and the pooled difference vs R8 is also inconclusive. The minimum-possession guard excluded no additional team-games.

## Round 11: unexpected exits in the previous game

**0/12 above +0.5.** The exit adjustment improved on R8 in nine seasons but did not turn any of the five losses against the close into wins. Pooled RMSE 12.85846 vs 12.86988, gain +0.01142 (95% paired week interval −0.02780 to +0.05075). Not evidence of beating the market. This is a separate R8 adjustment, not a stack with R9 or R10. All seasons exposed; no verified T−0 capture or adoption.

| Season | Priced | Close | R8 | R11 | Gain |
|---|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 11.89749 | 11.88404 | -0.15891 |
| 2015–16 | 1,230 | 11.57261 | 11.59996 | 11.57733 | -0.00472 |
| 2016–17 | 1,230 | 12.40432 | 12.44395 | 12.42910 | -0.02477 |
| 2017–18 | 1,230 | 12.23005 | 12.40735 | 12.41083 | -0.18078 |
| 2018–19 | 1,230 | 12.81026 | 12.76628 | 12.76246 | +0.04780 |
| 2019–20 | 1,057 | 12.75021 | 12.72296 | 12.71697 | +0.03324 |
| 2020–21 | 1,080 | 13.58005 | 13.66709 | 13.67111 | -0.09106 |
| 2021–22 | 1,230 | 13.63715 | 13.44481 | 13.44572 | +0.19142 |
| 2022–23 | 1,230 | 12.48998 | 12.45555 | 12.45269 | +0.03729 |
| 2023–24 | 1,230 | 13.57195 | 13.50464 | 13.50401 | +0.06794 |
| 2024–25 | 1,230 | 13.55752 | 13.47663 | 13.47568 | +0.08184 |
| 2025–26 | 1,230 | 13.91243 | 13.82734 | 13.82440 | +0.08803 |
| All | 14,437 | 12.86988 | 12.86320 | 12.85846 | +0.01142 |

Two boosted regressors trained only on regular seasons ending 2007–14 predict next-game minutes (zero if absent from the team box). Both use the previous game's minutes, shortfall and fouls, days between games, and a role and workload estimate from up to 12 same-team appearances **before** that previous game. Require three such appearances, a 15-minute role and previous-game panel support. One model also sees first and last possession fractions and the absolute pre-possession margin on the final appearance. The difference in predictions is valued by a fixed minutes-and-usage proxy for impact over replacement, signed home minus away, quartered from 2018–19 because of existing injury coverage. No attempt to infer diagnoses. One specification; no price input or season-by-season tuning. Both the impact scale and injury-era discount are heuristics.

The timing arm reduced minutes RMSE from 8.68872 to 8.64859 across 217,845 eligible player-games. This is not a full rotation projection: absent players in the previous game cannot enter and minutes are not constrained to 240. Today's participation only supplies the diagnostic label. 13,752 of 14,439 games had eligible history on at least one side. Prior boxes and panels may have been revised; a next-day publication lag is not verified. The two missing #671 prices are still excluded only from scoring.

Against R8, pooled RMSE improved 0.00473 (paired weekly 95% interval on **mean squared error reduction** +0.034 to +0.210, ignoring repeated research). Improvement was 0.01166 through 2017–18, 0.00130 in 2018–19 through 2023–24 and 0.00196 in the two latest seasons. Post-score accounting using R9's allocation formula assigns +0.00051 to exits by halfway through the previous game's possessions, +0.00315 to exits after halfway through 75%, and +0.00108 to later exits. These are not separately fitted or causal effects.

Model `626d901a`, scorer `3f54d503`, SHA-256 `e44bddc5071a774aa8a7cdccdc3573e1894b0fd4c2d2c335bead393adf9e77e6`. Both full replays and the first 11,979 rows versus `--end 2024` matched byte for byte.

```sh
PYTHONPATH=src python scripts/tip_exit.py "$build" "$out/round8-schedule.csv" "$out/round11.csv"
python scripts/tip_margin_score.py "$out/round11.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

Opus 5.6 independently reproduced the ledger, scoring and all 357,638 training and evaluation feature rows. Three future-data perturbations preserved forecasts through each cutoff. On 448 games from 2025–26, the possession-based exit position correlated 0.991 with clock time. The frozen tree fits are sensitive to tiny changes in feature arithmetic: seven reviewer variants with differences around 1e−13 moved some margins by up to 0.57 points. The pooled gain remained +0.0112 to +0.0117 and 0/12 passed, but eight or nine seasons improved on R8. The minutes advantage shrank to about 0.01 minute in 2025–26, with mean overprediction around 1.6 minutes.

## Round 12: rebounding and transition defense

**0/12 above +0.5, seven smaller wins.** 12.86210 pooled vs 12.86988, gain +0.00778 (paired weekly 95% interval −0.03259 to +0.04806). Better than R8 in six seasons, worse in six. Pooled RMSE improved 0.00109 over R8; weekly interval on mean squared error reduction −0.045 to +0.102. R12 lost 0.00303 to R8 in the first four seasons, gained 0.00267 in the next six and gained 0.00408 in the last two. All seasons previously exposed. The intervals ignore repeated research. No adoption.

| Season | Priced | Close | R8 | R12 | Gain |
|---|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 11.89749 | 11.90335 | -0.17822 |
| 2015–16 | 1,230 | 11.57261 | 11.59996 | 11.59887 | -0.02625 |
| 2016–17 | 1,230 | 12.40432 | 12.44395 | 12.44757 | -0.04324 |
| 2017–18 | 1,230 | 12.23005 | 12.40735 | 12.41095 | -0.18089 |
| 2018–19 | 1,230 | 12.81026 | 12.76628 | 12.76868 | +0.04159 |
| 2019–20 | 1,057 | 12.75021 | 12.72296 | 12.71824 | +0.03197 |
| 2020–21 | 1,080 | 13.58005 | 13.66709 | 13.65959 | -0.07953 |
| 2021–22 | 1,230 | 13.63715 | 13.44481 | 13.44755 | +0.18959 |
| 2022–23 | 1,230 | 12.48998 | 12.45555 | 12.45230 | +0.03768 |
| 2023–24 | 1,230 | 13.57195 | 13.50464 | 13.49827 | +0.07368 |
| 2024–25 | 1,230 | 13.55752 | 13.47663 | 13.47744 | +0.08007 |
| 2025–26 | 1,230 | 13.91243 | 13.82734 | 13.81849 | +0.09393 |
| All | 14,437 | 12.86988 | 12.86320 | 12.86210 | +0.00778 |

One paired specification. For each team attack, forecast offensive rebounds and quick counters conceded per rebound opportunity (offensive boards plus opponent defensive boards). Count a counter when a scoreless possession with a field goal attempt and no free throws is followed in the same period by an opposing possession lasting 1–7,000 ms. A miss, turnover after an offensive rebound, or a short unsuccessful counter can all enter: **not** verified fast breaks. Used historical stint exposure, not the #946 clock estimates.

The base regression uses each side's prior 25 team games of these rates in that season. The second adds offensive and opposing defensive player tracking: chances per opportunity, concentration across players and chances weighted by a smoothed touches/minute proxy. Minimum three observations per feature. Fit and standardize only on earlier seasons, starting with 2013–14. Both predictions use the same support. Add half the projected points difference to corrected R8, assuming 42 opportunities, +1.05 per board and −0.20 per counter. These are heuristics, not learned values. No price inputs or new game-night data. Earlier tracking and play-by-play can include later revisions.

Including warmup, 133 team-games lacked usable tracking and 396 lacked counter data. Use R8 unchanged when either attack lacks prior support: 13,840/14,439 games had both. On 27,680 supported team-games, offensive rebound rate RMSE was 0.070649 → 0.070599. On the 27,328 also having counter labels, rebound RMSE was 0.070679 → 0.070625 and quick counter RMSE 0.069489 → 0.069543. The small offensive improvement did not generalize to counter prediction.

Post-score scale diagnostic only, not model selection: from R12 the remaining gap to the threshold ranges from 0.310 to 0.681 RMSE. The RMS size of the R12 change from R8 is only 0.112–0.304 by season. The reverse triangle inequality rules out closing the gap with another change of that size, even if perfectly directed. More generally, if `e` is the R12 residual vector, `r = RMS(e)` and `t = close RMSE − 0.5`, a new adjustment vector must have cosine similarity with `e` strictly above `sqrt(1 − (t/r)²)` even allowing ideal scalar rescaling (minimize the quadratic in the scale). For these seasons that's 0.214–0.333. This does not rule out a different model.

Model `06c33efa`, scorer `7ad7809a`, SHA-256 `692fb6acf765267f2ab246521849c9c9ea355de388c98ce4771b076aa86021e3`. Two full runs matched byte for byte; so did the first 11,979 games against `--end 2024`.

```sh
PYTHONPATH=src python scripts/tip_crash.py "$build" "$ROOT/data/processed" "$out/round8-schedule.csv" "$out/round12.csv"
python scripts/tip_margin_score.py "$out/round12.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

Opus 5.6 independently reconstructed the features, rates and forecasts and checked three future perturbations and 94,988 possession durations. The mean number of observed counters per team-game jumped from 7.90 in 2016–17 to 10.31 in 2017–18. A timing or source change is possible; the cause is unresolved.

## Round 13: standalone rotation analogues

**Reject. No wins over the close, 0/12 above +0.5.** Pooled gain −0.34997 (paired weekly 95% interval −0.41346 to −0.28641). Unlike R9–12, this is a standalone forecast: the comparator in the ledger is a recency-only version, **not R8**. Rotation similarity improves on that comparator by 0.03812 pooled (paired weekly interval for mean squared error reduction +0.595 to +1.429) and in ten seasons. Neither result establishes incremental value on top of a stronger model. Historical, repeatedly exposed, no T−0 news or price inputs. No promotion.

| Season | Priced | Close | Recency | R13 | Gain |
|---|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 12.13419 | 12.07319 | -0.34806 |
| 2015–16 | 1,230 | 11.57261 | 11.76246 | 11.76248 | -0.18986 |
| 2016–17 | 1,230 | 12.40432 | 12.66244 | 12.64721 | -0.24289 |
| 2017–18 | 1,230 | 12.23005 | 12.55380 | 12.53019 | -0.30014 |
| 2018–19 | 1,230 | 12.81026 | 13.08078 | 13.04127 | -0.23101 |
| 2019–20 | 1,057 | 12.75021 | 12.85965 | 12.89489 | -0.14468 |
| 2020–21 | 1,080 | 13.58005 | 14.33217 | 14.25803 | -0.67798 |
| 2021–22 | 1,230 | 13.63715 | 14.13099 | 14.04973 | -0.41259 |
| 2022–23 | 1,230 | 12.48998 | 12.85485 | 12.84419 | -0.35422 |
| 2023–24 | 1,230 | 13.57195 | 14.08907 | 14.03907 | -0.46711 |
| 2024–25 | 1,230 | 13.55752 | 13.91333 | 13.84089 | -0.28337 |
| 2025–26 | 1,230 | 13.91243 | 14.45697 | 14.41200 | -0.49957 |
| All | 14,437 | 12.86988 | 13.25797 | 13.21985 | -0.34997 |

Use up to 160 previous team games with 32- and 210-day half-lives. Summarize site/rest-adjusted and clipped margins, three-point and foul-shot deviations, offensive rebounds less turnovers, and a proxy for the strength of the previous opponents when played. Forecast minute shares from the last eight team games, multiplying weights by 0.65 for each step back. Each past rotation gets similarity `exp(−6 × total variation distance)` to that forecast. Add the deviation of these similarity-weighted summaries from the time-only ones. Their shrinkage also differs (one versus four zero observations), so this does not isolate similarity alone. Use home-minus-away features with neutral and rest adjustments. Fit ridge regressions only on earlier seasons with a six-year half-life, starting with the season ending 1998 after a 1997 warmup. The 21,107 pre-evaluation games use logs for sides and player sums for scores; older neutral sites are not distinguished. Player keys are equality labels, not evidence of future participation. The method has no direct way to anticipate trades, debuts, injuries or offseason departures. The calendar is as played; archival box revisions are possible.

Post-score diagnostic: flag an in-season shift when at least 35% of team minutes move between successive five-game blocks. For the 1,379 priced games with such a shift on either team in the preceding 14 days, RMSE improved by 0.0670 vs recency. The other 13,058 improved by 0.0349, including early games with insufficient history. The flagged group accounts for only 0.00672 of the pooled 0.03812 improvement. This is not a confirmed transaction label or a selection rule.

Before locking, player point sums gave a one-point discrepancy on `0021500994` and `0021601203`. Discarded that unscored build. Use designated calendar sides and team scores for all evaluation seasons, including subsequent histories. All 14,439 game IDs, dates, seasons and targets now match R8. The model does not load the R8 ledger. The same two unpriced games are excluded only at scoring.

Model `40b76ab3` corrected in `6278f93c`, scorer `ebac66f2`, SHA-256 `94256bc164c4018218193580c970a2ed13ad6b460a68ae038669866eb0d853bd`. Two corrected runs matched byte for byte, including the prefix against `--end 2024`.

```sh
PYTHONPATH=src python scripts/tip_analog.py "$build" "$out/round13-calendar.csv"
python scripts/tip_margin_score.py "$out/round13-calendar.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

Opus 5.6 independently reconstructed 904 games, refit all 14,439 forecasts, matched calendar labels and verified three cutoff perturbations. **R13 was worse than R8 in all twelve seasons, by 0.35666 RMSE pooled.** In a post-score reviewer diagnostic, matching the two shrinkage settings still improved on recency by 0.02301, while changing shrinkage alone cost 0.00025. Neither diagnostic is a new locked challenger. Of 21,107 older games, 5,481 could not be cross-checked against game-context sides.

## Round 14: transporting errors across roster changes

**Reject. Four smaller gains, 0/12 above +0.5.** The pooled loss against #671 was 0.01677. R14 improved on R8 only in the final two seasons. Repeatedly exposed history, not prospective evidence. No model selection by price. Same two missing prices and R8 timing limits as above.

| Season | Priced | Close | R8 | Candidate | Gain | Weekly 95% interval |
|---|---:|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 11.89749 | 11.91234 | -0.18721 | -0.36903 to -0.02661 |
| 2015–16 | 1,230 | 11.57261 | 11.59996 | 11.65673 | -0.08411 | -0.20197 to 0.03105 |
| 2016–17 | 1,230 | 12.40432 | 12.44395 | 12.49414 | -0.08981 | -0.23795 to 0.06263 |
| 2017–18 | 1,230 | 12.23005 | 12.40735 | 12.42655 | -0.19650 | -0.35511 to -0.05694 |
| 2018–19 | 1,230 | 12.81026 | 12.76628 | 12.82982 | -0.01956 | -0.12658 to 0.09127 |
| 2019–20 | 1,057 | 12.75021 | 12.72296 | 12.75536 | -0.00515 | -0.13123 to 0.11039 |
| 2020–21 | 1,080 | 13.58005 | 13.66709 | 13.66776 | -0.08771 | -0.23262 to 0.04653 |
| 2021–22 | 1,230 | 13.63715 | 13.44481 | 13.48302 | +0.15413 | 0.04262 to 0.26531 |
| 2022–23 | 1,230 | 12.48998 | 12.45555 | 12.49063 | -0.00065 | -0.14851 to 0.13980 |
| 2023–24 | 1,230 | 13.57195 | 13.50464 | 13.50826 | +0.06369 | -0.09379 to 0.22745 |
| 2024–25 | 1,230 | 13.55752 | 13.47663 | 13.46810 | +0.08941 | -0.02582 to 0.21216 |
| 2025–26 | 1,230 | 13.91243 | 13.82734 | 13.81152 | +0.10091 | -0.01097 to 0.21500 |
| All | 14,437 | 12.86988 | 12.86320 | 12.88665 | -0.01677 | -0.05729 to 0.02364 |

Unlike R4's minute regression or R13's within-club search, carry **forecast errors** across teams and seasons with projected players and pairs. Seed rotations with previous-season average minutes and appearances strictly before the league opener (60:40 prior to preseason, prior of 12 for newcomers; keep 25% for unseen incumbents). Assign the last observed club. The #938 supplemental 2019–20 archive adds 79 preseason games, 2,038 player rows across 30 NBA clubs. Exclude all 822 rows from 33 July restart games. Archived dates, not verified publication timestamps.

Forecast five player-equivalents per side, updating 35% from each earlier regular game, removing observed departures and tiny weights. Exposures are signed shares and within-team products (not observed shared minutes). Predict the correction to R8 with their weighted sum. After the slate update each weight by `v × exposure × error / (169 + Σ v × exposure²)` with fixed `v` of 0.65 for individuals and 0.2 for pairs. Decay weights with 180/90-day half-lives respectively. These are heuristics, not estimated variances. Overlapping rotations can transfer club-level errors too.

Post-lock diagnostics on **all 14,439 games**, including unpriced: R8 12.86274, R14 12.88623, without preseason 12.88613, without pairs 12.87828. Preseason reduced half the absolute minutes error per team opener from 115.97 to 84.82 (rotations normalized to 240); by game five, from 44.13 to 42.58. Better minute placement did not translate to better margins. These are component diagnostics, not separately scored candidates.

Model `ca94a7f5`, scorer `c15a6906`, SHA-256 `4cc1eab77a3a70e63af4aff494bac6531c68ba337840d90f7cb97a0aa15cdd25`.

```sh
python scripts/tip_transfer.py "$build" "$ROOT/data/processed" "$out/round8-schedule.csv" "$out/round14.csv" --diagnostics
python scripts/tip_margin_score.py "$out/round14.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

Opus 5.6 independently reconstructed all forecasts, verified four temporal perturbations and confirmed July removal. R14 trails R8 by 0.02346 RMSE overall (weekly 95% interval on mean squared error reduction −0.920 to −0.280). Its +0.01222 advantage over R8 in the final two seasons is inconclusive (squared-error interval −0.428 to +1.095).

## Round 15: travel clocks and recovery

**Reject. Seven smaller gains, none above +0.5.** Pooled +0.00384 vs #671 but 0.00284 worse than R8. The median absolute change was just 0.137 points, maximum 1.593. Same coverage and prior historical exposure as R8. Not evidence of parity.

| Season | Priced | Close | R8 | Candidate | Gain | Weekly 95% interval |
|---|---:|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 11.89749 | 11.89338 | -0.16825 | -0.35024 to 0.00588 |
| 2015–16 | 1,230 | 11.57261 | 11.59996 | 11.60077 | -0.02816 | -0.14488 to 0.08984 |
| 2016–17 | 1,230 | 12.40432 | 12.44395 | 12.44625 | -0.04192 | -0.19080 to 0.10983 |
| 2017–18 | 1,230 | 12.23005 | 12.40735 | 12.40430 | -0.17424 | -0.33415 to -0.03681 |
| 2018–19 | 1,230 | 12.81026 | 12.76628 | 12.78158 | +0.02868 | -0.08313 to 0.13782 |
| 2019–20 | 1,057 | 12.75021 | 12.72296 | 12.73135 | +0.01886 | -0.11504 to 0.13815 |
| 2020–21 | 1,080 | 13.58005 | 13.66709 | 13.66744 | -0.08739 | -0.22592 to 0.04564 |
| 2021–22 | 1,230 | 13.63715 | 13.44481 | 13.45457 | +0.18258 | 0.06655 to 0.29333 |
| 2022–23 | 1,230 | 12.48998 | 12.45555 | 12.44660 | +0.04338 | -0.08678 to 0.17430 |
| 2023–24 | 1,230 | 13.57195 | 13.50464 | 13.51396 | +0.05799 | -0.08983 to 0.20935 |
| 2024–25 | 1,230 | 13.55752 | 13.47663 | 13.47235 | +0.08516 | -0.02712 to 0.20416 |
| 2025–26 | 1,230 | 13.91243 | 13.82734 | 13.83445 | +0.07798 | -0.02686 to 0.18235 |
| All | 14,437 | 12.86988 | 12.86320 | 12.86604 | +0.00384 | -0.03565 to 0.04351 |

Estimate a team's body-clock offset at the archived scheduled tip from its earlier regular-season venues. Assume 1.5 hours plus miles/500 for legs of at least 50 miles, slower eastbound adaptation (0.75 vs 1.25 hours per day after the first 12 hours), and reset after more than six calendar days. Use residual misalignment by direction, change relative to a local 18:00 peak, hours short of 24 after travel, accumulated shortfall with 48-hour half-life and absolute offset before adapting. Gaps, mileage, venue and scheduled time are proxies, **not measured sleep, flight times or verified historical captures**. Includes DST and assumes the team is already acclimatized for its opener. No actual tip or postgame attendance.

Estimate only on 12,059 regular games in 2004–05 to 2013–14 using player point sums and club-season fixed effects. Residualize features against site, day gaps and distance using those years; shrink coefficients with ridge. Apply only the incremental home-minus-away adjustment to R8. No further fitting or screening. Overlap with existing rest controls is possible. As above, intervals ignore repeated research and the same two games have no price.

Model `ea7b5ad5`, scorer `dc14c893`, SHA-256 `2cd8dbc146404afcac0279c80d17a530423e5ac18338d1545b3bbe7c8d53f84c`.

```sh
python scripts/tip_clock.py "$build" "$ROOT/data/processed" "$out/round8-schedule.csv" "$out/round15.csv"
python scripts/tip_margin_score.py "$out/round15.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

Opus 5.6 reproduced every feature, checked clock and mileage coverage, and confirmed the pre-2015 fit boundary. The travel terms accounted for only about 0.12% of training residual variance after controls. R15 improved on R8 in four seasons; the paired interval for mean squared error reduction (−0.186 to +0.040) includes zero.

## Round 16: prior-date pooling

**0/12 above +0.5.** Seven gains, best +0.19688. Pooling improved over R8 in ten seasons by 0.00381 pooled, but trailed R9 and R11 individually. Opus 5.6 found the paired squared-error intervals against all three include zero. The small pooled gain over #671 (+0.01050) is inconclusive, not a reason to adopt. All prior results were exposed before this design; this is not a holdout.

| Season | Priced | Close | R8 | Candidate | Gain | Weekly 95% interval |
|---|---:|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 11.89749 | 11.89471 | -0.16959 | -0.35202 to -0.00328 |
| 2015–16 | 1,230 | 11.57261 | 11.59996 | 11.59738 | -0.02477 | -0.14651 to 0.09612 |
| 2016–17 | 1,230 | 12.40432 | 12.44395 | 12.43226 | -0.02794 | -0.17334 to 0.12434 |
| 2017–18 | 1,230 | 12.23005 | 12.40735 | 12.41353 | -0.18347 | -0.34573 to -0.04464 |
| 2018–19 | 1,230 | 12.81026 | 12.76628 | 12.74982 | +0.06044 | -0.04895 to 0.16671 |
| 2019–20 | 1,057 | 12.75021 | 12.72296 | 12.70308 | +0.04713 | -0.09670 to 0.17397 |
| 2020–21 | 1,080 | 13.58005 | 13.66709 | 13.68542 | -0.10537 | -0.24356 to 0.02879 |
| 2021–22 | 1,230 | 13.63715 | 13.44481 | 13.44026 | +0.19688 | 0.07749 to 0.30984 |
| 2022–23 | 1,230 | 12.48998 | 12.45555 | 12.45354 | +0.03643 | -0.09355 to 0.16630 |
| 2023–24 | 1,230 | 13.57195 | 13.50464 | 13.49865 | +0.07330 | -0.08006 to 0.23015 |
| 2024–25 | 1,230 | 13.55752 | 13.47663 | 13.47452 | +0.08299 | -0.02755 to 0.19712 |
| 2025–26 | 1,230 | 13.91243 | 13.82734 | 13.82431 | +0.08811 | -0.01820 to 0.19588 |
| All | 14,437 | 12.86988 | 12.86320 | 12.85938 | +0.01050 | -0.02962 to 0.05073 |

Lock the corrected R8 and each R9–15 ledger, including **only the corrected R13**. Check game, date, season and margin equality. Use all seven candidate predictions minus R8 (not R13 minus its own comparator) to explain R8's error. Predict each date before updating from any outcomes that day. Ridge with 13-point noise scale, zero prior mean and hand-set prior SD 0.50 per coefficient except 0.15 for the much larger standalone R13 deviation. Discount earlier dates with a four-year half-life. No price inputs, no substitution by realized performance, no current season. Includes the two unpriced games in subsequent history as before. Every upstream timing caveat remains. Independent review refit all 1,927 dates and verified the prefix, three cutoff perturbations and within-date order invariance.

Scale diagnostic after scoring: across all priced games the R16 adjustment to R8 has RMS 0.33 points. For an additional well-calibrated correction `c` to R16 (meaning `mean(c × remaining error after correction) = 0`), MSE decreases by `mean(c²)`. So reaching the threshold would require RMS above `sqrt(R16_RMSE² − (close_RMSE − 0.5)²)` in each season, ranging from 2.84 in 2021–22 to 4.06 in 2017–18. This is a scale comparison, **not** a bound on arbitrary predictors or a reason to multiply the existing forecasts.

Model `c6cb288a`, scorer `ec6cfe83`, SHA-256 `527c5677145d4ab1b41b5e20f19121e64cc7e686ac5f206bd3d68ca54de993c9`. Put the locked inputs in the same directory, named `round8-schedule.csv`, `round9.csv` through `round12.csv`, `round13-calendar.csv`, `round14.csv`, `round15.csv`.

```sh
python scripts/tip_pool.py "$out" "$out/round16.csv"
python scripts/tip_margin_score.py "$out/round16.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

## Round 17: time to first attempt

**Reject. Seven smaller gains vs #671, 0/12 above +0.5.** Pooled +0.00445 (−0.03523 to +0.04437), 0.00223 worse than R8. R17 improved on R8 only in 2014–15 and 2024–25. Prior exposure and archived-data limits remain. No prospective T−0 claim or adoption.

| Season | Priced | Close | R8 | Candidate | Gain | Weekly 95% interval |
|---|---:|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 11.89749 | 11.89642 | -0.17129 | -0.35740 to -0.00140 |
| 2015–16 | 1,230 | 11.57261 | 11.59996 | 11.60798 | -0.03537 | -0.15161 to 0.07976 |
| 2016–17 | 1,230 | 12.40432 | 12.44395 | 12.45227 | -0.04794 | -0.19570 to 0.10403 |
| 2017–18 | 1,230 | 12.23005 | 12.40735 | 12.40908 | -0.17903 | -0.33716 to -0.04094 |
| 2018–19 | 1,230 | 12.81026 | 12.76628 | 12.76893 | +0.04134 | -0.06734 to 0.14649 |
| 2019–20 | 1,057 | 12.75021 | 12.72296 | 12.72410 | +0.02611 | -0.10938 to 0.14536 |
| 2020–21 | 1,080 | 13.58005 | 13.66709 | 13.67036 | -0.09031 | -0.23076 to 0.04633 |
| 2021–22 | 1,230 | 13.63715 | 13.44481 | 13.44541 | +0.19174 | 0.07722 to 0.30387 |
| 2022–23 | 1,230 | 12.48998 | 12.45555 | 12.45636 | +0.03362 | -0.09372 to 0.16211 |
| 2023–24 | 1,230 | 13.57195 | 13.50464 | 13.50709 | +0.06486 | -0.08817 to 0.22450 |
| 2024–25 | 1,230 | 13.55752 | 13.47663 | 13.47209 | +0.08543 | -0.02968 to 0.20321 |
| 2025–26 | 1,230 | 13.91243 | 13.82734 | 13.83141 | +0.08102 | -0.02459 to 0.18696 |
| All | 14,437 | 12.86988 | 12.86320 | 12.86543 | +0.00445 | -0.03523 to 0.04437 |

**Elapsed game time, not the shot clock.** The #946 clock delays were calibrated with 2026–27 games, so R17 does not use that data product. Instead match the historical v1 attempt ledger to the exact event, shooter and possession source identified by each season's manifest. For accepted regulation possessions take the first two- or three-point attempt with ≥24 seconds remaining in the quarter and call it delayed at ≥18 seconds since the prior possession boundary or period start. Includes inbound time and potential resets, not measured defensive pressure. The delayed share fell from 31.0% to 27.7% across the 2017–18 feed transition; changing pace and clock conventions are not separated.

Use 2012–13 as shooter warmup, 2013–14 as the first regression sample. Shrink each shooter's previous-season split toward overall skill plus the league split effect. Use the previous 25 team games within season, requiring four observations. Compare a baseline with offensive and opposing defensive points per first attempt and prior shooter skill to one adding delay frequency, conversion, shooter mix and an opponent interaction. Standardize and fit ridge (500) on earlier seasons only, predicting the delayed share and both conditional points per shot (PPS). Mix conditional rates using predicted shares. Apply half the incremental home-minus-away difference over 72 first attempts to R8; scale and thresholds are heuristic. Both attacks supported in 13,654/14,439 games; otherwise keep R8. Forecast shift RMS 0.164 points. The two games lacking a price are excluded only from margin scoring.

| On 26,962 supported team-games with labels | Base RMSE | With timing |
|---|---:|---:|
| Delayed share | 0.078024 | 0.063373 |
| Delayed PPS | 0.272869 | 0.272833 |
| Earlier PPS | 0.167698 | 0.167664 |
| Overall PPS | 0.139238 | 0.139283 |

Better timing predictions did not improve scoring efficiency forecasts. Across 2,423,587 retained shots including warmup, all shooter keys matched historical box rows. Two player-games had one more first attempt than logged field goal attempts (`0022200809`, `0022400458`). Post-score sensitivity excluding both games as evidence, not removing forecasts: maximum change 0.0281 points or less; **all-game** RMSE 12.864971 → 12.864960. Not a separate candidate.

Model `bbae0874`, scorer `c8a6cb95`, SHA-256 `ccfdf56ca8c28b54cb90cda3198bd94e6c6f8d81fbda75edd46999093310b1be`.

```sh
python scripts/tip_delay.py "$build" "$ROOT/data/processed" "$out/round8-schedule.csv" "$out/round17.csv"
python scripts/tip_margin_score.py "$out/round17.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

Opus 5.6 independently reconstructed all shots, verified forecasts and three temporal perturbations. Its diagnostic after removing season averages reduced delayed-share RMSE from 0.0748 to 0.0631: some apparent improvement against a weak baseline reflects season drift. The weekly interval for mean squared margin error reduction relative to R8 (−0.127 to +0.011) spans zero. The separate two-game sensitivity above was not independently reviewed.

## Round 18: opponent foul pressure

**0/12 above +0.5; seven smaller wins.** Pooled +0.00670 vs #671 (paired weekly interval −0.03307 to +0.04661). Six improvements vs R8, pooled +0.00002. Previously exposed history, no adoption. Same two unpriced games, inherited R8 timing limitations and no witnessed T−0 captures. No price inputs or selection.

| Season | Priced | Close | R8 | R18 | Gain | 95% interval |
|---|---:|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 11.89749 | 11.89828 | -0.17315 | -0.35813 to -0.00087 |
| 2015–16 | 1,230 | 11.57261 | 11.59996 | 11.60075 | -0.02814 | -0.14548 to 0.08888 |
| 2016–17 | 1,230 | 12.40432 | 12.44395 | 12.44370 | -0.03937 | -0.18839 to 0.11470 |
| 2017–18 | 1,230 | 12.23005 | 12.40735 | 12.40755 | -0.17750 | -0.33471 to -0.04257 |
| 2018–19 | 1,230 | 12.81026 | 12.76628 | 12.76602 | +0.04424 | -0.06527 to 0.15009 |
| 2019–20 | 1,057 | 12.75021 | 12.72296 | 12.72334 | +0.02687 | -0.10848 to 0.14565 |
| 2020–21 | 1,080 | 13.58005 | 13.66709 | 13.66656 | -0.08651 | -0.22643 to 0.04839 |
| 2021–22 | 1,230 | 13.63715 | 13.44481 | 13.44495 | +0.19220 | 0.07663 to 0.30487 |
| 2022–23 | 1,230 | 12.48998 | 12.45555 | 12.45502 | +0.03495 | -0.09279 to 0.16273 |
| 2023–24 | 1,230 | 13.57195 | 13.50464 | 13.50409 | +0.06786 | -0.08507 to 0.22641 |
| 2024–25 | 1,230 | 13.55752 | 13.47663 | 13.47680 | +0.08072 | -0.03499 to 0.19952 |
| 2025–26 | 1,230 | 13.91243 | 13.82734 | 13.82697 | +0.08546 | -0.02286 to 0.19463 |
| All | 14,437 | 12.86988 | 12.86320 | 12.86318 | +0.00670 | -0.03307 to 0.04661 |

Filter the pinned raw V2/V3 play descriptions to single-offender personal calls (including transition takes), requiring the first actor's team to match. Label two fouls in Q1 or three by halftime only when the full-game player count agrees with the box. Zero requires a covered game. 496,549/503,812 player boxes matched across 2006–07 to 2025–26, 300 games lacked calls. This checks historical labels, **not** today's appearance or foul status.

Fit ridge on 130,214 reconciled observations through 2013–14. Project players from the last team game with at least 15 average minutes, using up to 20 previous appearances in season. Add opponent free throws, fouls drawn and early trouble forced over 20 earlier games, interacting with player rebounding/blocks and fouls. Both histories require five observations. Multiply the probability change by the fitted minutes association (−2.07 at average role, −1.41 per standard deviation of minutes) and R11's heuristic replacement scale. This is not a causal effect: the association reverses for about 10% of smaller-role projections. Apply home less away if both supported (13,466 games); otherwise keep R8.

Conditional Brier score improved 0.087540 → 0.087394 on 197,890 player-games. Opus 5.6 found improvements in all twelve seasons but noted this excludes 15,278 nonappearances and 3,000 unreconciled labels, **not** their forecasts. Forecast change RMS 0.0223 points, maximum 0.1564. The largest seasonal RMS change was 0.0244, so even perfect alignment at this scale could not close the gap (reverse triangle inequality). Opus independently matched the raw calls, forecasts, scores, three timing perturbations and unchanged R17 replay. Its weekly interval for squared error reduction vs R8 was −0.008 to +0.009. No prospective inference; publication times unverified. A duplicate-player date in the old box history (`0020700367`, `0020700375`) is confined to pre-evaluation calibration.

Model `227162eb`, lock `7f481fee`, SHA-256 `f2c50fdbbbad7eb2056121bf9136b84b452fb6c297d357903bdbc1e4b540f10e`.

```sh
PYTHONPATH=src python scripts/tip_whistle.py "$ROOT/data/processed" "$out/r18-personal.csv"
python scripts/tip_trouble.py "$build" "$out/r18-personal.csv" "$out/round8-schedule.csv" "$out/round18.csv"
python scripts/tip_margin_score.py "$out/round18.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

## Round 19: shared rating credit

**Lost to the close in all 12 seasons.** Pooled gain −0.36687 (paired weekly interval −0.42977 to −0.30510). This standalone forecast improved over its own team-only arm in every season (+0.04126 pooled), but lost to R8 in every season (−0.37356 pooled) and trailed R13 by 0.01690 pooled. No adoption. Retrospective, exposed, no witnessed T−0 inputs, no price features, fitting or selection. Same two missing prices as above.

| Season | Priced | Close | Team only | R19 | Gain | 95% interval |
|---|---:|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 12.12074 | 12.07174 | -0.34661 | -0.55636 to -0.15222 |
| 2015–16 | 1,230 | 11.57261 | 11.77079 | 11.75256 | -0.17994 | -0.29946 to -0.06284 |
| 2016–17 | 1,230 | 12.40432 | 12.65344 | 12.62372 | -0.21940 | -0.37327 to -0.06405 |
| 2017–18 | 1,230 | 12.23005 | 12.55148 | 12.51795 | -0.28789 | -0.46839 to -0.12342 |
| 2018–19 | 1,230 | 12.81026 | 13.13104 | 13.05448 | -0.24421 | -0.41097 to -0.08759 |
| 2019–20 | 1,057 | 12.75021 | 12.97439 | 12.96260 | -0.21240 | -0.43776 to -0.00747 |
| 2020–21 | 1,080 | 13.58005 | 14.25626 | 14.22188 | -0.64183 | -0.84298 to -0.43536 |
| 2021–22 | 1,230 | 13.63715 | 14.09956 | 14.05735 | -0.42021 | -0.63538 to -0.22804 |
| 2022–23 | 1,230 | 12.48998 | 12.89077 | 12.81665 | -0.32668 | -0.58153 to -0.07252 |
| 2023–24 | 1,230 | 13.57195 | 14.11988 | 14.06610 | -0.49415 | -0.76215 to -0.23807 |
| 2024–25 | 1,230 | 13.55752 | 14.02693 | 13.97790 | -0.42038 | -0.65245 to -0.20510 |
| 2025–26 | 1,230 | 13.91243 | 14.47837 | 14.46022 | -0.54779 | -0.78625 to -0.32200 |
| All | 14,437 | 12.86988 | 13.27801 | 13.23675 | -0.36687 | -0.42977 to -0.30510 |

Use R13's historical box and calendar loader, not any earlier model's predictions. Omit one training event (`0020700367`, duplicate-player date in December 2007). Keep every evaluation game. For each date project five player-equivalents from the previous six games with 0.65 decay, then forecast by differencing club ratings and minute-weighted player ratings. **After** forecasting the entire day, update both clubs and players using the innovation for the lineups actually played. This separates a bad performance from a missing player. Ratings follow players across teams; the roster estimate itself still lags injuries, trades and offseason moves. Historical boxes may have later revisions; neutral sites before 2014–15 are treated as home games.

Maintain separate linear responses to site, back-to-back, capped rest, score, three-point and foul-shot deviations, and offensive rebounds less turnovers. Fit the coefficients by ridge (50) on seasons ending 1998–2009 after a 1997 warmup. Pick one of three update schedules per arm by margin RMSE on 2010–14 (11.79992 team vs 11.78202 joint), then refit coefficients through 2014 and freeze. Team-only step 0.035 and offseason carry 60%; joint steps 0.012 club and 0.007 player, carry 50% and 80%. The two arms have different hyperparameters, not just different player inputs. The learned home advantage of 2.89 points proved stale: the reviewer found a 0.83-point home lean overall and 1.2–1.3 in the final two seasons.

Post-lock diagnostic, not independently reviewed: flag if either club's prior game omitted players averaging a **combined** 48+ minutes over its preceding five games (absences count zero, normalize to 240). Among 4,794 flagged pairs, R19 vs R8 RMSE was 13.67253 vs 13.12267, against 13.01468 vs 12.73223 for the other 9,643. The flagged third accounts for 50.2% of the excess squared error vs R8. This is not a current injury label and does not establish attribution.

Model `0a3d0b0b`, lock `c42f9bf7`, SHA-256 `c442544a679584c4443f4e86206bee9c5cb34f2d8198031c73ae9ea2b898d1aa`. Opus 5.6 reproduced all six systems, the ledger, scores and three cutoff perturbations. The reviewer's paired weekly interval for mean squared error reduction vs the team arm was +0.792 to +1.395; the R13 difference was inconclusive.

```sh
python scripts/tip_credit.py "$build" "$out/round19.csv"
python scripts/tip_margin_score.py "$out/round19.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

## Round 20: return spells

**0/12 above +0.5.** Seven smaller gains, best +0.18836 in 2021–22. R20 trailed its R8 parent in ten seasons by 0.00492 pooled (paired weekly interval for squared-error reduction −0.199 to −0.059). No adoption. Same two missing prices; exposed seasons, inherited R8 inputs, not verified historical T−0 captures. No prices used for modeling or selection.

| Season | Priced | Close | R8 | R20 | Gain | 95% interval |
|---|---:|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 11.89749 | 11.90322 | -0.17809 | -0.36450 to -0.00369 |
| 2015–16 | 1,230 | 11.57261 | 11.59996 | 11.60038 | -0.02777 | -0.14438 to 0.08896 |
| 2016–17 | 1,230 | 12.40432 | 12.44395 | 12.44404 | -0.03971 | -0.18911 to 0.11480 |
| 2017–18 | 1,230 | 12.23005 | 12.40735 | 12.40434 | -0.17429 | -0.33168 to -0.03900 |
| 2018–19 | 1,230 | 12.81026 | 12.76628 | 12.76685 | 0.04341 | -0.06617 to 0.14944 |
| 2019–20 | 1,057 | 12.75021 | 12.72296 | 12.72338 | 0.02683 | -0.10862 to 0.14557 |
| 2020–21 | 1,080 | 13.58005 | 13.66709 | 13.70246 | -0.12241 | -0.26646 to 0.01807 |
| 2021–22 | 1,230 | 13.63715 | 13.44481 | 13.44878 | 0.18836 | 0.07197 to 0.30210 |
| 2022–23 | 1,230 | 12.48998 | 12.45555 | 12.46507 | 0.02491 | -0.10049 to 0.15183 |
| 2023–24 | 1,230 | 13.57195 | 13.50464 | 13.50331 | 0.06864 | -0.08234 to 0.22727 |
| 2024–25 | 1,230 | 13.55752 | 13.47663 | 13.48384 | 0.07367 | -0.04345 to 0.19414 |
| 2025–26 | 1,230 | 13.91243 | 13.82734 | 13.82866 | 0.08377 | -0.02580 to 0.19298 |
| All | 14,437 | 12.86988 | 12.86320 | 12.86812 | 0.00176 | -0.03836 to 0.04170 |

After one to ten missed team games, forecast regulars with ≥5 appearances and ≥20 minutes on average over up to ten appearances that season for the club. An appearance elsewhere ends a spell for subsequent dates. Training excludes December 2007 duplicate-player game `0020700367`. Multiply a boosted probability of returning by separately predicted minutes conditional on playing. Fit the basic (role, games missed) and richer box models through 2013–14. On 29,309 player-games the extra information cut minutes RMSE from 12.1604 to 11.8050.

From 2019–20 compare matched fits on earlier report-era seasons (starting 2018–19), with and without the latest reported team list published **before midnight Eastern starting game day**, for this and the preceding game. Match printed names to the player's last appearance via #936 v3 defense; never use inferred report IDs. Omission isn't clearance. On 19,740 player-games minutes RMSE fell from 11.7645 to 9.3682 and Brier score from 0.17546 to 0.10652, but conditional minutes barely changed (6.4624 to 6.4330).

Convert both differences to home-minus-away points on R11's assumed replacement scale. Fit ridge to earlier seasons' R8 errors with a reset in 2018–19; priors and shrinkage are heuristic. Changes were only 0.174 points RMS. The 2020–21 loss vs R8 (0.03537) followed a −0.49 report coefficient learned from one season. **Post-lock overlap check**, not independently reviewed: excluding the two known clock conflicts, on the same 19,735 rows, earlier-list minutes RMSE was 9.3677 vs 5.7966 for archived `minutes_v2` at T−30 (Brier 0.10649 vs 0.03614). The latter has later information and feeds upstream forecasts; this is not a matched-time experiment or an input to R20.

Opus 5.6 independently reproduced the ledger, diagnostic and scores, rebuilt 54,655 training and evaluation rows, and checked three perturbation dates. All 14,022 matched statuses agreed with source IDs; 183 listed cases missed by name remained unknown. Archived publication times and historical revisions are not independently witnessed.

Model `2757afdc`, lock `aff89c92`, SHA-256 `007fcf67749cc8609ecaaba8d97182d527ce0112eb57e47ef93dfc5c39fa90fe`.

```sh
python scripts/tip_return.py "$build" "$ROOT/data/processed" "$out/round8-schedule.csv" "$out/round20.csv"
python scripts/tip_margin_score.py "$out/round20.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

## Round 21: coaching matchups

**0/12 above +0.5.** Seven smaller gains, best +0.19309 in 2021–22. Pooled gain +0.00672 (−0.03306 to +0.04670). Versus R8 the gain was under 0.00004, with seven seasons better but both last seasons worse. Opus's paired weekly interval for mean squared error reduction vs R8 was −0.010 to +0.012. No adoption. Same two unpriced games as R8, and the same exposure, inherited inputs and lack of witnessed T−0 captures. No prices used for fitting or selection.

| Season | Priced | Close | R8 | R21 | Gain | 95% interval |
|---|---:|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 11.89749 | 11.89711 | -0.17198 | -0.35680 to -0.00012 |
| 2015–16 | 1,230 | 11.57261 | 11.59996 | 11.59985 | -0.02724 | -0.14347 to 0.08851 |
| 2016–17 | 1,230 | 12.40432 | 12.44395 | 12.44363 | -0.03931 | -0.18900 to 0.11506 |
| 2017–18 | 1,230 | 12.23005 | 12.40735 | 12.40626 | -0.17621 | -0.33384 to -0.04095 |
| 2018–19 | 1,230 | 12.81026 | 12.76628 | 12.76606 | 0.04420 | -0.06536 to 0.15008 |
| 2019–20 | 1,057 | 12.75021 | 12.72296 | 12.72363 | 0.02658 | -0.10901 to 0.14540 |
| 2020–21 | 1,080 | 13.58005 | 13.66709 | 13.66746 | -0.08741 | -0.22708 to 0.04733 |
| 2021–22 | 1,230 | 13.63715 | 13.44481 | 13.44406 | 0.19309 | 0.07707 to 0.30575 |
| 2022–23 | 1,230 | 12.48998 | 12.45555 | 12.45538 | 0.03460 | -0.09291 to 0.16244 |
| 2023–24 | 1,230 | 13.57195 | 13.50464 | 13.50473 | 0.06723 | -0.08618 to 0.22673 |
| 2024–25 | 1,230 | 13.55752 | 13.47663 | 13.47689 | 0.08062 | -0.03458 to 0.19880 |
| 2025–26 | 1,230 | 13.91243 | 13.82734 | 13.82853 | 0.08390 | -0.02378 to 0.19241 |
| All | 14,437 | 12.86988 | 12.86320 | 12.86316 | 0.00672 | -0.03306 to 0.04670 |

Project each team's coach from its previous regular game **within the season**, never from today's game-night record. When unavailable use club history only. Across 26,498 games including warmup, 162 team-games had no coach ID. Only 210 adjacent within-season changes were observed, including temporary replacements; a change cannot be detected until the following game. Later corrections to the archived history are possible.

Estimate opponent style from earlier games: three-point and free-throw attempts per field-goal attempt, turnovers per estimated possession, offensive rebound share and estimated pace. Center against evolving league rates. After all games on each date, update club, coach and coach-club sums of styles, forecast errors (capped at ±30) and their products. Score similarity using centered cross-products with a two-year half-life. The three terms are club response, coach-at-this-club minus club, and coach at **other** clubs only. Fit ridge on earlier seasons starting in 2005–06, with a six-year half-life. Errors before 2014–15 come from a simple club rating with site and back-to-back effects; later ones use R8. Scales, step sizes and shrinkage are assumptions.

On all 14,439 forecasts, RMSE was 12.862750 with club alone, 12.862708 adding within-club coaching, and 12.862713 adding prior clubs. The cross-club term had nonzero values in 10,978 games but added no measurable benefit. Full changes vs R8 were 0.0282 points RMS, maximum 0.1741. Opus 5.6 independently rebuilt the features and season fits, reproduced the ledger and scores, and checked three date perturbations.

Model `7e4b346d`, lock `8e20069f`, SHA-256 `11e2c1cf10d28b6bd1062e70fb895febbd4c4540c1b91646006932c32c9ccff9`.

```sh
python scripts/tip_coach.py "$build" "$ROOT/data/processed" "$out/round8-schedule.csv" "$out/round21.csv"
python scripts/tip_margin_score.py "$out/round21.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

## Round 22: passing partnerships

**0/12 above +0.5.** Seven smaller gains, best +0.19390 in 2021–22. Pooled gain +0.00426 (−0.03545 to +0.04408). R22 trailed R8 by 0.00242 pooled and improved in only three seasons. The paired weekly interval for mean squared error reduction vs R8 includes zero (−0.138 to +0.010). No adoption. No prices used in forecasts or selection. Same exposed seasons, two missing prices and inherited R8 limitations; not witnessed T−0 captures.

| Season | Priced | Close | R8 | R22 | Gain | 95% interval |
|---|---:|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 11.89749 | 11.89844 | -0.17331 | -0.35983 to -0.00030 |
| 2015–16 | 1,230 | 11.57261 | 11.59996 | 11.59832 | -0.02571 | -0.14140 to 0.09075 |
| 2016–17 | 1,230 | 12.40432 | 12.44395 | 12.44543 | -0.04110 | -0.18638 to 0.10928 |
| 2017–18 | 1,230 | 12.23005 | 12.40735 | 12.40921 | -0.17916 | -0.33288 to -0.04832 |
| 2018–19 | 1,230 | 12.81026 | 12.76628 | 12.77165 | 0.03861 | -0.07318 to 0.14661 |
| 2019–20 | 1,057 | 12.75021 | 12.72296 | 12.72211 | 0.02810 | -0.10711 to 0.14838 |
| 2020–21 | 1,080 | 13.58005 | 13.66709 | 13.68165 | -0.10160 | -0.23999 to 0.03200 |
| 2021–22 | 1,230 | 13.63715 | 13.44481 | 13.44325 | 0.19390 | 0.08162 to 0.30404 |
| 2022–23 | 1,230 | 12.48998 | 12.45555 | 12.45936 | 0.03061 | -0.09609 to 0.15883 |
| 2023–24 | 1,230 | 13.57195 | 13.50464 | 13.50505 | 0.06690 | -0.09059 to 0.23091 |
| 2024–25 | 1,230 | 13.55752 | 13.47663 | 13.47799 | 0.07953 | -0.03765 to 0.19946 |
| 2025–26 | 1,230 | 13.91243 | 13.82734 | 13.83076 | 0.08167 | -0.02711 to 0.19065 |
| All | 14,437 | 12.86988 | 12.86320 | 12.86562 | 0.00426 | -0.03545 to 0.04408 |

From the pinned historical event tables, take the slot-one shooter and same-team slot-two `other` actor on made field goals. Require exact agreement with every player's box FGM, 3PM and assists on both sides, rejecting self-passes and duplicate makes. This checks counts, not every pair identity. In the evaluation seasons 14,228 games supplied 696,782 assists; 211 excluded from graph history (versus 210 in the preliminary assist-only audit). All 14,439 games were forecast. Archived history may contain revisions.

For each team, estimate role declines from the last three reconciled games (15%, 25%, 60%) relative to up to 20 earlier games including those three; require at least ten within-season games. Compare lost connections and concentration of lost partners with the expected counts after swapping receivers with another uniformly drawn edge of the same game, retaining the original if either swap would create a self-pass. This preserves per-game passer and receiver totals, not exact time on court together. The weights and shrinkage are assumptions, not verified availability.

Fit two ridge regressions on earlier seasons starting in 2009–10 to predict changes in team assists and points from trailing 20-game box averages. Both use site, back-to-back, lost roles, individual assist and recipient losses and the swap comparison. The second adds actual minus swapped graph features. Only the difference in predicted points (home minus away) adjusts R8. Missing history gives zero adjustment for that side. On 25,190 eligible sides the richer model slightly worsened both assist RMSE (4.79675 → 4.79715) and points RMSE (11.93884 → 11.93897). Forecasts changed in 12,674 games, 158 from one side only. RMS change was 0.173 points across all games, maximum 1.73. All three link weights changed sign across seasons.

Opus 5.6 independently rebuilt historical pairs and enumerated all edge swaps, verified all 12 features, refitted the forecasts and reproduced the ledger and scores. Three cutoff perturbations left every forecast through each cutoff unchanged.

**Post-lock diagnostic, not independently reviewed:** compare each next reconciled game's matrix of assist counts with the prior 10–20 game average. Across 24,856 eligible team-games the mean sum of squared errors was 33.951 for swapped counts, 34.475 for observed counts and 33.858 for 25% observed plus 75% swapped. That blend improved this separate metric in all seasons. This exploratory comparison is not a game-margin result or a new candidate.

Model `b962b561`, lock `4b2f8835`, SHA-256 `624c0eca7ae36d6c33a2bd8e60cbb1024acdf4cce705d91e5f0e57d2c030ec6f`.

```sh
python scripts/tip_links.py "$build" "$ROOT/data/processed" "$out/round8-schedule.csv" "$out/round22.csv"
python scripts/tip_margin_score.py "$out/round22.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

## Round 23: live turnovers

**0/12 above +0.5.** Six smaller gains, best +0.16622 in 2021–22. Pooled gain −0.00762 (−0.04889 to +0.03456). R23 lost 0.01430 RMSE to R8 pooled and improved in only three seasons. Paired weekly interval for mean squared error reduction vs R8: −0.607 to −0.129. No adoption. Same exposed seasons, missing two prices, and inherited R8 timing limitations. No prices used for forecasts or selection.

| Season | Priced | Close | R8 | R23 | Gain | 95% interval |
|---|---:|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 11.89749 | 11.89668 | -0.17155 | -0.36830 to 0.00890 |
| 2015–16 | 1,230 | 11.57261 | 11.59996 | 11.61954 | -0.04693 | -0.16938 to 0.07481 |
| 2016–17 | 1,230 | 12.40432 | 12.44395 | 12.44313 | -0.03881 | -0.19198 to 0.11923 |
| 2017–18 | 1,230 | 12.23005 | 12.40735 | 12.41807 | -0.18801 | -0.34930 to -0.04648 |
| 2018–19 | 1,230 | 12.81026 | 12.76628 | 12.81110 | -0.00084 | -0.12377 to 0.12122 |
| 2019–20 | 1,057 | 12.75021 | 12.72296 | 12.74175 | 0.00845 | -0.12079 to 0.12432 |
| 2020–21 | 1,080 | 13.58005 | 13.66709 | 13.67514 | -0.09508 | -0.23376 to 0.03858 |
| 2021–22 | 1,230 | 13.63715 | 13.44481 | 13.47093 | 0.16622 | 0.05297 to 0.27548 |
| 2022–23 | 1,230 | 12.48998 | 12.45555 | 12.48742 | 0.00255 | -0.13546 to 0.14349 |
| 2023–24 | 1,230 | 13.57195 | 13.50464 | 13.50920 | 0.06275 | -0.10358 to 0.23134 |
| 2024–25 | 1,230 | 13.55752 | 13.47663 | 13.50246 | 0.05506 | -0.07054 to 0.18047 |
| 2025–26 | 1,230 | 13.91243 | 13.82734 | 13.81181 | 0.10062 | -0.01440 to 0.21624 |
| All | 14,437 | 12.86988 | 12.86320 | 12.87750 | -0.00762 | -0.04889 to 0.03456 |

Infer steals from a turnover's opposing slot-two actor. Require player steal totals (including overtime) to agree with the box on both sides. Use only accepted regulation possessions with a turnover on the last event (`end_seq − 1`), ≥8 seconds left and immediately adjacent accepted possession by the other side in the same period. Count points by the stealing side through the next possession and separately through its first eight seconds, excluding negative durations and totals outside 0–5. These are proxies, not official fast breaks. Each side must have ≥60 accepted regulation possessions. In evaluation, 214,290 steals in 14,227 games contributed history; all 14,439 games were forecast. The archive had no event rows for 193 games; 19 additional games failed the history checks. All 120 neutral sites had calendar-consistent sides. Archive revisions are possible.

On each date, before absorbing any results, estimate separate team ball-security and defensive-pressure effects around a league mean. Update by 3.5% of the opponent-adjusted error per game and halve team effects each offseason. Fit ridge on earlier seasons starting in 2009–10. Compare total turnover profiles plus home side against adding steal, early points and full ensuing scoring surplus profiles. Define surplus as next-possession points minus one per qualifying steal. Apply the change in estimated cost (1.05 per total turnover plus surplus) for away minus home to R8. Early points are not counted twice. The conversion scales, 100-possession assumption, decay and penalty are heuristic; R8 may already capture these effects.

| Per 100 possessions, 28,454 team-games | Baseline RMSE | R23 RMSE | Seasons improved |
|---|---:|---:|---:|
| Total turnovers | 3.71980 | 3.72099 | 6 |
| Qualifying steals | 2.82017 | 2.80119 | 12 |
| Early points | 4.03136 | 3.98977 | 12 |
| Surplus | 3.29403 | 3.28288 | 11 |

RMS forecast change 0.530 points, maximum 2.610. Post-lock decomposition on priced games: the turnover adjustment alone cost 0.00234 RMSE vs R8 and the surplus adjustment alone cost 0.00852. These separate comparisons are not additive or new candidates.

Opus 5.6 independently replayed the exact ledger, 2024 prefix, diagnostics, tests and scoring command. It found no blockers to recording the negative result. The reviewer’s separate reconstruction failed on a column error in its own script. Event attribution and the fit were reviewed in code, not independently reconstructed. Cutoff perturbations and the R8 interval were author checks, not reviewer replications.

Model `12b77be3`, lock `586664a7`, SHA-256 `e7cd490b4456ea6b4189ef13a230a1663641a7483d9af20de71d780daf05d48a`.

```sh
python scripts/tip_takeaway.py "$build" "$ROOT/data/processed" "$out/round8-schedule.csv" "$out/round23.csv"
python scripts/tip_margin_score.py "$out/round23.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

## Round 24: integrated scoring accounts

**0/12 above +0.5**, seven smaller gains, best +0.19650 in 2021–22. Pooled +0.00515 (−0.03530 to +0.04549) against #671. Worse than R8 by 0.00154 pooled, better in five seasons. No adoption or parity claim. Same previously exposed seasons, two missing closes and R8 limitations; not verified T−0 captures. No price inputs or price-based selection.

| Season | Priced | Close | R8 | R24 | Gain | 95% interval |
|---|---:|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 11.89749 | 11.89708 | -0.17195 | -0.35806 to 0.00201 |
| 2015–16 | 1,230 | 11.57261 | 11.59996 | 11.60593 | -0.03332 | -0.15617 to 0.08907 |
| 2016–17 | 1,230 | 12.40432 | 12.44395 | 12.44501 | -0.04069 | -0.19514 to 0.12060 |
| 2017–18 | 1,230 | 12.23005 | 12.40735 | 12.41124 | -0.18119 | -0.33834 to -0.04465 |
| 2018–19 | 1,230 | 12.81026 | 12.76628 | 12.76325 | 0.04701 | -0.06195 to 0.15336 |
| 2019–20 | 1,057 | 12.75021 | 12.72296 | 12.72168 | 0.02852 | -0.11294 to 0.15328 |
| 2020–21 | 1,080 | 13.58005 | 13.66709 | 13.67240 | -0.09235 | -0.23240 to 0.04429 |
| 2021–22 | 1,230 | 13.63715 | 13.44481 | 13.44064 | 0.19650 | 0.07485 to 0.31459 |
| 2022–23 | 1,230 | 12.48998 | 12.45555 | 12.46026 | 0.02971 | -0.10134 to 0.16125 |
| 2023–24 | 1,230 | 13.57195 | 13.50464 | 13.51117 | 0.06078 | -0.09329 to 0.21970 |
| 2024–25 | 1,230 | 13.55752 | 13.47663 | 13.47552 | 0.08200 | -0.03176 to 0.19920 |
| 2025–26 | 1,230 | 13.91243 | 13.82734 | 13.82868 | 0.08374 | -0.02367 to 0.19127 |
| All | 14,437 | 12.86988 | 12.86320 | 12.86473 | 0.00515 | -0.03530 to 0.04549 |

For both teams in 35,546 games, five quantities sum to player box points: estimated plays (FGA + 0.44 FTA + TOV − OREB), extra shots (OREB − TOV), two-point excess (2×2PM − 2PA), three-point excess (3×3PM − 3PA), and free-throw excess (FTM − 0.44 FTA). Forecast pace separately using estimated plays per 48 minutes. Learn team offense and opposing allowance per 100 shared plays, updating after each date with a 0.045 step, carrying 60% across summers. Use calendar sides and scores from 2014–15, including two official totals one point above box sums (`0021500994`, `0021601203`). Earlier neutral sites treated as home. Archives can include revisions.

Warm up in 1996–97. Use R13's prior-season weighted ridge on home effect, rest and pace-scaled strength. The standalone comparison sums the accounts before fitting (six features), versus fitting separately (18). Same penalty, different flexibility. On 14,437 priced games, standalone RMSE fell from 13.27597 to 13.24726, better in 10/12 (except 2014–15 and 2016–17), still 0.384 worse than R8.

The candidate learns two weights on past R8 errors: total minus R8 and split minus total. Update only after the whole date. Assumed 13-point noise and zero-centered prior widths 0.15 and 0.5. RMS change from R8 just 0.196 points. Paired weekly intervals on mean squared error reduction: +0.406 to +1.122 standalone, −0.123 to +0.044 integrated vs R8. Post-lock author diagnostic: suppressing the second term gives 12.86441. These intervals ignore repeated research.

Opus 5.6 reproduced the ledger and prefix, independently rebuilt the ratings, fits and scoring and perturbed three date cutoffs. No blockers to the negative result. Not a re-audit of R8 or the post-lock ablation.

Model `908e9774`, lock `193942fc`, SHA-256 `2f7b7a8d884ff725f371031bbfe43d1f69b47ed866832fe91764d601aeda6d24`.

```sh
python scripts/tip_accounting.py "$build" "$out/round8-schedule.csv" "$out/round24.csv"
python scripts/tip_margin_score.py "$out/round24.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

## Round 25: playoff carryover

**0/12 above +0.5**, seven smaller gains, best +0.19177 in 2021–22. Pooled +0.00536 (−0.03462 to +0.04550) vs #671. Improved over R8 only in 2022–23 and 2025–26; pooled 0.00132 worse. No adoption. Same exposed seasons, two unpriced games and inherited timing limitations. No price inputs or price-based selection.

| Season | Priced | Close | R8 | R25 | Gain | 95% interval |
|---|---:|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 11.89749 | 11.90347 | -0.17835 | -0.36296 to -0.00579 |
| 2015–16 | 1,230 | 11.57261 | 11.59996 | 11.60042 | -0.02781 | -0.14629 to 0.09062 |
| 2016–17 | 1,230 | 12.40432 | 12.44395 | 12.44825 | -0.04392 | -0.19316 to 0.11047 |
| 2017–18 | 1,230 | 12.23005 | 12.40735 | 12.41100 | -0.18094 | -0.33829 to -0.04606 |
| 2018–19 | 1,230 | 12.81026 | 12.76628 | 12.76698 | 0.04328 | -0.06628 to 0.14931 |
| 2019–20 | 1,057 | 12.75021 | 12.72296 | 12.72311 | 0.02710 | -0.10835 to 0.14598 |
| 2020–21 | 1,080 | 13.58005 | 13.66709 | 13.66780 | -0.08774 | -0.22779 to 0.04707 |
| 2021–22 | 1,230 | 13.63715 | 13.44481 | 13.44537 | 0.19177 | 0.07599 to 0.30431 |
| 2022–23 | 1,230 | 12.48998 | 12.45555 | 12.45515 | 0.03483 | -0.09311 to 0.16281 |
| 2023–24 | 1,230 | 13.57195 | 13.50464 | 13.50536 | 0.06660 | -0.08729 to 0.22634 |
| 2024–25 | 1,230 | 13.55752 | 13.47663 | 13.47691 | 0.08061 | -0.03479 to 0.19951 |
| 2025–26 | 1,230 | 13.91243 | 13.82734 | 13.82657 | 0.08586 | -0.02267 to 0.19498 |
| All | 14,437 | 12.86988 | 12.86320 | 12.86452 | 0.00536 | -0.03462 to 0.04550 |

Add 2,355 playoff boxes from seasons ending 1997–2025 to the R24 state updates. Each postseason ends before the next regular season begins. Regular-season targets only for regression and scoring. One playoff box (`0041400301`) sums to 88 vs 89 official points for one team; updates use box components. The correction to R8 is a single weight on the difference between the split models with and without playoff history. Start at half transfer (prior SD 0.35, game noise 13, all heuristic), learn from prior dates only. Weight fell to approximately zero by the 2018–19 opener. RMS change 0.069 points.

In the exploratory pre-2015 pilot, playoff history helped in five of five validation years, 11.78257 → 11.76831 pooled (1997 warmup, train 1998–2009, validate 2010–14). This **did not replicate**. Across 14,437 priced games the standalone estimate went from 13.24726 to 13.25026 (five better seasons). The estimated weekly interval for mean squared error reduction is −0.271 to +0.109 standalone, −0.067 to −0.003 vs R8, unadjusted for repeated screening. Post-lock diagnostic for either side's first 15 appearances of the season (2,792 priced games): 13.18778 → 13.19501 standalone, 12.79934 → 12.80296 vs R8. Do not retune the transfer weight on this sample.

Play-ins are missing from these boxes. Playoff and regular games get the same update rate. Opus 5.6 reproduced the ledger, prefix and unchanged R24 replay, independently rebuilt the forecasts and scores, and verified five playoff perturbations and same-date isolation. No blockers to recording the negative. The separate early-window diagnostic and pilot are author checks.

Model `0e1e84cd`, lock `a43c863a`, SHA-256 `dec56a83572fc388e5171d3a331dd818d62346e1fe80756a310d5fe94bfafbf4`.

```sh
python scripts/tip_accounting.py "$build" "$out/round8-schedule.csv" "$out/round25.csv" --playoffs
python scripts/tip_margin_score.py "$out/round25.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```

## Round 26: learned persistence

**0/12 above +0.5**, seven smaller gains, best +0.19232 in 2021–22. Pooled +0.00558 (−0.03476 to +0.04598) vs #671. Improved over R8 in four seasons, 0.00110 worse pooled. No adoption. Same previously exposed seasons, two missing prices, archived inputs and inherited timing limits. Not witnessed T−0 captures. No prices used in forecasting, training or selection.

| Season | Priced | Close | R8 | R26 | Gain | 95% interval |
|---|---:|---:|---:|---:|---:|---:|
| 2014–15 | 1,230 | 11.72513 | 11.89749 | 11.90026 | -0.17513 | -0.36036 to -0.00291 |
| 2015–16 | 1,230 | 11.57261 | 11.59996 | 11.59868 | -0.02607 | -0.14222 to 0.08943 |
| 2016–17 | 1,230 | 12.40432 | 12.44395 | 12.44731 | -0.04299 | -0.19515 to 0.11318 |
| 2017–18 | 1,230 | 12.23005 | 12.40735 | 12.40869 | -0.17863 | -0.33727 to -0.04254 |
| 2018–19 | 1,230 | 12.81026 | 12.76628 | 12.75780 | 0.05246 | -0.05798 to 0.15953 |
| 2019–20 | 1,057 | 12.75021 | 12.72296 | 12.71456 | 0.03564 | -0.10669 to 0.16267 |
| 2020–21 | 1,080 | 13.58005 | 13.66709 | 13.68409 | -0.10403 | -0.24330 to 0.03013 |
| 2021–22 | 1,230 | 13.63715 | 13.44481 | 13.44482 | 0.19232 | 0.07550 to 0.30441 |
| 2022–23 | 1,230 | 12.48998 | 12.45555 | 12.45020 | 0.03978 | -0.08627 to 0.16781 |
| 2023–24 | 1,230 | 13.57195 | 13.50464 | 13.50808 | 0.06387 | -0.09035 to 0.22193 |
| 2024–25 | 1,230 | 13.55752 | 13.47663 | 13.48206 | 0.07545 | -0.04266 to 0.19712 |
| 2025–26 | 1,230 | 13.91243 | 13.82734 | 13.82971 | 0.08272 | -0.02521 to 0.19137 |
| All | 14,437 | 12.86988 | 12.86320 | 12.86430 | 0.00558 | -0.03476 to 0.04598 |

Fit on 1996–97 through 2008–09 for the pilot; refit through 2013–14 and freeze for evaluation. Use the five R24 accounts in points, **not** pace-normalized. Remove home and rest effects, scale and rotate the differences so each combination has unit second moment and is uncorrelated with the others. Find directions with persistent performance against different opponents by diagonalizing the symmetrized 1–12 game lag moment. Estimate within-season retention by comparing with lags 31–42; use lags 1–24 spanning one offseason to estimate summer carry. These are approximate moments, not identified skill parameters. Shrinkage and bounds are assumptions. The diagonal filter treats each team's variance as independent and ignores the covariance between opponents induced by updates. The matched control uses 0.045 updates and 60% offseason carry.

Standalone validation on 5,909 earlier games (seasons ending 2010–14): 11.81876 → 11.79091. On 14,437 priced games: 13.30609 → 13.27567, better in ten seasons (not 2020–21 or 2021–22), still 0.41247 worse than R8. The candidate updates a single slope on the learned-minus-fixed change against R8 errors after each date (zero prior, SD 0.35, noise 13). RMS change to R8 just 0.148 points. Paired weekly intervals on mean squared error reduction: +0.252 to +1.364 standalone, −0.093 to +0.037 vs R8, unadjusted for repeated research.

Post-lock diagnostic on priced games: projecting actual-minus-fixed onto learned-minus-fixed gives slope 0.766 through the origin. R8-minus-fixed gives 0.738, leaving just 0.028 for actual-minus-R8, or 0.001 from 2018–19 onward. This describes overlap in the sample, not a new fitted candidate.

Opus 5.6 independently reproduced the forecasts, scores, fitted directions, updates and cutoff checks. No blockers to recording a negative. The reviewer found that the frozen standalone home adjustment leaves an average +0.83 home bias (+1.99 in 2020–21), and squared errors in one direction reached 1.8 times the assumed variance. The home adjustment is shared by the two standalone arms. The pilot and post-lock overlap diagnostic are author checks, not independent replications.

Model `b58c218d`, lock `f3705202`, SHA-256 `fafe5edc1f0ebb27cd10d658d707af984d1b67aa9b6a70c18dac6747159d7464`.

```sh
python scripts/tip_persistence.py "$build" "$out/round8-schedule.csv" "$out/round26.csv"
python scripts/tip_margin_score.py "$out/round26.csv" "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
```
