# Does per-game hustle improve v10's margins? Protocol (#946)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Written on 2026-12-25 before any scoring.

**Question.** Earlier tests used last season's hustle totals and gained little or nothing (#487, #549, #781, #913). Per-game hustle (ADR-0135) allows a rating that is up to date on the day of the game.

**Player rating.** For contested shots, deflections, loose balls recovered, screen assists and box outs: events above what an average player of that season had in the same minutes, over all earlier games, halved every 180 days, divided by the decayed minutes plus 500, per 36 minutes.
The average of a game's season is taken from its games up to that day, because the NBA's counting changed over the years. A game where a category was not recorded does not count for it. A player's zeros in `hus_no_row` count.

**Team value.** The players' ratings weighted by v10's own projected minutes 30 minutes before the tip, times five. The feature is home minus away.

**Clock.** A day's ratings use games of earlier days only. v10's projected minutes are those of its stored run. No market data and no EPM.

**Arms**, added to v10's margin at 30 minutes:

- `five`: five coefficients, least squares on v10's errors, without a constant.
- `one`: one coefficient for the sum of the five features, each divided by its standard deviation in the fitting games.

Both are fitted on earlier seasons only, starting with 2018-19, one season at a time. Nothing is tuned.

| Seasons | Use |
| --- | --- |
| 2018-19 | Fitting only |
| 2019-20 to 2022-23 | Judging |
| 2023-24 to 2025-26 | Reported once |

2026-27 is not read.

**Rule.** RMSE over all games of the harness, resampling calendar weeks 10,000 times, seed 535. An arm is adopted for a prospective check only if its 99% interval against v10 is below zero in the judging seasons and the change keeps its sign later.
53 changes have been tried on v10's margins; these make 55. The fitted coefficients are shown with their standard errors.

**Also reported:** whether the rating predicts a player's own next game, as the correlation of the rating with their later rate, to show that a null result does not come from a broken feature.
