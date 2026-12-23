# What a player is worth in trades and contracts (#802)

**Experimental**, `retrospective_exposed`: these seasons were used in earlier work. No EPM or market data. No rating, forecast or test reads salaries.

## Questions

1. Do #793's one-to-five-year changes work on JALEN's ratings?
2. When players changed teams in mid-season, did margins change as much as their ratings and minutes say?
3. What did first-round picks give?

`bil.evaluation.m13_values` answers them.

## Ratings one to five years ahead

#793 learned how ratings change with age and experience from its own ratings, which go back to 2003. JALEN's start in 2016. So #793's changes are fitted on finished earlier seasons and
added to JALEN's rating at a season's end. Each target season is scored on game margins with the real line-ups. The rival carries JALEN's rating forward unchanged.

Error in points (RMSE), changed / carried:

| Years ahead | Targets to 2022-23 | 2023-24 to 2025-26 | Real rating inside the 80% range (seasons) |
| --- | ---: | ---: | ---: |
| 1 | 13.39 / 13.55 | 14.15 / 14.28 | 81% (6) |
| 2 | 13.46 / 13.79 | 14.42 / 14.70 | 80% (5) |
| 3 | 13.55 / 13.98 | 14.90 / 15.35 | 80% (4) |
| 4 | 13.83 / 14.42 | 15.08 / 15.69 | 79% (2) |
| 5 | 14.08 / 15.13 | 15.12 / 15.93 | not testable |

**Better at every distance in both periods**, with every 95% interval of the difference below zero. Starting from JALEN instead of #793's own ratings gives a smaller error in the later seasons at every
distance, with the interval clear of zero at one, two and five years. The ranges use only seasons finished before the forecast was made, so five
years ahead has nothing to test on yet. They cover players with 1,000 or more possessions in the target season who were not newcomers.

## Moves

At four dates a season, 2016-17 to 2025-26 without 2019-20, every player's points above replacement are rating above −1.5, times expected minutes and share of games. Margins after the
date are regressed on the strength gap, average margin so far, and the points of players who later changed teams. A result of 1 would mean that points move in full.

| Seasons | Moves | Worth of a point | Standard error |
| --- | ---: | ---: | ---: |
| To 2022-23 | 1,342 | 0.89 | 0.22 |
| 2023-24 to 2025-26 | 695 | **0.25** | 0.33 |
| All nine | 2,037 | 0.66 | 0.22 |

The site uses 0.66 and adds its standard error to the ranges. **In the last three seasons the worth cannot be told from zero.** Moves are counted at each date, so one move can count up to four
times; the standard error leaves out whole seasons to allow for that. Teams that trade may also change in other ways, so this is not a clean experiment.

## Picks

Average points above replacement of the 600 first-round picks of 2003 to 2022 in each of their first four seasons, smoothed over the pick. Those who did not play count as zero. They
use #793's ratings and its newcomer level as replacement, so they do not compare exactly with the values of active players.

## Assumptions of the page

- **Wins.** A point a game is worth the slope of a win chance near 50%, about 2.5 wins in 82 games. Rest-of-season wins use each game's own forecast.
- **Signings.** A player on no team gets the rating and minutes the reader types, 80% of games, and a doubt of 2 points. Trade ranges combine the doubt about each player and about the worth of
  a move. **They were not tested on trades.**
- **Trades** keep every player's minutes and share of games, and replacements fill the rest. The numbers are the average case, not a line-up.
- **Money.** A win's price is what teams pay above the minimum, over all wins above replacement in the league. Spending of 1.1 caps and 7% growth are assumptions the reader can
  change. Contract values take ratings in full, without the cut for moves, because the price is a ratio and would cancel most of it.
- **Rules.** The page warns when a new contract starts above the largest salary for a player's service (25%, 30% or 35% of the cap), rises by more than 8% of the first salary, or puts the team over the second
  apron; and, with a salary file, when a team over the first apron takes back more than it sends or one over the second combines salaries for a dearer player. Picks are compared with 120% of the 2026 rookie scale
  ([Hoops Rumors](https://www.hoopsrumors.com/2026/07/rookie-scale-salaries-for-2026-nba-first-round-picks.html)). Other rules, such as exceptions and salary matching under the aprons, are not checked.
- **The cap** for 2026-27 is $164.961M, the tax $200.428M and the aprons $209.015M and $221.686M ([NBA](https://pr.nba.com/2026-27-salary-cap/),
  [Bleacher Report](https://bleacherreport.com/articles/25448479-2026-27-nba-salary-cap-1st-and-2nd-aprons-luxury-tax-levels-revealed-fa)).
- **The page is not the study.** It weights offence and defence by minutes, not possessions, and shifts ratings so that the league's average stays where it is today. The study scored neither step.
- **Rest.** The cost of a game off is the fall in the chance to win. **A gain in health is not measured**, so the page never says that rest pays.

## Limits

- Salaries on the page come from a file of November 18, 2026 ([ADR-0113](../DECISIONS.md)), a reader's own file, or typing. Payrolls are close, not official: they lack later signings, waivers and bonuses.
- Playoffs are left out of every value.
- Ratings credit some players with more than they can carry to another team. The moves show it, and three seasons are not enough to say how much.
