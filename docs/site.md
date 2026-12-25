# The BILL website: data and pages (#873)

BILL shows the nightly model output in a browser. It runs on one machine only. Publishing needs the approval in #49.
All model values are **Experimental**. No rating or forecast uses betting data; the Track Record compares its totals with those of closing lines.

## Run it

1. Make the site's data from the nightly runner's output folder ([runbook](refresh.md#nightly-runner-for-2026-27-865)).
   This takes about 5 seconds and fits nothing. Run it again after each nightly build or refresh.

   ```sh
   uv run python -m bil.site.build --live /path/to/live-output
   ```

   Once a season, first make the library of past seasons that profiles compare players with (about 20 seconds):

   ```sh
   uv run python -m bil.site.library --data /path/to/data --ratings /path/to/run/ratings.parquet --live /path/to/live-output --last 2025
   ```

   Then make the pages of the finished seasons, 2016-17 to 2025-26, from any finished night (about 15 seconds). They need the library. Make both again when the shown scale changes:

   ```sh
   uv run python -m bil.site.seasons --data /path/to/data --live /path/to/live-output --run /path/to/run
   ```

2. Start the server and the pages as [web/README.md](../web/README.md) describes, with `BILL_LIVE` set to the same folder.

## Where the data comes from

`bil.site.build` reads the newest export, and the run that made it, through one module: `bil.site.source`. Before it opens a file it
checks the file's hash against the receipts that the export's manifest lists. A changed or missing file stops the build, and the
last good site data stays in place. The site never shows invented data unless `BILL_LIVE=synthetic` is set, and then every page says so.

Each build is a new folder, `<live output>/site/<UTC time>/`:

| File | Content |
| --- | --- |
| `edition.json` | Its id, day, model, code version, export, freshness and sources |
| `players.json` | One row per rated player, with 30 days of ratings |
| `players/<id>.json` | One player's rating by day, its parts, skills, type, similar seasons, matchups and hindsight credit |
| `teams.json` | Every team's results, strength, rotation, lineups |
| `games.json`, `games/<id>.json` | Today's forecasts, ranges, reports, player lines, and the numbers behind the what-if tool |
| `season.json` | Win totals, places, rounds, picks and award races from the simulated seasons |
| `fantasy.json` | Rates, minutes and availability of every regular player, and today's openings |
| `props/<game>.json`, `.bin` | Players' ranges, and every simulated draw as one byte a number |
| `inplay.json`, `replays/<game>.json` | Today's first quarters and halves, and this season's games forecast after every play |
| `record.json` | Track Record, with the totals against closing lines |
| `explore.json`, `explore/<table>.json` | The flat tables of the explore page and what each column means |
| `styles.json` | The style map: eleven style numbers of every player-season since 2001-02 |
| `movers.json` | What stands out: rating moves, gaps to the box score, tonight's key players, and luck in hindsight |
| `impact.json` | JALEN next to other public ratings on Hoop Impact Bench's test |

## Finished seasons (#926)

The season picker at the top right opens a page for an earlier season; the address then has `?season=2025` for 2025-26. `bil.site.seasons` writes these pages to `<live output>/seasons/`, apart from the nightly editions.

| Page | From | What it shows |
| --- | --- | --- |
| Players, profiles | 2016-17 | The rating on the season's last morning, on opening night and in between; skills, type and play types of that season |
| Teams | 2016-17 | Final standings, strength over the last 10 games, rotations and lineups |
| Movers | 2016-17 | Rating changes from opening night to the end |
| Fantasy | 2016-17 | What players really did |
| Track Record | 2018-19 | Forecasts rebuilt later from information dated before each game. None was saved before tip-off, and the model was tuned on these seasons |
| Explore | 2016-17 | One table for all seasons, `past_seasons` |

- A season's rating knows that season and the ones before it, and nothing after. The last day's games are not in it.
- **WAR** there is (shown rating at the end + 1.335) × possessions really played / 100 × wins per point. It is not the projected WAR of the season in progress.
- Everything covers the regular season. Teams have today's names. A handful of players with few minutes have no name in the roster files and are left out.
- Pages about games still to be played, and the comparison with other public ratings, have no past. They say so and never show this season under an old label.

## Players

- **Season impact** is JALEN's rating before the day's games, from the export's `ratings`. It combines this season with earlier ones.
  It is not #794's hindsight value of what happened.
- **Shown scale (#921, ADR-0121).** On the site, offense is the model's own times 0.93 and defense times 0.85 (`bil.site.scale`); impact is their sum, and ranges and parts follow. From 2018-19 to 2025-26
  teams scored 0.93 points for each point of their players' offense and stopped 0.85 for each point of their defense. The export keeps the model's own ratings, and no forecast or trade result changes. WAR does.
- **Impact per game (#948, ADR-0123).** The table ranks by it. It is the rating × minutes per game × 2.09 possessions a minute / 100, worked out in the browser (`perGame` in `web/numbers.js`).
  The league's pace was between 2.045 and 2.13 in every season since 2016-17, so one number serves all of them. "Per 100 possessions" in the table's controls brings the rate back, and it has its own column
  either way. The chart, projections and changes stay per 100, and so does the API. [How other metrics present theirs](research/impact-units-948.md).
- **Preseason projection** is the same rating before opening night. A player whom the model did not follow
  then, such as a rookie, has the rating from before the first game instead, and the page gives that date. If the play-by-play of
  the first game was missing, that rating already knows the player's first box scores, so the page shows no projection.
- **Minutes** and games count the regular season up to the day before.

### The four factors (#916, ADR-0119)

A profile splits the rating into shooting, turnovers, rebounding and free throws on both ends. Make the night's table before the site build. It takes about five minutes and 6 GB of memory:

```sh
uv run python -m bil.live.factors --config /path/to/config.json
```

It reads the newest finished night and writes to `<live output>/factors/`. Without a table, or if a player is not in it, the page leaves the section out. A changed table stops the build.

## Movers and surprises (#894)

`/research/movers` sorts numbers that the edition already has. Nothing is fitted and no language model is used, so the same edition always gives the same lists. **Original** choices.

- **Who counts:** players with a regular's minutes (300 once the season is under way) and a rating whose standard deviation is at most 1.25 times the middle regular's.
- **Rating moves** compare today's rating with the one 14 and 30 days ago. If that day had no games, it uses the next game day: no game that the model uses was played in between. Players without a rating then are left out. Most moves are smaller than the doubt about the rating itself, and the page says so.
- **Better or worse than the box score** is the "Results with this player on court" part of the rating.
- **Who tonight's games depend on** asks the what-if tool twice for every listed player, once available and once out. The minutes limits above do not apply, because the forecast already weighs expected minutes.
- **Luck** is #794's hindsight, in its own box and under `hindsight` in `movers.json`.

## Player styles (#892)

`/research/styles` puts every player-season of 500 minutes or more since 2001-02 on one map, and finds who plays alike. **Original** method, **Experimental** result.

- **The map** shows the first two principal components of the eleven style numbers that player types use, computed from the library of past seasons. The same library always gives the same map. Right is bigger, up has the ball
  more. It keeps about 60% of the differences between players.
- **Similarity** is the one of the profile's "most similar seasons": squared distances in the season's standard deviations, plus age, where four years count as one. Dials on "any" do not count. Style numbers say how often a player does something, never how well.
- **How players like this aged** takes the ten closest rated seasons that have a later one, and shows JALEN's rating at the end of each of the next five seasons. Those ratings start in 2016-17. The page counts who still played 500 minutes,
  because the average change of those who did probably looks better than the truth. It is history, not a forecast, and nothing uses it.
- The library holds each season's last team since #892. A library from before then is refused; make it again with the command above.

## Wins above replacement (#889)

**Impact** is a rate: points per 100 possessions. **WAR** is a count: wins above a replacement player. Both WAR numbers use the definition of the trade page (`bil.site.roster`):

- A replacement player has a rating of −1.5 on the model's own scale, the level that #801 gives to minutes nobody on the roster fills. That is −1.3 as shown, half on each side.
- **Wins per point** is about 0.030 for one point in one game, so a point a game is worth about 2.5 wins in 82 games. It is the slope of a win chance near 50%
  and comes with each night's file (`win_per_point`).
- **Gap** is how far the league's average expected minute is above that replacement, per 100 possessions. Each build works it out from the night's ratings and expected minutes; it was 2.7 on December 23, or 2.4 as shown.

| Number | Formula | Where |
| --- | --- | --- |
| **Projected WAR** | (JALEN's shown rating + 1.335) × expected minutes / 48 × expected share of games × 82 × wins per point | Players table, profile, trade page |
| **WAR so far** | (points above average in #794's hindsight impact + gap × possessions / 100) × wins per point | Only in "What actually happened" on the profile, with and without luck |

#794 puts the average possession at zero and JALEN does not, so the second formula measures the replacement from the average; it is the same player in both. Projected WAR counts all 82 games
from today's rating, so it is neither a rest-of-season number nor the season's final total. Its 80% range covers doubt about the rating, not about playing time. Other sites use other replacement levels, so do not compare
their WAR with this one. All players together have about 28 projected WAR a team.

## Player profiles (#797)

The profile has two kinds of numbers and keeps them apart. The rating and its parts look forward. The dark-edged box
**What actually happened** looks back; nothing in it feeds a rating or a forecast.

- **Parts of the rating** (Original). JALEN's box-score prior comes from trees, which have no exact split into skills. `bil.live.explain`
  therefore fits a ridge regression of each day's prior on its box-score inputs, grouped into skills. What the regression misses is the
  line "Not split by skill". It explained 97% of the variance of the offense prior and 94% of the defense prior on
  December 22. **Results with this player on court** is exact: the rating minus the prior. All parts add up to the rating.
  On defense the site joins minutes, scoring, threes and passing into **Role and playing time** (#888). Box scores say little about defense, so the model credits starters' minutes
  and takes back what they earn on offense; apart, the two look like defensive skills. Defense bars are rounded so that they add up to the rating as shown.
- **Skills** are this season's raw rates with a percentile among regular players.
- **Type and similar seasons** (Original). Ten types come from k-means on eleven style numbers of player-seasons since 2015-16. Similar
  seasons go back to 2001-02 and compare style, height and age, never quality. This season's style adds half of last season's possessions.
- **Play types** (#673) are last season's. The source has no dated files for the current season, and the page says so.
- **Whom this player guards** uses the NBA's matchup file in the night's download.
- **What actually happened** is #794's impact on results, its luck part, and per-play credit in points and wins. The nightly
  `attribution` step makes the credit with #796's frozen win-probability numbers. It covers only games with usable play-by-play.

## Teams (#797)

- **Strength** adds up current ratings by minutes in the last 10 games, compared with the average team.
- **Order cost** is how much higher a team's ratings, by minutes, would add up if the same minutes went to its players in order of
  rating, in points per 100 possessions. It uses the ratings from before each game. It is arithmetic on ratings, not points lost: fouls, rest
  and matchups are ignored.
- **Lineups** compare results with the sum of the five ratings. They need 60 possessions on each side.

## Forecasts and the what-if tool (#798)

Each game shows JALEN's margin, win probability, total, team scores, the chance of a 20-point game and of overtime, and ranges from
earlier misses. It names the injury report it used, the cutoff (30 minutes before tip-off) and any team that had not reported. A forecast
written after tip-off, or by a run whose clock was set by hand, says so. **No betting data is read by this page or by the model.**

**What if** changes a player's status or limits minutes, and redoes the forecast in under a millisecond:

1. The nightly `shared` step asks the real Return-EB-v6 code what each player's weight would be under every status.
2. The `whatif` step saves those weights, the ratings and the night's fitted coefficients. It stops the run unless they give back the
   night's own minutes, margins, probabilities and totals within 0.000001.
3. `bil.site.scenario` repeats the arithmetic. The web server imports that one file, so there is no second version of the rules.

`python -m bil.evaluation.m13_whatif_parity` checks changed reports too: it rebuilds everything with the real code after changing three random
players per team in every game, and compares. Results: [m13-whatif.md](research/m13-whatif.md).

Limits: a minute limit is our own addition that no past data has tested; ranges keep their width after a change; player lines below the tool do not
change; teams that have not reported are treated as having nobody listed.

## Fantasy (#799)

`/research/fantasy` ranks players for fantasy leagues. Every number is JALEN's or DARKO+'s; none comes from a fantasy site.

- **Rest of season.** The nightly `outlook` step gives each regular player per-36 rates (DARKO+), minutes when playing, and the share of the
  team's games this player will play. The last two come from small regressions fitted on 2016-17 to 2025-26. Totals are share x games left on
  the team's schedule x minutes x rate. Today's game counts with its own forecast instead, or as nothing for a player listed out. Results against season averages: [m13-outlook.md](research/m13-outlook.md).
- **Today** uses the day's own lines (#792) times the chance of playing. Those have no shot attempts, so FG% and FT% use the rates.
- **Nine categories.** Each stat is measured in standard deviations from the average rostered player (13 per team). FG% and FT% count makes above
  the group's percentage, so volume matters, and turnovers count against. A weight of 0 punts a category. The browser does this arithmetic.
- **Points leagues** multiply stats by weights the reader sets.
- **Today's openings.** For each team with a report and a rotation player out, the what-if arithmetic runs twice, with and without those players.
  Teammates who gain 2 minutes, or 1 point from a bigger role, are listed. The extra minutes count at the player's usual rate. The bigger role is
  #792's confirmed effect of absent teammates on points and assists: the `downstream` step runs the line model again as if nobody were out.

Left out: players under 12 minutes a game, players who have not played this season, and players on no single current roster.

## Sleeper (#927)

`/research/sleeper` is about the current week of one Sleeper Lock-In league: which scores to lock in, a better bench player to start, and free agents to add.

- **Which league.** `sleeper.json` in the live output folder, `{"league": "<id>", "username": "<name>"}`. It is private and never committed or packed for Render. `?league=<id>&username=<name>` opens another league.
- **What is read.** `web/sleeper.py` asks Sleeper for the league, rosters, scores, schedule and injury tags when the page opens, and keeps answers for 30 seconds to an hour. It never writes to Sleeper.
- **Locks.** Sleeper shows locked games only to a member. `SLEEPER_AUTHORIZATION` in the repository's `.env` is sent to sleeper.com alone. Without it the page says that locks are unknown.
- **Lock or wait.** `bil.site.lockin` compares the last score with the value of the games left. Method and test: [lock-in-927.md](research/lock-in-927.md).
- **Pickups.** Every free agent with a projection is tried in the best legal lineup, for each of the five players who cost the season least to drop. "This week" counts games still to come, and "rest of season" an average week with the usual games missed. Between drops within a point of each other the page takes the player with the worse rest of the season.
- **From the edition.** `fantasy.json` has the rates, with offensive rebounds split by the player's own share this season, and `schedule.json` the tip-off times.
- Not known: who is on waivers, and whether Sleeper still lets a slot change after its player has played.

## Player chances (#800)

`/research/props` gives the chance of stats in one game, alone or up to five together, and the range of two or three players' fantasy points together.

- The nightly `props` step simulates each game 5,000 times with #795's simulator and saves every draw, with corrected blocks and fouls. `bil.site.props` counts; the web
  server imports that file.
- One player's stats are counted together, and so are a player and the game's total. Different players are multiplied.
- Every kind of question offered passed the calibration limits: [m13-props.md](research/m13-props.md). Refused: a team win, rebounds + assists, and any leg under 3% or over 97%.
- Fantasy points use DraftKings' published scoring. No betting line, price or payout appears on the page.

## Season outlook (#801)

`/research/season` shows win totals, places, playoff and title chances, the lottery and award races.

- The nightly `playout` step plays the rest of the season and the playoffs 10,000 times from the current rosters. Method, scores on past
  seasons and assumptions about the 2027 lottery: [m13-season.md](research/m13-season.md).
- The build stops if its records disagree with the standings.
- Picks are the team's own, whoever owns them now. Awards show up to six players with at least 0.5%.

## Trades, contracts and rest (#802)

`/research/roster` shows what a trade does to every team in it, now and for five seasons, what a contract is worth, which games cost least to rest a player, and what first-round
picks gave.

- The `playout` step writes `roster.json`: ratings now and one to five years ahead, expected minutes, and the games left. `bil.site.roster` answers questions from it; the web server imports that file.
- Trades are cut to 0.66 of what the model's own ratings and minutes say, so shown ratings are turned back into the model's own first. Tests and assumptions: [m13-values.md](research/m13-values.md).
- **Salaries** come from one pinned file: Spotrac's numbers in the public GitHub repository `gabriel1200/site_Data`, as of November 18, 2026 ([ADR-0113](DECISIONS.md)). Fetch it once with
  `python -m bil.data.contracts_802 <output>`, which writes `<output>/salaries.json`. It is for private use only: never commit or publish it, and leave it out of a public site.
  Players count for the team they are on now. Waived money and paid players missing from the night's list count for the file's team. Later signings, waivers and bonuses are missing.
  A later copy needs a new pin in that module.
- Without that file the page starts from what a player is worth. To use your own, set `BILL_CONTRACTS` to a CSV with `player_id` and one column of dollars per season, such as `2026-27`. Then the page starts from
  them and shows both teams' payrolls against the cap, tax and aprons. Keep that file out of the repository.
- A player's rest plan counts wins only. No gain in health has been measured.

## During the game (#803)

`/research/live` shows forecasts of today's first quarters, first halves and close finishes, and how the win chance moved in every finished game of the season.

- The nightly `replays` step reads each finished game one event at a time, with the forecast from before it. The fit uses only earlier seasons. Tests: [m13-inplay.md](research/m13-inplay.md).
- A game is left out if its play-by-play stops early or does not add up to the final score.
- **To show games as they go, the maintainer runs one command (#940).** Agents never run it (ADR-0051):

  ```sh
  uv run python -m bil.data.live_pbp --live /path/to/live-output --feed FOLDER
  ```

  It asks ESPN's public game summary for each of today's games every 15 seconds (every 21 or so with 15 games on at once), from five minutes before the tip until ten minutes after the end, and writes `<live output>/inplay/`.
  It keeps running until stopped (Ctrl-C) and picks up the next day's games by itself. If ESPN refuses a request it stops asking for ten minutes. `--source nba` reads the
  league's own file instead, which answered 403 to this machine in November and December 2026.
- Another collector can save files in the league's format as `FOLDER/<game id>.json`; then run `bil.live.watch` with the same two options. Each file must be written or touched at every check, because its age shows whether the feed is alive.
- The page says how much a forecast can be trusted. **Live** and **final** are current. Otherwise it keeps the last good forecast and says why:
  - **out of date**: the feed's files or the watcher stopped for a minute, or the page cannot reach the server;
  - **no new play**: files still arrive, but without a play for 5 minutes (7 in a break, 20 at half-time);
  - **paused**: the newest file cannot be read, contradicts itself or is older than one already used.
- `now.json` holds each game's forecast and chart together, so they always agree. `<day>/<game id>.jsonl` logs every changed forecast, including corrections. After a restart the watcher goes on from that log.
- `python -m bil.live.watch --live DIR --score` checks the logged games against the schedule, scores their forecasts by part of the game and reports the delays. Do this before any public release.

## Explore (#890)

`/explore` lets a reader draw, filter and sort the site's numbers, or ask in SQL. Everything runs in the browser; the server only sends files.

- `bil.site.explore` writes seven flat tables: `players`, `skills`, `history`, `play_types`, `matchups`, `hindsight` and `teams`. They repeat what the player and team pages show. No salary and no betting data is in them.
  To add a column, add it there with its meaning: the menus, the SQL tables and the copied text all come from that list.
- **Build** filters and draws in plain JavaScript. **Write SQL** turns the same question into SQL and runs it in DuckDB-WASM, which is served from our own files and loads only when needed (35 MB).
- **SQL is read-only.** A statement must be a single question, runs in a read-only transaction, and stops after 15 seconds or 5,000 rows. File and network access are switched off once the tables are in, and nothing contacts DuckDB's servers. The hindsight notice follows the query plan, so it appears however the SQL names that table.
- **The address holds the whole view**, so a link reproduces its chart, filters and SQL. It opens the newest edition, so the numbers move on.
- **Copy schema for your AI** copies the tables, column meanings, sample rows and rules of the current edition, for use in any assistant. The site calls no language model.
- A text color gets three colors for its most common values and grey for the rest; more could not be told apart. A chart draws at most 3,000 points or 30 bars.

## Evidence cards (#893)

**Save or cite** under the main charts makes a picture that still says where it came from: player scatter, rating by day, parts of the rating, "What actually happened", game forecasts, track record, style map and Explore.

- PNG or SVG, drawn in the browser from what the page shows, with the fonts inside. Nothing is sent anywhere.
- A colored strip says what kind of numbers these are: looking ahead, **hindsight only**, track record, history, playing styles, or model numbers from Explore. The footer has the edition, cutoff, model and code version, the range of the numbers, and whether forecasts were made before tip-off or are replays.
- Invented test data has a red watermark across the picture.
- **Copy citation** gives one line of text. **Copy receipt** gives JSON with the edition's hashes, the page address and the numbers in the chart. The same receipt is in the SVG's `<metadata>`.
- Explore offers no card, as it offers no copy, when a query may put hindsight next to estimates.
- `web/card.js` turns page elements into SVG. It reads boxes, borders and text, not CSS pseudo-elements, gradients or images, so a chart that needs those must draw them as elements.

## For AI assistants (#891)

BILL calls no language model. Readers can hand its numbers to their own:

- **Copy for AI** on profiles, forecasts and the main tables copies Markdown with the edition, the units and whether the numbers look ahead or back. A profile's hindsight comes last, under its own warning.
- **`/llms.txt`** explains the numbers and lists every address. `/api/openapi.json` is the same list for programs. Both are made from `api.py`, so a new address appears by itself; it needs a docstring.
- **`web/mcp_server.py`** offers eight read-only tools over the Model Context Protocol ([setup](../web/README.md#connect-an-ai-assistant-891)). Each calls the function behind a web page, so there is no second copy
  of the arithmetic. A call reads one edition and names it. Missing, broken or outdated site data is an error. Hindsight comes only under `hindsight` in a profile.

What an assistant receives leaves this machine. The trade tool therefore leaves out payrolls, from the salary file ([ADR-0113](DECISIONS.md)) and from `BILL_CONTRACTS` alike, unless `BILL_SHARE_PAYROLLS=1` is set.

`files.json` in each edition lists the SHA-256 of every file, and `edition.json` has the SHA-256 of that list. The web server and the tools refuse an edition or a file that does not match.

## Track Record

A forecast is **saved before tip-off** if a live run that used the real clock wrote it before the game started. The last such
forecast of a game counts. For other games the page uses the forecast the nightly build makes for past games from information dated
before each game (#864). The page always says how many of each it shows, and scores the saved ones separately.

- Only games before the edition's day are scored. Their margins must match in two sources, or the build stops.
- **Simple Elo** is FiveThirtyEight's published recipe, not tuned here: 20 points a game with the margin multiplier, 100 for home court,
  and a quarter of the way back to 1505 between seasons. It uses regular seasons from 2012-13.
- **Home edge** gives every home team the average margin and win rate of the three seasons before.

### Rolling windows (#899)

A picker shows the scores and the game list for the last 7 days, the last 30 days or the season. The days count back from the last scored game.
All rows of a window cover the same games: JALEN, BIL-Joint, Simple Elo, Home edge and the closing line. Games without a line are left out for everyone, and the page says how many.
The closing line needs 20 games in a window, and is left out where the window differs from another published one in fewer than 10 games, because subtracting the two would tell about those few. If the market file is from another edition, the page shows the other rows without it. BIL-Joint uses its own saved forecast wherever JALEN has one; if that is missing, BIL-Joint has no row.

### Against the betting market (#895)

The page also scores JALEN and the closing line on the same finished games: margin error, log loss, Brier score, winners picked and calibration.
The difference in margin error has a 95% range from resampling whole days.

- `bil.evaluation.track_market` looks up DraftKings lines in the public `llimllib/nba_data` export, after the games, and writes only totals to `<live output>/benchmarks/market.json`. The files it keeps are in `benchmarks/market-eval-lines/`, a name that `tests/test_market_eval_lineage.py` guards.
  The site build reads that file and never sees a line. No page shows the line of one game.
- It needs 50 games with a line, and hides calibration groups under 10 games.
- The closing line can use news up to tip-off, while JALEN stops 30 minutes before.
- Rules: [ADR-0084 and ADR-0114](DECISIONS.md).

## Player ratings compared (#895)

`/research/ratings` puts JALEN's player ratings into the table of [Hoop Impact Bench](https://hoopimpactbench.org/) (HIB, LUMA Basketball Research; data CC BY 4.0).
HIB weights each player's rating by the minutes really played, so it tests ratings and not forecasts.

- `bil.site.impact_bench` downloads HIB's result files, and scores JALEN's rating of each morning with HIB's rules, games and minutes. A second board uses the ratings from before opening night.
- Every time, it first scores one of HIB's own reference ratings the same way. If the result differs from the published one, JALEN's row is left out and the page says why.
- JALEN's row is **scored here and is not an official HIB submission**. HIB saved most other ratings on the day; JALEN's were computed later, each from earlier games only.
- **Margin error, game by game (#899).** HIB's `daily_games.csv` has each rating's expected margin in each game. The page shows their RMSE for the same three windows, with JALEN fitted the same way: a line through all games of the season. The code must first give HIB's own column for last season's RAPM to within a hundredth of a point, or the table is left out.
  The italic rows, BILL's forecast from 30 minutes before tip-off and the closing line, use pregame information only. The ratings use the minutes really played and a scale fitted to the results, so the two kinds of rows are not one race. A game that any row lacks is left out for all.
- These results never feed back into the model. EPM and the others appear only as HIB's published scores; none of their player ratings is read.

Both comparisons are refreshed before each site build of the nightly job. If one fails, the page keeps the last one and `live.log` has the reason. By hand:

```sh
uv run python -m bil.site.impact_bench --live /path/to/live-output
uv run python -m bil.evaluation.track_market --live /path/to/live-output
```
