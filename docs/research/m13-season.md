# Win totals, playoff chances, lottery and awards (#801)

**Experimental**, `retrospective_exposed`: these seasons were used in earlier work, also to choose settings of the ratings. No EPM or market data.

## Question

From a morning in mid-season, how well does playing out the remaining schedule forecast win totals, playoff and title chances? The rival
runs the same simulator knowing only each team's average margin so far.

## Method

`bil.models.season_sim` plays the rest of the season and the playoffs 10,000 times.

- **Strength** is the walk-forward ratings of JALEN times expected minutes, plus a weight on the team's average margin so far. When players are out, the
  others play up to 12% more and a replacement (−1.5 per 100) takes the rest.
- **Who can play.** The share of coming games starts from #799's regression, which knows the current season, with the inputs of #793's games-played
  model added: three seasons of games played, and age. Each player's true share is then drawn around that. The player is in or out for a week at a time, and half
  the time the state of one week carries over to the next, so an injury can last into the playoffs. Both numbers are fitted on past seasons.
- **Unknown level and drift.** Each team gets a random error at the start and a weekly random change. Their sizes and the other coefficients
  are fitted by likelihood on all the margins still to come, with the spread caused by absences included. This is the in-season change of talent; it is per
  team, not per player.
- **Playoffs.** Minutes are regular minutes squared, scaled to 240 with nobody above 44 (#793). What a point of strength and home court are worth
  there is refitted on earlier playoffs, starting from the regular season's values.
- **Schedule.** Games whose teams are not known yet are filled with random teams that miss games. Postponed games are played in the first week.
- **Lottery.** The 2027 rules: 16 teams share 37 balls, three worst 2 each, seven others 3 each, the ninth and tenth seeds 2 each, and the losers
  of the games between seventh and eighth 1 each. The three worst cannot pick later than 12th
  ([NBA](https://pr.nba.com/nba-board-of-governors-approves-new-draft-lottery-system-to-address-tanking/),
  [ESPN](https://www.espn.com/nba/story/_/id/48903380/sources-nba-bog-votes-expand-lottery-disincentivizes-tanking)). **Assumed**, because no
  source found says it: all 16 places are drawn, and a protected team that falls too far is moved up to 12th. Picks are the team's own, whoever owns them.
- **Awards.** A conditional logit on the ten [winners](https://www.espn.com/nba/history/awards) of 2016-17 to 2025-26: box-score production, team wins and rating for MVP; defensive
  rating, team wins, and steals, blocks and 0.15 of rebounds for DPOY; production and games for Rookie of the Year. The 65-game rule applies to the first two from 2023-24:
  games of 20 minutes, two of 15 to 20, and a played Cup final. Every simulated game to come counts. Before 2023-24 we ask for 50 games and for rookies 33; those limits are ours.

### Approximations

- **Ties** go by record among the tied teams, then leading the division, conference record, and a coin. Teams that share a division's best record all count as leaders. The
  league's procedure has more steps and restarts when a tie breaks up. Equal records in the Finals give home court by a coin.
- Neutral-site games count as home games.

### The backtest

Four mornings a season (December 1 and 22, January 15, February 15; later in 2020-21), 2018-19 to 2025-26, settings refitted on earlier seasons only. 2019-20 is left out: it
stopped in March. So are the first two mornings of 2020-21, when half the schedule was not out. That leaves 26 mornings. Cup-dependent games are hidden before
December 10. Two things still differ from a real morning:

- a game that was later postponed sits on its new date, because no copies of old schedules exist here;
- players stay with the last team they appeared for, while the nightly run uses today's rosters and drops waived players.

## Choices

Made on the likelihood of margins in the seasons up to 2022-23 (loss per game; lower is better):

| Strength from | Loss |
| --- | ---: |
| **Ratings and team margin** | **3.07398** |
| Ratings only | 3.07407 |
| Ratings and the rating model's own team term | 3.07428 |
| Team margin only (rival) | 3.07772 |

The first three are nearly equal. The separate playoff scale and home edge were added after a first run showed too little confidence in favourites, on all seasons
together. They help the rival too, but the title scores are a little flattering. #793's inputs make no real difference to forecasts of games played (loss 19.509 against
19.520 in the earlier seasons, 22.657 against 22.656 later). They stay because #801 asks for them.

## Results

Ours / rival. The strength was not chosen on the later seasons. Playoff and title chances are clipped away from 0 and 1 before taking logs.

| | 2018-19 to 2022-23 | 2023-24 to 2025-26 |
| --- | ---: | ---: |
| Win total, RMSE | 4.56 / 5.04 | 5.33 / 5.36 |
| Win total, CRPS | 2.51 / 2.78 | 2.96 / 2.98 |
| Real total inside the 80% range | 82% / 82% | 79% / 78% |
| Playoffs, Brier | 0.122 / 0.139 | 0.089 / 0.087 |
| Playoffs, log loss | 0.371 / 0.420 | 0.277 / 0.274 |
| Finals, Brier | 0.0470 / 0.0542 | 0.0550 / 0.0570 |
| Title, Brier | 0.0259 / 0.0270 | 0.0236 / 0.0260 |
| Log loss of the real champion | 1.86 / 2.02 | 1.74 / 1.88 |

- **Win totals and playoff chances:** clearly better early. **In the last three seasons, no better than the team's margin alone**: 0.5% better on wins, slightly worse on
  making the playoffs. By date, RMSE is 6.2, 5.4, 4.7 and 3.3; the rival has 6.7, 5.7, 4.8 and 3.3.
- **Later rounds and titles** are better in both periods.
- **Playoff chances by tenth of the scale:** the largest gap is 13 points (forecast 45%, happened 32%), in a group of 40 forecasts. The others are within 7.
- **Title chances rest on seven champions.** Teams given 25% or more won 56% of the time against a forecast 36%, but that is 16 cases.
- Seasons, not games, are the sample: the dates of one season are nearly the same test. No interval is claimed.

### Awards

Average log loss of the real winner, with that season left out of the fit and no chance below one in a million. The rival applies the same votes to the day's own numbers, as if the season ended.

| | MVP | DPOY | Rookie |
| --- | ---: | ---: | ---: |
| December 1 | 1.47 / 2.19 | 3.68 / 7.58 | 1.13 / 1.30 |
| December 22 | 1.32 / 1.78 | 3.59 / 7.66 | 0.99 / 1.09 |
| January 15 | 1.40 / 1.35 | 2.64 / 6.55 | 1.04 / 1.04 |
| February 15 | 1.23 / 1.15 | 2.38 / 4.57 | 0.72 / 0.71 |

- Playing the season out helps in December. **For MVP and Rookie it does not help from mid-January.**
- The real winner was in our top three 96% of the time for MVP, 85% for Rookie and 77% for DPOY. DPOY chances are weak: a guard won in 2021-22 whom the model gave almost none, and
  such cases also make up most of the rival's loss.
- There are seven votes per award, so this shows a sensible method, not a proven one.

## Use

`bil.live.season` runs it nightly in the `playout` step (about 30 seconds) with `season.json`, fitted on all the seasons.

## History

The first version was changed after an independent review: injured players always came back for the playoffs, the fit and the simulation used
different spreads for absences, the backtest knew Cup and 2020-21 games too early, the award rule was a flat 64 games, and the awards' rival was not really
today's numbers. Its better-looking later win totals (5.29 against 5.36) are replaced by the numbers above.

## Limits

- Players who have not appeared this season are missing, even if they are due back.
- News reaches it only through missed games. Trades to come, tanking and rest at the end of a season are not in it.
