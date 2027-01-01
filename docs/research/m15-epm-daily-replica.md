# The daily EPM replica (#1047)

**The replica agrees with EPM's total rating at r 0.994 on 2026–27, a season whose ratings taught it nothing, and is typically 0.33 points per 100 away (0.34 in the [third version](../agent-runs/2026-12-31-m15-epm-daily-replica-3.md), 0.36 in the [second](../agent-runs/2026-12-30-m15-epm-daily-replica-2.md), 0.40 in the [first](../agent-runs/2026-12-30-m15-epm-daily-replica.md), 0.71 in the [replica before](m15-epm-fidelity.md)).** It is not an exact copy: 91% of ratings of players with 15 or more minutes are within half a point, 0.7% are more than a point away and the largest miss of any player is 2.0. This fourth version learned from the oldest exports how EPM's possession regression counts. That step now seems to be nearly the same as EPM's. What is left is mostly in the prior, whose coefficients and tracking inputs D&T does not publish. We cannot say how much closer one could get.

Evidence: **Experimental**, retrospective. Likeness to the exports was the goal; game forecasts were not tested. Nothing is adopted. EPM values are from [Dunks & Threes](https://dunksandthrees.com), private exports, non-commercial, aggregates only. No market data was read, and no margin of 2024–26 was scored.

**What the exports were used for ([ADR-0149](../DECISIONS.md)).** The exports of 2017–18 to 2025–26 are labels: they fit the weights of the 15 skills and of the prior, and chose inputs and settings. Those of 1997–98 to 2005–06 teach no weight, but they led to the rules of the possession regression below. Every rating is then made from our own data, for any date, with two things read from the exports: which team lists a player that day, and, for the level of offense in 2026–27, the league averages of the two seasons before.

## How it works

| Step | What it does | Evidence |
|---|---|---|
| 1. Skills | Fifteen projections from twelve memories each, with the opponents, venues and playoffs behind the record, plus age, size, draft, experience, minutes, tonight's venue and opponent. Points and true shooting are then read off the other skills | Documented idea, fitted weights |
| 2. Prior | One set of weights for all seasons plus a small change for each season that teaches. A listed part (45 inputs on offense, 52 on defense) and a wide part of about 1,000 under a penalty: skills bent and multiplied, every play-by-play, tracking, hustle and box count at three memories, and the skills of opponents, teammates and matchup partners | Documented idea; the inputs are ours |
| 3. Possession regression | One solve per date over this season and the eight before. Offense learns from points, defense from points with shooting luck removed. A possession belongs to the five on the floor when it was decided. The penalty is a share of all possessions in the fit. Half-life 220 days | Documented idea, inferred rules and settings |

Opponents' and teammates' strength comes from the replica's own ratings, in two rounds. Without it the total miss is 0.38 instead of 0.30 on 2017–26. In the third version, EPM's own ratings in their place gave the same miss as ours, so nothing was left to gain there.

## Agreement

Weighted by EPM's minutes, all listed players on every date from October 17, 2017 to December 30, 2026. "Miss" is the root mean square difference in points per 100, "SD" the same without the common level.

| | Offense r | Defense r | Total r | Miss | SD |
|---|---|---|---|---|---|
| **2026–27, no rating of it used in any fit** (72 dates) | 0.996 | 0.981 | **0.994** | 0.34 | 0.33 |
| Its rookies | | | 0.947 (unweighted) | 0.48 | |
| 2017–26, player left out of the prior's fit | 0.996 | 0.984 | 0.994 | 0.31 | 0.31 |
| Third version, 2026–27 (72 dates) | 0.996 | 0.980 | 0.994 | 0.35 | 0.34 |
| Second version, 2026–27 (69 dates) | 0.995 | 0.979 | 0.993 | 0.36 | 0.36 |
| First version, 2026–27 | 0.993 | 0.977 | 0.991 | 0.41 | 0.40 |
| Oldest replica, 14 dates of 2026–27 | | | 0.972 | | 0.71 |

- On the last date, 28 of our top 30 are EPM's top 30.
- **Seasons** range from 0.27 (2023–24) to 0.37 (2017–18). Those with taught seasons on both sides are closest.
- **Skills on 2026–27:** r 0.995 or more for shot volumes, 3P%, rebounds, assists, points and blocks; 0.98 to 0.99 for 2P%, TS%, usage, FT%, turnovers and steals.
- **"Left out" covers the prior only.** The skill weights, the ratings of opponents and the input lists saw all players of 2017–26. 2026–27 is the clean number, with the exceptions below.
- **2026–27 has been scored five times:** twice for the second version, twice for the third, once for the numbers here. No choice was made on it.

**Changes** of a player's rating between listings, 2026–27, unweighted r, with the third version in brackets.

| Listings apart | Offense | Defense | Total |
|---|---|---|---|
| 1 | 0.93 (0.92) | 0.87 (0.87) | 0.92 (0.91) |
| 5 | 0.95 (0.95) | 0.90 (0.89) | 0.94 (0.93) |
| 10 | 0.96 (0.96) | 0.91 (0.91) | 0.94 (0.94) |
| 20 | 0.97 (0.97) | 0.92 (0.91) | 0.95 (0.95) |

## What the fourth version changed

The exports now reach back to 1997–98. Before tracking, EPM's prior had fewer inputs, so its possession regression shows more clearly. We compared how ratings moved from one listing to the next with what had happened in the games between. Each rule below was found or confirmed on 1997–2006 and then checked on 2017–26. Together they cut the miss of players left out from 0.321 to 0.304 in the last round (offense 0.229 to 0.216, defense 0.234 to 0.224).

- **A possession belongs to the five who decided it,** not to all who shared it. For free throws that is the five at the foul. Separately from EPM, this makes our plus-minus match the official one exactly in 62–69% of player-games instead of 27%.
- **The penalty grows with the number of possessions in the fit.** A fixed one reacted too much early in a season and too little late, in both eras.
- **Time fades evenly,** with a half-life of 220 days and no special summer.
- **No term for the margin late in a game.** Home court, the margin and the playoffs remain.
- **And-ones.** Through 2004–05 EPM counts a basket and its free throw as two possessions. In 2005–06 it does not. Since 2017–18 it does so only when somebody is substituted in between. We assume that rule for 2006–07 to 2016–17, untested.
- **Found right as they were:** offense on actual points, defense on points without shooting luck, and the size of the luck adjustment.
- **Tried without gain:** finer kinds of plays, quarters, substitution timing, starters, other memories. A finer grid of memories for the skills gained about 1% and was left out.

## What the third version changed

- **Two more seasons teach,** 2017–18 and 2018–19, and each season has small weights of its own. That was the largest step on earlier seasons: 0.34 to 0.32 for players left out. 2026–27 cannot have such weights, so it gains less.
- **Play-in games and cup finals.** 66 missing games are in, and about 730 games whose lineups did not add up to the official plus-minus were built again from another feed.
- **Changes teach too.** The fits see what moves from one listing to the next, not only levels. With the better skills below, this brought changes closer.
- **Players without a contract stand still.** The skills of players who are waived or whose ten days ran out stop moving in EPM. The public contract ledger explains 99% of them, and they were half of the squared miss of 2P% beyond a player's own record.
- **Tonight's venue and opponent count less the more a player has played,** in every skill, and team strength now comes from one solve of all teams per date.
- **The level of a new season.** EPM's league average of offense follows much the same path each year. A season without weights of its own is moved three quarters of the way to the path of the last two. Tested on 2020–26, each season from the ones before, this cut the offense miss from 0.31 to 0.28. Defense gained nothing and is left alone.
- **Tried without gain:** college and G League records, longer or other memories, player-based team ratings, a possession regression at another weight, and weights that lean toward recent seasons for a season not yet seen.

## What the second version changed

On 2019–26, players left out of the prior's fit, the total miss of the last round went from 0.39 to 0.35.

- **Better skills.** The largest lever: with EPM's own displayed skills in place of ours, an earlier trial of the prior would have missed by 0.32. True shooting built from its pieces went from r 0.976 to 0.991. A robust fit keeps a few players back from years away from bending the weights.
- **All counts instead of a chosen list.** A penalty over everything did as well as any selection of inputs, and trees did worse.
- **Not better everywhere.** Changes are hardly closer than before: defense over one listing fell from 0.86 to 0.84. Defense of players under 500 possessions misses by 0.35 instead of 0.32, and the last top 30 shares 28 names instead of 29.
- **2026–27 was scored twice then.** The first time it gave 0.356 (SD). The penalties were then tuned again on 2019–26 alone, which improved those seasons from 0.355 to 0.349 and left 2026–27 at 0.358. We kept them, since the choice belongs to the older seasons.

## What the daily exports showed

1. **EPM is not rerun on days without games.** Thanksgiving, December 24, the All-Star break and idle playoff days repeat the values of the last game day. Following that rule raised the agreement of one-day changes on 2026–27 from .77 to .84. On 190 of 191 such dates every rating is identical to the last game day's; November 3, 2026 is the exception.
2. **Displayed skills wait for the team's next game.** On other days 90% or more do not move at all, while the ratings move a little as the regression is solved again. They also seem to hold what the next opponent did up to that game, which is after the date shown. We do not copy that: our ratings read no game after their date.
3. **Defense opens each season about 0.2 points higher** than our inputs explain, in all eight seasons, and drifts back within two months. One term with a 25-day half-life covers it. We do not know its cause.
4. **Tonight's venue moves the ratings of players with little history.** From away to home, offense rises by 0.19 for players under 200 possessions and by 0.01 for veterans. The replica gives 0.16 and 0.01.

## Defects found on the way

The figures in this section are the first version's, except in its last point.

- **Career flags.** Rookie and second-year flags were read from each player's latest season. Found by the review; fixed.
- **This season's files count differently.** Matchup data held 1.10 shots per shot of the box score until 2025–26 and 0.98 since; free throws went from 0.75 to 0.97 and shots faced at the rim from about 1.03 to 0.87. All are now scaled to the box score with one factor per season, taken from the full season (so this season's factor uses games up to December 26). The scaling uses no EPM value, but we looked for the cause after seeing the misses of 2026–27. The run calendar and the opening term were also found with that season in view, though both rest on all eight. So 2026–27 taught no weight, yet it is not a blind test. The total miss on 2026–27 was 0.400 before these repairs and 0.406 after: defense improved from 0.304 to 0.281, offense went from 0.283 to 0.297. We kept the repairs because they are right, not because the total improved.

- **Tracking of this season** did not reach the wide part at first, and the league's rate was subtracted twice there. The review found both before 2026–27 was scored. Loose balls (0.73 of the usual), rim shots defended (0.81) and secondary assists (1.19) also changed their units; every tracking and hustle count now has one league rate for all seasons. As above, this season's factor uses all its games to December 26 and no EPM value.

- **Games after the date.** An earlier build of the third version rated idle teams with what their next opponent did until they met. The review found it; it is removed, at a cost of 0.001.
- **Matchups counted twice.** 13 games of this season came from two files. Found by the review and removed before the final build.

## What is left

- **A slow offset per player.** In the first version the gap of a player in one season correlates at about 0.5 with the next, which points to inputs we do not have or weigh differently.
- **Low-minute players.** Their offense has an offset of its own each season, from −0.2 to +0.4 in the first version. Draft, height, age and skills of the 2026 class are complete and agree with EPM.
- **Playoff opponents** are read from the schedule as played. Before a series ends the next opponent was not always known.
- **Defense drifts.** Its weights differ from season to season, mostly those of the listed inputs, and we do not know why. A new season cannot learn its own.
- **Fringe players** can be far off: 408 of 1.15 million ratings of 2017–26 miss by more than 2 points.
- **The prior.** What EPM's moves leave unexplained points to inputs beyond its displayed skills: the quality of opponents, points on the court, the offense of teammates, rim shots allowed and guarded. We hold versions of all of these in the wide part. We do not know EPM's own.
- **Seasons before 2017–18 teach no weights.** Their exports arrived on December 31, 2026 and were tried from 2011–12 on. Scored on players left out of four later seasons (2020–21, 2022–23, 2024–25, 2025–26), with each fold's level removed, the total miss rose from 0.35 to 0.37 when 2013–14 to 2016–17 taught too: offense stayed the same, defense went from 0.24 to 0.28. A smaller weight for them only shrank the harm. From 2011–12 on, all 15 skills got worse on 2020–26, from 1% to 23%. Matchups start in 2017–18, hustle in 2016–17 and tracking in 2013–14, which may be why.
- **Nine seasons of labels may have been recomputed** by D&T with a later version of EPM. The exports do not say.

## Run it

```sh
python scripts/m15_epm_daily_extra.py {possessions,rows} SOURCES EXTRA   # once: missing games
python scripts/m15_epm_daily_inputs.py {plays,pairs,counts,days} SOURCES OUT
python scripts/m15_epm_daily.py {exports,sums} SOURCES OUT
python scripts/m15_epm_daily.py {skills,round} SOURCES OUT --number 0   # then both with 1
python scripts/m15_epm_daily.py daily SOURCES OUT --number 1
python scripts/m15_epm_daily.py score SOURCES OUT   # --unseen shows 2026–27
```

About twenty minutes in all. The first script writes a new list of sources to use from then on. `SOURCES` is a private JSON file of input paths, described in the first script. Weights and ratings stay in `OUT`, which is private.
