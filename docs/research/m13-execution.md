# Market prices, line movement and stake sizes, offline only (#804)

**Experimental**, `retrospective_exposed`, **evaluation only**. No forecast uses any of this, no bet is placed, and it is no evidence that betting on BILL would pay.

## What is and is not done

| #804 asks for | State |
| --- | --- |
| Player-prop benchmark with the bookmaker's margin | Code and tests on made-up quotes. **No real test: no approved source of player-prop prices exists.** |
| Line movement from the opening line to the close | Done for spreads, below |
| Movement before and after injury news, and at T−30 | Not possible with stored lines: the opening lines have no time of day. The code sorts quotes that have one. |
| Stake sizes for bets that depend on each other | Done as an offline function, tested on made-up bets |

`bil.evaluation.m13_execution` holds all three. A test fails if any other module or the web server imports it.

## Do opening spreads move toward the forecast?

The sealed walk-forward forecasts of v10 and BIL-Joint Context from #868 are compared with [#671's stored spreads](market-odds-history-671.md) (ADR-0084). 5,406 regular-season games have both an opening and a closing line:
2020-21, 2021-22, half of 2022-23, 2024-25 and 2025-26.

**The comparison with the opening line is not fair to it.** The forecasts use the injury reports 30 minutes before tip-off. The opening line was set hours or a day earlier. So a gain there shows mostly what later news is worth, not skill.
Only the closing line knows as much as the forecast.

| | Opening line | v10 | BIL-Joint Context | Closing line |
| --- | --- | --- | --- | --- |
| RMSE of the final margin | 13.79 | 13.54 | 13.52 | 13.54 |
| Share of the gap to the forecast that the line closes | | 0.48 [0.46, 0.50] | 0.46 [0.43, 0.48] | |
| The same, line-ups nearly unchanged (1,184 games) | | 0.40 [0.36, 0.45] | 0.38 [0.34, 0.42] | |

Lines move almost halfway toward the forecast, in every season (0.39 to 0.56). They still do when the expected line-ups differ little from the usual ones, but the opener also lacks the reports that say so.

What bets of one unit on the forecast's side would have returned, **at an assumed price of −110**, since these lines have no stored price. Such a bet must win 52.4% to break even. BIL-Joint Context:

| Forecast differs by more than | Games, open | Won | Return per unit | Games, close | Won | Return per unit |
| --- | --- | --- | --- | --- | --- | --- |
| 0 points | 5,406 | 56.5% | +0.077 [0.051, 0.103] | 5,406 | 52.3% | −0.001 [−0.026, 0.024] |
| 1 | 3,991 | 57.7% | +0.102 [0.075, 0.127] | 3,593 | 53.7% | +0.024 [−0.008, 0.057] |
| 2 | 2,709 | 59.0% | +0.126 [0.091, 0.161] | 2,124 | 54.3% | +0.037 [−0.002, 0.076] |
| 4 | 1,064 | 64.7% | +0.233 [0.177, 0.287] | 509 | 58.9% | +0.122 [0.045, 0.196] |

v10 at the close: 52.2%, and 56.6% in 444 games with more than 4 points between them.

- **At the open**, nobody could have placed these bets: the forecast did not exist yet.
- **At the close**, betting every game returned nothing. The gain at more than 4 points is one of eight results looked at (two models, four limits), in seasons on which the models were chosen. It is uneven: 49% to 66% by season. It is a question
  for new games, not a finding.
- Ranges are 95% intervals from resampling weeks. They do not cover the choice of models and limits.

## Player-prop benchmark

`benchmark` takes two-sided quotes with their time, our chances and the results. It removes the bookmaker's margin, compares log loss and Brier score with ours on the same questions, and reports the margin paid and the return at the offered price.
It refuses quotes seen after tip-off, forecasts newer than the quote, times without a zone and prices that cannot be from one moment. Pushes and players who did not play are left out.

To run it for real, someone must choose a source and check its license. A web search on December 23, 2026 found [The Odds API](https://the-odds-api.com/historical-odds-data/), a paid service that lists player props from May 2023 on, at 5-minute steps, and
[SportsDataIO](https://sportsdata.io/historical-odds), whose historical props we could not confirm. Neither was contacted or bought, and their terms were not reviewed.

## Stake sizes

`stakes` takes simulated results of several bets, as #800's draws give them, and returns a quarter of the stakes with the highest expected growth, at most 10% of the bankroll in all. Bets that win together get less.
#800 could not show that its links between different players are right, so `cautious` takes the smaller of the stakes with and without links. The stakes trust the forecast's chances fully, which the results above do not justify. That is why only a quarter is used, and why this stays offline.

## Reproduce

```sh
uv run python -m bil.evaluation.m13_execution --run RUN --lines LINES --games GAMES --output NEW_DIR
```

`RUN` holds #868's sealed predictions, `LINES` is #671's file (its hash is checked) and `GAMES` is #785's table. It takes a few seconds.
