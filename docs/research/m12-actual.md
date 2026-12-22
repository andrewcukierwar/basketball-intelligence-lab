# Actual impact, game attribution and win probability added (#794)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Original** conventions, **Experimental** results.
Protocol, written first: [m12-actual-protocol.md](m12-actual-protocol.md).

These numbers say what happened. They are not forecasts, and code stops them from feeding one.

## What was built

- **Season Actual impact** for 2016-17 to 2025-26: offence, defence and net per 100 possessions, each split into a
  luck-adjusted part and shooting luck. The split is exact.
- **Game attribution** for 6,061 games from 2021-22 to 2025-26: every event's change in expected points goes to named
  players, by component (shot quality, shot making, passing, rebounds, turnovers, fouls, free throws).
- **Win probability added** by the same event credits, using #796's live model.

## Season results

Means over ten seasons; each fit uses half a season's games and is checked on the other half.

| | Prior only | Raw | Luck-adjusted | Shooting luck |
| --- | --- | --- | --- | --- |
| Correlation of a player's change between halves | | 0.25 | **0.42** | 0.03 |
| RMSE of game margins in the other half | 13.89 | 13.44 | **13.34** | |

- Shooting luck barely repeats, which is what luck should do. The rest repeats much more.
- Use **raw** for what a player's minutes were worth, such as awards. Use **luck-adjusted** to judge how much of it was
  earned. Neither is a talent rating.
- For players with 1,000 possessions, luck moves net impact by 0.5 per 100 on average and by 2.4 at most.
- The standard error of a season's net impact is still about 3 per 100, so neighbours in a ranking are not separable.
- Halving or doubling the prior strength keeps the ranking (rank correlation at least 0.97).

## Game results

| Check | Result |
| --- | --- |
| 1. Points and win probability reconcile, every game | pass, to 1e-14 |
| 2. Shot quality calibrated within 0.05 points per tenth | pass, largest gap 0.046 |
| 3. Quality repeats more than making between halves | pass, 0.93–0.96 against 0.52–0.55 |
| 4. Unallocated points under one per game | **narrow fail**: 0.97–1.03; over one in four of five seasons |
| 5. Season sums against raw Actual impact (reported only) | correlation 0.62–0.68 |

Season check 3 also has one exception: in 2020-21 the raw fit beat the luck-adjusted one in held-out games (13.74 against
13.79). It lost in the other nine seasons.

Nothing was changed to turn a failure into a pass. The unallocated points come almost entirely from period boundaries,
where the value of having the ball starts or stops.

## Limits

- **Passing is flattered.** Passes that lead to a miss are not recorded, so passers share only in makes. Passing adds
  about 20 points a game across both teams, and shot making loses about 10 to balance it.
- **Defence is thin.** Apart from steals, blocks, drawn charges, rebounds and fouls, defensive credit is split equally
  among the five on court. Season Actual impact is the better source for defence.
- Shot quality sees location only: no defender, shot clock or play type.
- Shot making in one game mixes skill and luck.
- Time passing moves win probability by 0.17 a game and belongs to no player. Together with period and possession
  boundaries it leaves about 0.14 unallocated, and the pregame edge another 0.17.
- When a technical and a personal foul share a clock reading, a free throw can be credited to the wrong trip. Totals are
  unaffected.

## Separation from forecasts

- `ensure_pregame_eligible` refuses season and game records.
- `test_no_forecasting_module_imports_the_descriptive_ones` fails if any other module in `src/bil` imports these.
- Every row carries `do_not_use_as_pregame_feature`.

## Reproduce

`python -m bil.evaluation.m12_actual` with `--cache --suite --data --panel --states --forecasts --output`; about 40 seconds.
Shot archives and event builds are checked against pinned hashes. Two runs gave identical files. Outputs are private.
