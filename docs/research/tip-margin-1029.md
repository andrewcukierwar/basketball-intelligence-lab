# Historical T−0 margin challenger · #1029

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
