# The daily EPM replica (#1047)

**The replica agrees with EPM's total rating at r 0.993 on 2026–27, a season that taught it nothing, and is typically 0.36 points per 100 away. [Its first version](../agent-runs/2026-12-30-m15-epm-daily-replica.md) had 0.991 and 0.40, the [one before](m15-epm-fidelity.md) 0.972 and 0.71.** It is not an exact copy: 90% of ratings of players with 15 or more minutes are within half a point, 1.0% are more than a point away and the largest miss of any player is 2.4. D&T's coefficients and tracking inputs are not public. We cannot say how much closer one could get.

Evidence: **Experimental**, retrospective. Likeness to the exports was the goal; game forecasts were not tested. Nothing is adopted. EPM values are from [Dunks & Threes](https://dunksandthrees.com), private exports, non-commercial, aggregates only. No market data was read, and no margin of 2024–26 was scored.

**What the exports were used for ([ADR-0149](../DECISIONS.md)).** The exports of 2019–20 to 2025–26 are labels: they fit the weights of the 15 skills and of the prior, and chose inputs and settings. Every rating is then made from our own data alone, for any date.

## How it works

| Step | What it does | Evidence |
|---|---|---|
| 1. Skills | Fifteen projections from twelve memories each, with the opponents, venues and playoffs behind the record, plus age, size, draft, experience, minutes, tonight's venue and opponent. Points and true shooting are then read off the other skills | Documented idea, fitted weights |
| 2. Prior | A listed part (45 inputs on offense, 52 on defense) and a wide part of about 1,000 under a penalty: skills bent and multiplied, every play-by-play, tracking, hustle and box count at three memories, and the skills of opponents, teammates and matchup partners | Documented idea; the inputs are ours |
| 3. Possession regression | One solve per date over this season and the eight before. Offense learns from points, defense from points with shooting luck removed. Half-life 190 days; a summer counts 66 days less | Documented idea, inferred settings |

Opponents' and teammates' strength comes from the replica's own ratings, in three rounds. Without it the total miss is 0.41 instead of 0.35 on 2019–26. The third round no longer adds anything.

## Agreement

Weighted by EPM's minutes, all listed players on every date from October 22, 2019 to December 27, 2026. "Miss" is the root mean square difference in points per 100, "SD" the same without the common level.

| | Offense r | Defense r | Total r | Miss | SD |
|---|---|---|---|---|---|
| **2026–27, not used in any fit** (69 dates) | 0.995 | 0.979 | **0.993** | 0.36 | 0.36 |
| Its rookies | | | 0.93 (unweighted) | 0.56 | |
| 2019–26, player left out of the prior's fit | 0.994 | 0.982 | 0.993 | 0.35 | 0.35 |
| First version, 2026–27 | 0.993 | 0.977 | 0.991 | 0.41 | 0.40 |
| Previous replica, 14 dates of 2026–27 | | | 0.972 | | 0.71 |

- On the last date with complete games, 28 of our top 30 are EPM's top 30.
- **Seasons** range from 0.30 (2023–24) to 0.38 (2025–26).
- **Skills on 2026–27:** r 0.995 or more for shot volumes, 3P%, rebounds, assists, points and blocks; 0.98 to 0.99 for 2P%, TS%, usage, FT%, turnovers and steals.
- **"Left out" covers the prior only.** The skill weights, the ratings of opponents and the input lists saw all players of 2019–26. 2026–27 is the clean number, with the exception below.

**Changes** of a player's rating between listings, 2026–27, unweighted r. [The review of the daily exports](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1047) named this as the harder test; the old replica was at .77 for one listing and .87 for ten, on game listings only, so the comparison is rough.

| Listings apart | Offense | Defense | Total |
|---|---|---|---|
| 1 | 0.86 | 0.84 | 0.85 |
| 5 | 0.91 | 0.88 | 0.89 |
| 10 | 0.93 | 0.90 | 0.91 |
| 20 | 0.95 | 0.91 | 0.93 |

## What the second version changed

On 2019–26, players left out of the prior's fit, the total miss of the last round went from 0.39 to 0.35.

- **Better skills.** The largest lever: with EPM's own displayed skills in place of ours, an earlier trial of the prior would have missed by 0.32. True shooting built from its pieces went from r 0.976 to 0.991. A robust fit keeps a few players back from years away from bending the weights.
- **All counts instead of a chosen list.** A penalty over everything did as well as any selection of inputs, and trees did worse.
- **Not better everywhere.** Changes are hardly closer than before: defense over one listing fell from 0.86 to 0.84. Defense of players under 500 possessions misses by 0.35 instead of 0.32, and the last top 30 shares 28 names instead of 29.
- **2026–27 was scored twice.** The first time it gave 0.356 (SD). The penalties were then tuned again on 2019–26 alone, which improved those seasons from 0.355 to 0.349 and left 2026–27 at 0.358. We kept them, since the choice belongs to the older seasons.

## What the daily exports showed

1. **EPM is not rerun on days without games.** Thanksgiving, December 24, the All-Star break and idle playoff days repeat the values of the last game day. Following that rule raised the agreement of one-day changes on 2026–27 from .77 to .84. On 190 of 191 such dates every rating is identical to the last game day's; November 3, 2026 is the exception.
2. **Displayed skills wait for the team's next game.** On other days 90% or more do not move at all, while the ratings move a little as the regression is solved again.
3. **Defense opens each season about 0.2 points higher** than our inputs explain, in all eight seasons, and drifts back within two months. One term with a 25-day half-life covers it. We do not know its cause.
4. **Tonight's venue moves the ratings of players with little history.** From away to home, offense rises by 0.19 for players under 200 possessions and by 0.01 for veterans. The replica gives 0.16 and 0.01.

## Defects found on the way

The figures in this section are the first version's, except in its last point.

- **Career flags.** Rookie and second-year flags were read from each player's latest season. Found by the review; fixed.
- **This season's files count differently.** Matchup data held 1.10 shots per shot of the box score until 2025–26 and 0.98 since; free throws went from 0.75 to 0.97 and shots faced at the rim from about 1.03 to 0.87. All are now scaled to the box score with one factor per season, taken from the full season (so this season's factor uses games up to December 26). The scaling uses no EPM value, but we looked for the cause after seeing the misses of 2026–27. The run calendar and the opening term were also found with that season in view, though both rest on all eight. So 2026–27 taught no weight, yet it is not a blind test. The total miss on 2026–27 was 0.400 before these repairs and 0.406 after: defense improved from 0.304 to 0.281, offense went from 0.283 to 0.297. We kept the repairs because they are right, not because the total improved.

- **Tracking of this season** did not reach the wide part at first, and the league's rate was subtracted twice there. The review found both before 2026–27 was scored. Loose balls (0.73 of the usual), rim shots defended (0.81) and secondary assists (1.19) also changed their units; every tracking and hustle count now has one league rate for all seasons. As above, this season's factor uses all its games to December 26 and no EPM value.

## What is left

- **A slow offset per player.** In the first version the gap of a player in one season correlates at about 0.5 with the next, which points to inputs we do not have or weigh differently.
- **Low-minute players.** Their offense has an offset of its own each season, from −0.2 to +0.4 in the first version. Draft, height, age and skills of the 2026 class are complete and agree with EPM.
- **Missing games.** About 40 play-in games and cup finals are not in our possession data. Teams in them are about 0.02 to 0.06 further off for the rest of that spring. Games after December 26, 2026 were not built yet, so the last three export dates are not rated.
- **Playoff opponents** are read from the schedule as played. Before a series ends the next opponent was not always known.
- **Seven seasons of labels may have been recomputed** by D&T with a later version of EPM. The exports do not say.

## Run it

```sh
python scripts/m15_epm_daily_inputs.py {plays,pairs,days,counts} SOURCES OUT
python scripts/m15_epm_daily.py {exports,sums,skills} SOURCES OUT
python scripts/m15_epm_daily.py round SOURCES OUT --number 0   # then 1 and 2
python scripts/m15_epm_daily.py {daily,score} SOURCES OUT
```

About fifteen minutes in all. `SOURCES` is a private JSON file of input paths, described in the first script. Weights and ratings stay in `OUT`, which is private.
