# Market prices, line movement and stake sizes, offline only (#804)

**Experimental**, `retrospective_exposed`, **evaluation only**. No forecast uses any of this, no bet is placed, and it is no evidence that betting on BILL would pay.

## What is and is not done

| #804 asks for | State |
| --- | --- |
| Player-prop benchmark with the bookmaker's margin | Code and tests on made-up quotes. **No real test: no approved source of player-prop prices exists.** |
| Line movement from the opening line to the close | Done for spreads, below |
| Movement before and after injury news, and at T−30 | **Not done.** It needs several timed quotes a game, and stored opening lines have no time. |
| Stake sizes for bets that depend on each other | Done as an offline function, tested on made-up bets |

`bil.evaluation.m13_execution` holds all three. A test fails if another module or the web server has an ordinary import of it.

## Do opening spreads move toward the forecast?

The sealed walk-forward forecasts of v10 and BIL-Joint Context from #868 are compared with [#671's stored spreads](market-odds-history-671.md) (ADR-0084). 5,406 regular-season games have both an opening and a closing line:
2020-21, 2021-22, half of 2022-23, 2024-25 and 2025-26.

What these lines can and cannot show:

- **Opening lines have no time.** The forecasts use the injury reports 30 minutes before the scheduled tip-off, which an earlier line could not have known. We think that explains much of a gain at the open (**Inferred**), but did not measure it.
- **Opening and closing lines mostly come from different sources**: 5,356 of 5,406 games. So "movement" also holds the difference between two books or averages. It is not the closing line value of a real bet.
- **Closing lines:** 5,318 were seen at or after the forecast's cut-off, 30 minutes before the scheduled tip-off, and before the real one. 71 have no time, 11 are older than the forecast's information and 6 were seen after tip-off. The table of returns at the close uses only the 5,318.

| All 5,406 games | Opening line | v10 | BIL-Joint Context | Closing line |
| --- | --- | --- | --- | --- |
| RMSE of the final margin | 13.79 | 13.54 | 13.52 | 13.54 |
| Slope of the movement on the gap to the forecast | | 0.48 [0.46, 0.50] | 0.46 [0.43, 0.48] | |
| The same, where line-up changes moved the forecast by under half a point net (1,184 games) | | 0.40 [0.36, 0.45] | 0.38 [0.34, 0.42] | |

The closing line lies almost halfway from the opening line to the forecast, by a regression through zero, in every season (0.39 to 0.56). The last row does not mean that no news came: large changes on both teams cancel out.

What bets of one unit on the forecast's side would have returned, **at an assumed price of −110**, since we compare lines without their price. Such a bet must win 52.4% to break even. BIL-Joint Context:

| Forecast differs by more than | Games, open | Won | Return per unit | Games, close in time | Won | Return per unit |
| --- | --- | --- | --- | --- | --- | --- |
| 0 points | 5,406 | 56.5% | +0.077 [0.051, 0.103] | 5,318 | 52.3% | −0.002 [−0.027, 0.023] |
| 1 | 3,991 | 57.7% | +0.102 [0.075, 0.127] | 3,531 | 53.5% | +0.021 [−0.011, 0.053] |
| 2 | 2,709 | 59.0% | +0.126 [0.091, 0.161] | 2,087 | 54.0% | +0.031 [−0.007, 0.070] |
| 4 | 1,064 | 64.7% | +0.233 [0.177, 0.287] | 503 | 58.6% | +0.117 [0.041, 0.190] |

v10 at the close: 52.1%, and 56.2% in 434 games with more than 4 points between them. With all 5,406 closing lines the numbers hardly change.

- **At the open**, these are not bets that anyone could have placed: the forecast uses information from half an hour before tip-off.
- **At the close**, betting every game returned nothing. The gain at more than 4 points is one of eight results looked at (two models, four limits), in seasons on which the models were chosen. It is uneven: 49% to 66% by season with all closing lines.
  It is a question for new games, not a finding.
- Ranges are 95% intervals from resampling weeks. They do not cover the choice of models and limits.

## Player-prop benchmark

`benchmark` takes two-sided quotes with their time, our chances of the over and of a push, and the results. It removes the bookmaker's margin and compares log loss and Brier score with ours on the same questions, given no push. It also reports the
margin in the prices and the return at the offered price, with the stake back at a push. It refuses quotes seen after tip-off, forecasts newer than the quote, times without a zone, and prices whose implied chances add up to less than 1.
Players who did not play are left out. `moment` names a quote as the first, the last, or before or after a given news time. It does not pick a quote for T−30.

To run it for real, someone must choose a source and check its license. A web search on December 23, 2026 found [The Odds API](https://the-odds-api.com/historical-odds-data/), a paid service that lists player props from May 2023 on, at 5-minute steps, and
[SportsDataIO](https://sportsdata.io/historical-odds), whose historical props we could not confirm. Neither was contacted or bought, and their terms were not reviewed.

## Stake sizes

`stakes` takes simulated results of several bets, as #800's draws give them, and returns a quarter of the stakes with the highest expected growth, scaled down if they add up to more than 10% of the bankroll. Bets that win together get less.
#800 could not show that its links between different players are right, so `cautious` takes the smaller of the stakes with and without links. The stakes trust the forecast's chances fully, which the results above do not justify. That is why only a quarter is used, and why this stays offline.

## Reproduce

```sh
uv run python -m bil.evaluation.m13_execution --run RUN --lines LINES --games GAMES --output NEW_DIR
```

`RUN` holds #868's sealed predictions, `LINES` is #671's file (its hash is checked) and `GAMES` is #785's table. It takes a few seconds.
