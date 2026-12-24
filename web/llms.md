BILL (Basketball Intelligence Learning Lab) is a private, noncommercial research site. Its numbers come from JALEN,
an **experimental** model, and are rebuilt every night. Do not republish them.

## Rules for using the numbers

- **Name the edition.** `/api/edition` gives its day, cutoff and version. Other addresses take `?edition=<id>`, so that several answers come from the same one.
- **If `synthetic` is true, every name and number is invented.**
- **Give the uncertainty.** `net_sd` is a standard deviation: the 95% range is 1.96 times that. `low` and `high` are 80% ranges for wins, WAR and trades, and 95% ranges in `/api/record`. `p10` to `p90` is an 80% range.
- **Ratings are per 100 possessions; the players page ranks per game.** To get impact per game, take `net` × `minutes` / `games` × 2.09 / 100. Without games there is none. Say which of the two you quote.
- **Finished seasons.** `/api/seasons` lists them. `?season=2025` on players, a profile, teams, record, fantasy or movers gives 2025-26. Ratings are then from the season's last morning, `war` counts the possessions really played, and every forecast in `record` was made later.
- **Keep hindsight apart.** `happened` in a profile and the `hindsight` table say what finished games were worth. They are not ratings or forecasts, and nothing in a forecast uses them.
- **Windows.** In `/api/record`, `windows` has the scores of the last 7 days, the last 30 days and the season; every row of one window covers the same games. `market.windows` adds the closing line, on the games that have one. In `/api/impact`, `margins` does the same for player ratings. There, `pregame` and `close` are pregame forecasts; all other rows use the minutes really played and a scale fitted to the season's results, so do not call it a fair race.
- **Forecasts can be replays.** In `/api/record`, `sealed` counts the forecasts saved before tip-off and `signed` those with an outside timestamp. The others were made later from information dated before each game.
- What-if answers are hypothetical. Chances of stat lines are model estimates, not betting advice.
- Salaries, where present, are for private use only.

## What the words mean

| Word | Meaning |
| --- | --- |
| `offense`, `defense`, `net` | Rating in points per 100 possessions, closer to zero than the model's own (offense × 0.93, defense × 0.85) because those are too far apart. 0 is the average of all rated players. Higher is better, also for defense. **Not in a lineup** (`/api/teams`, `lineups`): there they are points scored and points allowed per 100 possessions, so lower `defense` is better. **Not in a trade or in `happened`** either: those are changes in a team's points and hindsight impact, on their own scale |
| `projection` | The same rating before opening night, or before a later starter's first game |
| `war` | Projected wins above a replacement player (rated -1.3) over a full 82 games. `happened.war` is hindsight: wins so far |
| `parts` | What a rating is made of. `on_court` is what results with the player on court add to the box score |
| `factors` | The same rating as four factors that add up to it: `shooting`, `turnovers`, `rebounding` and `free_throws`. On defense, positive is what the player's team stops. `null` if the night has no split |
| `percentile` | Among regular players; 100 is best |
| `margin` | In forecasts, home points minus away points. In a team's results and averages, and a player's game log, that team's points minus the opponent's. `home_win_probability` runs from 0 to 1 |
| `share` | Share of games played, or of possessions, from 0 to 1 |
| `rmse`, `log_loss`, `brier` | Forecast errors; lower is better |

`/api/explore` lists flat tables with the meaning of every column, and `/api/explore/{table}` holds their values, column by column.
