# Win totals, playoff chances, lottery and awards (#801)

**Experimental**, `retrospective_exposed`: these seasons were used in earlier work, also to choose settings of the ratings. No EPM or market data.

## Question

From a morning in mid-season, how well does playing out the remaining schedule forecast win totals, playoff and title chances? The rival
runs the same simulator knowing only each team's average margin so far.

## Method

`bil.models.season_sim` plays the rest of the season and the playoffs 10,000 times.

- **Strength** is the walk-forward ratings of JALEN times expected minutes, plus a weight on the team's average margin so far. Minutes and
  share of games come from #799's regressions, with a second fit for players under 12 minutes. When players are out, the others play up to
  12% more and a replacement (−1.5 per 100) takes the rest.
- **Who can play.** Each player's share of games is drawn around the forecast, and the missed games are one spell. Someone who is out now
  is out first. This uses #799's share, not #793's preseason model of games played, because #799's also knows the current season. How far
  shares scatter is fitted on past seasons.
- **Unknown level and drift.** Each team gets a random error at the start and a weekly random change. Their sizes and the
  coefficients are fitted by likelihood on all the margins still to come. This is the in-season change of talent; it is per team, not per player.
- **Playoffs.** Minutes are regular minutes squared, scaled to 240 with nobody above 44 (#793). What a point of strength and home court are worth there
  is refitted on earlier playoffs, starting from the regular season's values. Play-in, best-of-seven series and home court follow the rules.
- **Ties** go by record among the tied teams, leading the division, conference record, then a coin. The league's order has two more steps.
- **Lottery.** The 2027 rules: 16 teams share 37 balls, three worst 2 each, seven others 3 each, the ninth and tenth seeds 2 each, and the losers
  of the games between seventh and eighth 1 each. The three worst cannot pick later than 12th
  ([NBA](https://pr.nba.com/nba-board-of-governors-approves-new-draft-lottery-system-to-address-tanking/),
  [ESPN](https://www.espn.com/nba/story/_/id/48903380/sources-nba-bog-votes-expand-lottery-disincentivizes-tanking)). **Assumed**, because no
  source found says it: all 16 places are drawn, and a protected team that falls too far is moved up to 12th. Picks are the team's own, whoever owns them.
- **Awards.** A conditional logit on the ten winners of 2016-17 to 2025-26: box-score production, team wins and rating for MVP; defensive rating, steals and
  blocks, and team wins for DPOY; production and games for Rookie of the Year. The 65-game rule applies to the first two; 64 is used because the
  Cup final may add one. It is averaged over the simulated seasons.

Four dates a season (December 1 and 22, January 15, February 15; later in 2020-21), 2018-19 to 2025-26, settings refitted on earlier seasons
only. 2019-20 is left out: it stopped in March.

## Choices

Made on the likelihood of margins with training seasons up to 2021-22 (loss per game; lower is better):

| Strength from | Loss |
| --- | ---: |
| **Ratings and team margin** | **3.07480** |
| Ratings and the rating model's own team term | 3.07513 |
| Ratings only | 3.07521 |
| Team margin only (rival) | 3.07772 |

The separate playoff scale and home edge were added after a first run showed too little confidence in favourites, on all seasons together.
They help both arms, so the comparison stays fair, but the title scores are a little flattering.

## Results

Ours / rival. Later seasons were not used to choose the strength.

| | 2018-19 to 2022-23 | 2023-24 to 2025-26 |
| --- | ---: | ---: |
| Win total, RMSE | 4.88 / 5.26 | 5.29 / 5.36 |
| Win total, CRPS | 2.70 / 2.91 | 2.94 / 2.98 |
| Real total inside the 80% range | 81% / 81% | 78% / 77% |
| Playoffs, Brier | 0.129 / 0.143 | 0.086 / 0.087 |
| Playoffs, log loss | 0.390 / 0.429 | 0.271 / 0.273 |
| Finals, Brier | 0.0464 / 0.0535 | 0.0550 / 0.0569 |
| Title, Brier | 0.0247 / 0.0264 | 0.0237 / 0.0260 |
| Log loss of the real champion | 1.76 / 1.95 | 1.73 / 1.88 |

- **Win totals:** clearly better early, **only 1% better in the later seasons**. By date, RMSE is 6.2 on December 1, 5.6 on December 22, 4.7 on
  January 15 and 3.3 on February 15. The rival has 6.7, 5.8, 4.8 and 3.3.
- **Playoff chances are honest** in ten groups pooled over all seasons: the largest gap is 11 points, in a group of 59 forecasts, and most are under 5.
- **Title chances rest on seven champions.** Teams given 25% or more won 65% of the time against a forecast 35%, but that is 17 cases from a few seasons.
- Seasons, not games, are the sample: four dates of one season are nearly the same test. No interval is claimed.

### Awards

Average log loss of the real winner with that season left out of the fit. The rival applies the same votes to the day's own numbers.

| | MVP | DPOY | Rookie |
| --- | ---: | ---: | ---: |
| December 1 | 1.60 / 1.72 | 2.64 / 2.20 | 1.07 / 1.20 |
| December 22 | 1.43 / 1.57 | 2.29 / 1.96 | 0.91 / 0.99 |
| January 15 | 1.39 / 1.71 | 1.97 / 1.89 | 1.04 / 1.07 |
| February 15 | 1.24 / 1.52 | 1.87 / 1.92 | 0.73 / 0.93 |

The real MVP was in our top three 96% of the time. **For DPOY, playing the season out does not help**, and a guard won in 2021-22 whom the model gave no chance.
In the earlier seasons the rival was also better for MVP and Rookie. With seven votes each this shows a sensible method, not a proven one.

## Use

`bil.live.season` runs it nightly in the `playout` step (about 30 seconds) with `season.json`, fitted on all nine seasons.

## Limits

- Players who have not appeared this season are missing, even if they are due back.
- News reaches it only through missed games. Trades to come, tanking and rest at the end of a season are not in it.
- Neutral-site games count as home games.
