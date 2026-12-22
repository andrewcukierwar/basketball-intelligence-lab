# Market-implied ratings and the disagreement monitor (#785)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** One run of the [protocol](m12-implied-ratings-protocol.md)
merged in #850, with no changes after it. Private odds; aggregates only. Nothing here changes Pure, Frontier, v10 or the trial.

## Answer

- **Earlier closing lines rate teams better than earlier results do.** The main test passed.
- **Neither beats v10.** Lines-only ratings are 0.27 points worse than v10 in the deciding seasons and 0.14 later.
- **Disagreements last, but do not show who is right.** The next game's gap points the same way as the
  last five games' average 62–64% of the time, whichever way that is. v10 is the closer of the two about half the time, whatever the size of the gap.

## Accuracy on the same games

Margin RMSE, lower is better. Intervals are 95%, resampling weeks.

| Arm | 2021-22 to 2022-23 (2,460 games) | 2023-24 to 2025-26 (3,680 games) |
| --- | ---: | ---: |
| v10 (BIL Pure) | 12.953 | 13.706 |
| #781 `enhanced` | 12.958 | 13.701 |
| #781 `combined` | 12.975 | 13.698 |
| #781 `frontier` | 13.011 | 13.729 |
| Ratings from earlier lines | 13.224 | 13.849 |
| Ratings from earlier results | 13.368 | 14.056 |
| **Lines minus results (main test)** | **−0.144 [−0.251, −0.038]** | −0.207 [−0.290, −0.120] |
| Lines minus v10 | +0.270 [+0.186, +0.353] | +0.143 [+0.066, +0.222] |

Lines beat results in all five seasons; the 2021-22 interval includes zero. Log loss agrees (0.621 against 0.628, then 0.587 against 0.597).

## Are the implied ratings sound?

- The next closing line lands 2.2 points (RMSE) from the implied margin. It falls inside the stated 80% range 82% of the time and the 95% range
  95% of the time.
- By April 2026 a team's rating had a standard deviation of about 1.1 points from lines and about 2 from results.
- Only differences between teams can be known, so ratings are held to a zero sum. Home court settled near 2.0 points and a
  back-to-back near −1.8.
- **Limit:** two settings landed on the edge of the grid (rating drift 0.45 for lines, one-game noise 14 for results). A wider grid might improve either
  arm. It was not tried, because the results had been seen.
- **Limit:** lineup news is slightly underweighted. The part of the line the ratings miss still leans the way of the lineup news (correlation
  0.12–0.14).

## Do disagreements last?

Correlation between a team's trailing average and its next game, deciding seasons then later:

| Window | Whole gap | Standing part | News part |
| --- | ---: | ---: | ---: |
| Last game | 0.32 / 0.29 | 0.31 / 0.27 | 0.07 / 0.04 |
| Last 3 | 0.38 / 0.37 | 0.37 / 0.33 | 0.02 / 0.03 |
| Last 5 | 0.38 / 0.39 | 0.38 / 0.34 | −0.01 / 0.02 |
| Last 10 | 0.37 / 0.38 | 0.37 / 0.32 | −0.02 / 0.03 |
| Season to date | 0.31 / 0.33 | 0.28 / 0.25 | −0.04 / −0.01 |
| 10-game half-life | 0.36 / 0.37 | 0.35 / 0.30 | −0.04 / −0.01 |

The split works as intended: v10's standing difference from the market carries over, and the news part does not.

## Who is closer?

| Gap | v10 closer | v10 minus market, average miss |
| --- | ---: | ---: |
| Under 1 point | 49% / 51% | +0.02 / +0.00 |
| 1 to 2 | 52% / 49% | −0.07 / +0.02 |
| 2 to 4 | 47% / 48% | +0.11 / +0.13 |
| 4 or more | 53% / 45% | −0.32 / +0.50 |

Gaps of 4 or more cover only 190 and 265 games and point opposite ways in the two periods, so they show nothing reliable. Both forecasts miss by 10 or more in the
same direction in 39–41% of games. That could be game-to-game chance or errors they share; this study cannot tell which.

## Pelicans

| Season | v10 minus market per game | Rank by size of gap | Same direction | v10 minus market, average miss |
| --- | ---: | ---: | ---: | ---: |
| 2021-22 | +2.06 | 2nd of 30 | 88% | +0.09 |
| 2022-23 | +0.79 | 13th | 73% | +0.03 |
| 2023-24 | −0.52 | 19th | 66% | −0.03 |
| 2024-25 | −0.55 | 13th | 60% | +0.27 |
| 2025-26 | +0.07 | 30th | 45% | −0.14 |

The Pelicans stand out only in 2021-22. v10 rated them two points a game above the market all season, and its average miss was no smaller.
There is no sign of lasting mispricing.

## Data

| | |
| --- | --- |
| Usable lines | 1,057 of 1,080 games in 2020-21, then 1,218–1,230 a season (at least 99%) |
| Rejected | 27 quotes taken after real tip-off, 1 spread beyond 25 points |
| Dropped | 734 rows for other events, such as playoffs and postponed dates |
| Settings from 2020-21 | lines: drift 0.45, no extra drift for new players, noise 1.5; results: drift 0.1, 10 for new players, noise 14 |

## What follows

The implied ratings go to #786–#788 as an information source. Whether a lasting gap predicts v10's **next miss** was not tested here; #786
and #787 test it, including whether v10 is less accurate after a lasting gap.
