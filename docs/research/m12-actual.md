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

Means over ten seasons.

| | Prior only | Raw | Luck-adjusted | Shooting luck |
| --- | --- | --- | --- | --- |
| Correlation of a player's change between odd and even games | | 0.25 | **0.42** | 0.03 |
| Margin RMSE in the season's second half, fitted on the first | 14.01 | 13.54 | 13.51 | |

- Shooting luck barely repeats, which is what luck should do. The rest repeats much more. Odd and even games share
  shooters' earlier attempts through the expected rates, so read these correlations as descriptive.
- Both versions beat the prior alone in all ten seasons. **Against each other they are about level:** luck-adjusted was
  better in six seasons and worse in four (2019-20, 2020-21, 2022-23, 2025-26). Season check 3 passes on average only.
- Use **raw** for what a player's minutes were worth, such as awards. Use **luck-adjusted** to see how much came from
  shots falling at unusual rates. Neither is a talent rating.
- For players with 1,000 possessions, luck moves net impact by 0.5 per 100 on average and by 2.4 at most.
- #551's approximate uncertainty for a season's net impact averages 2.9 per 100, so neighbours in a ranking are not
  separable.
- Halving or doubling the prior strength keeps the ranking (rank correlation at least 0.97).
- Margins here are the panel's possession margins, which leave out technical and flagrant free throws.

## Game results

| Check | Result |
| --- | --- |
| 1. Points and win probability reconcile to the recorded result, every game | pass, to 1e-13 |
| 2. Shot quality calibrated within 0.05 points per tenth | pass, largest gap 0.046 |
| 3. Quality repeats more than making between halves | pass, 0.93–0.96 against 0.52–0.55 |
| 4. Unallocated points under one per game | **narrow fail**: 1.02 in 2021-22 and 1.002 in 2024-25; 0.95–1.00 in the other three |
| 5. Season sums against raw Actual impact (reported only) | correlation 0.62–0.68 |

Check 3 uses expected points per shot and points above that, before credit is shared with passers and defenders.

The first version guessed free-throw types and failed check 4 in four seasons. Reading the source's labels fixed real
misallocations and left two seasons just over. What remains is mostly period boundaries, where the value of having the ball
starts or stops.

## Limits

- **Passing is flattered.** Passes that lead to a miss are not recorded, so passers share only in makes. Passing adds
  about 20 points a game across both teams, and shooters lose about 10 on shot making.
- **Defence is thin.** Apart from steals, blocks, drawn charges, rebounds and fouls, defensive credit is split equally
  among the five on court. Season Actual impact is the better source for defence.
- Shot quality sees location only: no defender, shot clock or play type.
- Shot making in one game mixes skill and luck.
- Time passing moves win probability by 0.17 a game and belongs to no player. Together with period and possession
  boundaries it leaves about 0.14 unallocated. The pregame edge is a separate 0.17.
- A team technical, or one with no named offender, is charged to nobody and shown as `technical`.

## Separation from forecasts

- `ensure_pregame_eligible` refuses season and game records.
- `test_no_forecasting_module_imports_the_descriptive_ones` fails if any other module in `src/bil` imports these.
- Every value column and CSV name starts with `postgame_`. The existing forecast guards in `m12_manifest` refuse those
  names, and a test checks each one. Every row also carries `do_not_use_as_pregame_feature`.
- These guards cover the project's own loaders and modules. They cannot stop someone renaming a column by hand.

## Reproduce

`python -m bil.evaluation.m12_actual` with `--cache --suite --data --panel --states --forecasts --output`; about 40 seconds.
Shot archives and event builds are checked against pinned hashes. Outputs are private.
