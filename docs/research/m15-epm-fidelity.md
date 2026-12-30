# The EPM replica, refitted for likeness (#1047)

**The replica follows EPM closely at every date we hold.** Over all 36 export files its total rating agrees with EPM's at r 0.974, typically 0.67 points per 100 apart. On five dates of 2022–23 outside the current search it is 0.978; the [frozen replica](m15-epm-replica.md) had 0.909 there. Its forecasts of 465 games of 2026–27 agree with EPM's published ones at r 0.978, typically 1.47 points apart. It is not an exact copy: defense and this season's spread are not fully matched.

Evidence: **Experimental**, retrospective. Likeness was the goal here, not accuracy, and nothing is adopted. EPM values are from [Dunks & Threes](https://dunksandthrees.com), private exports, non-commercial, aggregates only.

**What EPM's values were used for ([ADR-0148](../DECISIONS.md)).** The SPM's weights are fitted on our own possessions of 2003–04 to 2022–23, the seasons EPM documents, and the game weights on our own margins of 2021–24. EPM's values calibrated the rest: each box skill's memory and pull, the level and slope of what it is pulled to, the same for minutes a game, which stats count on which side, label windows, ridges, the RAPM's settings, a multiplier on each side's prior, how much more a prior counts for players with many minutes, an offset for new players, how expected minutes are mixed for the games, and how much a point of the opponent's shift counts beside a point of rating. The offset for new players is added after the SPM's fit and fades as possessions add up. On offense it now differs between 2023–24 and 2026–27. So that part of the prior does not come from our possessions. No market data was read, and no margin of 2024–26.

## The first four weeks of 2026–27

Games before November 17 were the weakest part: 1.79 points from EPM, later ones 1.29. Three changes bring them to **1.73**, and later ones to **1.23**.

| Miss against EPM's margin | First four weeks (205 games) | Later (260) | All 465 |
|---|---|---|---|
| Before | 1.79 | 1.29 | 1.53 |
| Listed minutes count fully on opening day | 1.76 | 1.30 | 1.52 |
| and the opponent's shift counts half a point of rating | 1.74 | 1.24 | 1.48 |
| and newcomers start as this season's files suggest | **1.73** | **1.23** | **1.47** |

1. **Minutes.** Our T−30 model knows little about a new season. The minutes EPM would list for a player, as we rebuild them, now count fully in a team's first game and fall to half within a few games. The first week goes from 2.22 to 2.11.
2. **The opponent.** Our own margins of 2021–24 give the shift for tonight's opponent about a third of a rating point's weight, but know it poorly. EPM's margins point to about half, early and late in the season. With half, held-out seasons of our own margins are fitted as well as before (13.294 against 13.292), so we fixed that share. The common weight still comes from our margins.
3. **Newcomers.** The gap for new players has opposite signs in the two seasons with many files: our offense was too low for them in 2023–24 and too high in 2026–27. One shared offset missed both. Players who had no part in the choice get closer in both: offense miss 0.492 to 0.480, and 0.486 to 0.476.

The forecasts of 2024–26 were not used to choose any of this, and they get closer too: 1.97 to 1.92, and 1.71 to 1.62.

**Accuracy did not improve.** The margin RMSE of 2026–27 is 14.08; it was 14.06 before these changes and 14.08 in the version before that. EPM has 13.86. Differences of 0.02 on 465 games mean nothing.

**Our ratings contribute materially to what is left early.** An earlier version of this report said that most of the early gap stays even with EPM's own ratings. That test understated their part: EPM's file of October 20 covers only 103 players, so most games of the first week silently kept our ratings. Now those 43 games take the file of October 26, which is from after them, so this is a diagnosis and not a forecast. With weights fitted to EPM's margins of all other weeks:

| | Miss, first four weeks | Miss, later | Spread, first four weeks | Spread, later |
|---|---|---|---|---|
| Our ratings | 1.65 | 1.29 | 0.89 | 0.97 |
| EPM's offense, our defense | 1.57 | 1.19 | 0.89 | 0.95 |
| Our offense, EPM's defense | **1.35** | 1.16 | 0.93 | 1.00 |
| EPM's ratings | 1.39 | **1.06** | 0.93 | 0.97 |

"Spread" is that of the margins over EPM's, with the replica's own game weights. EPM's ratings close about 30% of the squared gap in both parts of the season. **Early, most of that comes from the defense.** The test does not say how the rest divides between ratings a few days old, minutes and the game model.

**Our early margins are too narrow (0.89), and a gentler summer does not mend that.** The RAPM's memory of 300 days runs through the summer, and a break of about 130 days takes a quarter of last season's weight. If EPM forgot less in summer, our October ratings would be too narrow. We gave the RAPM one memory in season and let the summer count only a share of its days:

| Memory in season, share of the summer | Early spread | Early miss | Miss, all games |
|---|---|---|---|
| 300 days, all of it (the replica) | 0.889 | 1.73 | 1.47 |
| 300 days, half | 0.896 | 1.71 | 1.47 |
| 200 days, a quarter (nearest to EPM's offense) | 0.890 | 1.70 | 1.46 |

- The spread hardly moves. Our offense is not narrower early than later either: 0.96 of EPM's in both parts of 2026–27. Defense is 0.92 early and 0.93 later.
- Of ten pairs, the replica's own, 200 days with a quarter of the summer and 250 days with half fit EPM's ratings equally well (offense miss 0.484 for the choosers, defense 0.391 to 0.393). A longer memory of 400 or 500 days is worse on both sides. So EPM may forget less in summer, but its files cannot tell a slow steady memory from a faster one that pauses. We kept the replica as it is.
- Putting in EPM's defense restores about 0.04 of the missing 0.11 in early spread. About 0.07 remains with both of EPM's ratings. We cannot separate the age and coverage of its files, minutes and differences in the game model.
- This was a test of sensitivity, not of refitted models. Only the ratings of 2026–27 were made anew for the games; the game weights and the RAPM's pulls stayed those of the replica. Only the second row changes the summer alone.

## EPM's exported 2P% contains the next game

An outside review noticed that players who sit out still get new skills when their team plays, all moving together. Much of that is **the next game**. We took out each player's own level in a season and each file's, and asked how much of the rest goes with the opponent (what teams made and scored against it so far) and the venue:

| Share explained by | Team's next game | of which opponent alone | venue alone | The game after it | The last game |
|---|---|---|---|---|---|
| 2P%, 2026–27 | **19%** | 15% | 4% | 0.5% | 0.2% |
| 2P%, earlier files | **15%** | 13% | 2% | 0.3% | 0.4% |
| TS%, 2026–27 | **10%** | 8% | 2% | 0.3% | 0.1% |
| TS%, earlier files | **8%** | 7% | 1% | 0.1% | 0.3% |

3P%, free-throw %, usage, turnovers and steals show nothing of the kind (0.5% or less). Of the ratings only offense in 2026–27 shows a trace (1%).

**Players who sat out.** On the seven pairs of files a day apart, the change of the next game explains 52% of how their 2P% moved overnight (589 changes, 98 teams' days). Teammates' moves correlate at 0.74, and at 0.34 once the next game is taken out. So it is a large part of what they share, not all of it.

This is strong evidence that the exported 2P% and TS% contain the opponent and venue of the next game, which agrees with what D&T writes about projections for a game. It does not rule out something else that a team shares. **Inferred.** In October and after breaks a player's team was taken from his next game, which is only known later. Adding our own opponent shift to our ratings moves them away from EPM's published ones, so it stays in the game layer.

## What was wrong before

An earlier version of this report said the replica was near the best agreement our inputs allow. That was wrong. Two notes from an outside review led to these changes:

1. **This season's newcomers had no size, position or draft pick in the replica's inputs.** The player index ends with the 2025 class, so newer players counted as undrafted and average-sized. EPM's numbers for newcomers follow size and pick closely. We had the data in another file; the replica did not read it. We supplied it for 76 players in the 2026–27 rows, 66 of whom have played. Draft picks and combine measurements are from before the season. Height and position come from a roster of December 28 applied to the whole season, and we have not checked that every listing was the same in October. On December 15, 2026 the rookies with 12 or more minutes then agreed at r 0.87 instead of 0.81; it is 0.89 now.
2. **The ratings now know how new a player is:** draft pick, seasons in the league and possessions so far. Players with little exposure had been rated about 0.35 too high on offense this season.
3. **Games now use minutes closer to EPM's.** Our T−30 model lets many doubtful players cost the stars minutes, above all on opening night. In the game the review named, Oklahoma City at San Antonio, our distance from EPM shrank by about a third. Two things changed. The minutes if a player plays became half our model's and half those EPM would list for him, rebuilt from our own data (r 0.98 with its listed minutes); the start of a season differs since, see above. And a team's excess over 240 comes from the end of the bench. We did not separate the two effects here.

The structure is now also chosen on this season's files, by a fixed half of the players. The other half shows whether it transfers.

## Ratings

Agreement weighted by EPM's minutes. "Spread" is ours over EPM's. "Miss" is the standard deviation of the differences, in points per 100. The replica's level is not EPM's: its totals are 1.5 points higher on average. A common difference in level cancels when both teams' minutes add up to the same.

**Players excluded from this round's structural search.** Earlier versions and exploratory comparisons had already exposed both halves. This split checks transfer across players within the observed files; it is not an untouched validation set.

| Files | Offense r | Defense r | Total r | Total spread | Total miss |
|---|---|---|---|---|---|
| 11 dates, October 2023 to April 2024 | 0.980 | 0.954 | **0.979** | 0.97 | 0.60 |
| 14 dates of 2026–27 | 0.978 | 0.944 | **0.970** | 0.95 | 0.70 |

**All players:**

| Files | Total r, before | Total r, now | Total spread | Miss, before | Miss, now |
|---|---|---|---|---|---|
| 11 dates, October 2023 to April 2024 | 0.977 | 0.978 | 0.97 | 0.62 | 0.61 |
| 5 dates, 2022–23 | 0.977 | 0.978 | 0.98 | 0.62 | 0.61 |
| 4 season ends and starts, 2023–24 | 0.979 | 0.979 | 0.95 | 0.62 | 0.63 |
| June 2025 and June 2026 | 0.970 | 0.967 | 0.87 | 0.85 | 0.89 |
| 14 dates of 2026–27 | 0.973 | 0.972 | 0.94 | 0.71 | 0.71 |
| All 36 | 0.974 | 0.974 | 0.95 | 0.68 | 0.67 |

- The ratings hardly moved this time. June 2025 and June 2026, which take the offset of 2023–24, got slightly worse.
- "Before" is the version merged on December 30 (#1053). The first and fifth row include the players who set the structure. The other files are outside the current search, but their agreement was seen between versions. They are not a clean test, and nothing we hold still is.
- The basketball outcomes of 2022–23 are in the SPM's training seasons.

By group, December 15, 2026, players with 12 or more minutes, not weighted:

| | Players | Total r |
|---|---|---|
| 33 and older | 36 | 0.980 |
| Under 33, third season or later | 270 | 0.971 |
| Second season | 42 | 0.968 |
| Rookies | 31 | 0.887 |

## Games of 2026–27

Correlation with EPM's published margin, the standard deviation of the difference, and the error on real margins (465 games).

| | r with EPM | Miss | Margin RMSE |
|---|---|---|---|
| EPM | | | 13.86 |
| **Replica** | **0.978** | **1.47** | 14.08 |
| Replica, minutes as our T−30 model gives them, opponent weighted freely | 0.975 | 1.56 | |
| Replica of the version before | 0.976 | 1.53 | 14.06 |
| Replica two versions before | 0.972 | 1.61 | 14.08 |
| Replica without the game layer | 0.969 | 1.74 | 14.05 |
| JALEN | 0.956 | 2.02 | 14.21 |
| APEX | 0.956 | 2.11 | 14.17 |

- From November 20 onward (239 games) the replica is 1.23 points from EPM, before that 1.69.
- **EPM's own ratings, put through our minutes and our layer, narrow the gap to 1.17 points** (r 0.985) on 427 games. This implicates the ratings, but does not isolate their contribution from refitting, sample differences or minutes. The first week uses a file with 103 players, see above. Those four weights were fitted to EPM's forecasts as a diagnosis and are not kept.
- The form of the layer and the mix of minutes were picked with these games in view. The weights were not.
- 465 games say little about accuracy. The replica's lead over APEX and JALEN has not been tested, and EPM is still ahead.

## Games of 2024–26

EPM also published forecasts for 2,450 games of these seasons. The version before this one was already compared with them, but no setting, and not the mix of minutes, was chosen on them. The real margins of these seasons were not read. EPM probably made these forecasts with an earlier version of its model, so this shows how alike the two are, not where the replica is wrong.

| r with EPM, then miss | Replica | Same, minutes as projected | APEX | JALEN | Replica's spread over EPM's |
|---|---|---|---|---|---|
| 2024–25 (1,225 games) | **0.971**, 1.92 | 0.966, 2.03 | 0.951, 2.46 | 0.954, 2.56 | 1.08 |
| 2025–26 (1,225) | **0.977**, 1.62 | 0.972, 1.79 | 0.943, 2.73 | 0.958, 2.41 | 1.02 |
| 2026–27 (465) | **0.978**, 1.47 | 0.975, 1.56 | 0.956, 2.11 | 0.956, 2.02 | 0.93 |

The replica is the same model throughout. D&T's documentation, as quoted to us by the outside review, says that player ratings were rebuilt for past seasons but game forecasts were kept, and that the game model was retrained for 2026–27. That fits the falling last column. We did not check it ourselves.

## What EPM seems to do

All **Inferred**, from how well each form reproduces its numbers.

1. **Defense is rated on points without shooting luck.** Opponents' threes, and to a small extent free throws, count at the league's rate. That lifts the best player-held-out r in our diagnostic grid from 0.924 to 0.946 on defense. Offense is rated on real points.
2. **The daily RAPM forgets half in about 300 days.** Offense is pulled to its prior by 4,000 possessions, defense by more.
3. **Skills appear to decay by both possessions and calendar time.** The possession half-lives we fitted are about 1,000 for shot volume, 2,000 to 3,700 for most counts, 7,000 for steals and over 15,000 for shooting percentages. The selected count model has no explicit age adjustment to past games.
4. **Three-point % leans on free-throw % and three-point volume.** With that form alone our r goes from 0.85 to 0.97, and to 0.98 in 2026–27.
5. **Offense is mostly points, assists, shot volume, free throws and turnovers.** Weights learned from our own possessions come out close to those that fit EPM best.
6. **Defense rests on matchups and the rim:** turnovers of the player guarded, shots defended at the rim and their %, then steals, blocks, rebound chances and few fouls. Stats of a player's own offense count little.
7. **Players with few minutes are drawn in.** Letting the prior count more for regulars and less for deep reserves brings offense closer to EPM in particular.
8. **For a game, players are adjusted to the opponent.** Shifts for teammates, home and rest, as we model them, bring us no closer.
9. **Size and draft pick reproduce much of EPM's variation among newcomers.** On opening day of 2023–24 the products of rookie status with height and with pick correlate up to 0.93 with EPM's skills for players without an NBA game. The college and EuroLeague features we tested did not improve agreement overall.
10. **Its listed minutes a game follow recent games closely:** a half-life of about 2.5 games, over a long memory and what such players usually get. Our version agrees at r 0.98 with players held out, typically 1.8 minutes apart. Using it in the ratings moved them away from EPM (0.967 instead of 0.970 on this season's other players), so EPM's ratings probably use something steadier.

The diagnostic weights appear similar in 2023–24 and 2026–27. We cannot establish that the system was unchanged.

## What does not match yet

- **Defense.** Fits to EPM itself on all our features, with players held out, reach about 0.96 in 2023–24 and in 2026–27; the replica has 0.95. On offense they reach 0.98, and so does the replica. These fits are linear and use only our inputs, so they show what this kind of model can gain, not a limit in general.
- **Rookies.** Their total agrees at 0.89, well below everyone else.
- **Spread.** Our total is 3% narrower than EPM's in 2023–24 and 6% in 2026–27. The next two points were measured two versions ago.
  - The narrowing is clearest in the offensive prior, whose own spread fell by about a tenth while EPM's offense kept roughly its spread. This does not isolate every part of the final rating.
  - Fitting the weights differently does not fully close the gap. Diagnostic fits to EPM's ratings of 2022–23 or 2023–24 on the replica's offensive inputs give 0.92 to 0.95 in 2026–27; all our features together reach 0.97. Our points skill also became narrower beside EPM's, from 0.85 to 0.82. The cause of the rest is not known.
- **The first weeks of the season.** See above. Our total rating misses EPM's by 0.75 on October 26 and 0.69 on December 28.
- **3P% of players with 60 to 1,000 career threes** is about half a point too low beside EPM's, in both seasons. Too little to matter for the ratings; not changed.
- EPM's game-specific projected minutes are unavailable. Its exported player-level `p_mpg` weights rating agreement and was tested in a separate diagnosis. It is never an input of the replica.

## Tried and dropped

**For the first weeks and the game model:**

- **A whole structure for each season.** On other players of 2026–27, offense got closer (0.486 to 0.469) but defense further away (0.441 to 0.463), so only the start of newcomers differs. That decision was made on these other players, so they are a check of transfer and not independent of the design.
- **Another memory of the RAPM, or a summer that counts less.** See the first section. An earlier version of this report said that all of these were worse. Some of those runs were faulty (a second setting in the same process inherited the clock of the first), and defense was compared without the replica's own pull. They were redone, with the replica's setting as a control.
- **What the team is like.** Teammates' usage, opponents' steals, their product, turnovers, midrange volume, rebounds and matchup products, with weights from our own margins, brought us no closer to EPM beyond 0.02 and mostly further away (usage times steals: 1.53 to 1.57). They did not fit our margins better either. D&T names usage and steals as inputs; our opponent layer may already hold part of it.
- **Earlier injury reports.** Our T−30 lists fit EPM's forecasts best; every earlier cutoff was worse.
- **Players listed by two teams.** In the first week some players who changed teams are also on their old team's list, for about 2 minutes a team and game. Removing them changed nothing here.

**Defense.** These were tested on what the version two before this one missed on defense, with players held out and all its features in place. Fits to EPM here are diagnosis only.

| Input, from earlier seasons | Defense r, 2023–24 | Defense r, 2026–27 |
|---|---|---|
| Present features alone | 0.9565 | 0.9486 |
| Wingspan and standing reach | 0.9560 | 0.9487 |
| Shots defended by distance, with % against expected | 0.9562 | 0.9492 |
| Defensive play types | 0.9554 | 0.9487 |
| Rim defense times height | 0.9565 | 0.9486 |
| How good the men guarded are | 0.9570 | 0.9534 |

- **How good the men guarded are** was then built as a daily skill. The search on the 11 choosing dates did not pick it, so it is not in the replica.
- **Points from their parts** (shots, percentages and free throws, as EPM's own skills add up) kept a steadier spread, but the offense came out further from EPM on the choosing dates: 0.541 instead of 0.526.
- **College and EuroLeague stats** as part of what a newcomer's skill is pulled to. On other players, newcomers got closer for free throws attempted and points by 0.002 to 0.003, but further for assists, turnovers, steals and shooting. A first comparison looked good only because size and pick were missing.
- **Other minutes for the games.** Dropping the end of the bench, sharpening the stars and minutes really played all did worse. An earlier test of EPM's listed `p_mpg` scaled whole teams to 240 and ignored doubtful players, and so missed that it helps in October.
- **Age of the ratings.** With EPM's own ratings the miss is 1.14 on 103 games played on the day of a file and 1.18 on 324 others. These are different games, so this does not isolate the effect of age.

## Corrected here

- The [report on the frozen replica](m15-epm-replica.md) said that what was left lay in undisclosed inputs or choices the exports do not show. Much of it did show, once the RAPM was inverted for the prior.
- Its skills package improved forecasts of the next game but moved most skills away from EPM's. This version uses other skills.

## Limits

- EPM recomputed its history, so agreement on old dates is with its present model.
- Thousands of settings were compared on half of the players, over 25 dates. Agreement held for the other half, but both halves share teams, dates and league levels.
- The mix of minutes, its start on opening day and the opponent's share were chosen on EPM's forecasts of this season's 465 games, so their agreement is no clean test. The games of 2024–26 were not used for it.
- The SPM's label seasons include 2021–23, two of the three seasons that set the game weights, as in EPM's own documentation.
- This says nothing about whether the replica improves our blend. That is a later question and needs games not used here.
- The diagnosis of which target fits best used skills from before each player's last game, so a few players there are one game behind. The ratings above use skills as of each file's morning.

## Run it

```sh
python scripts/m15_replica_skills27.py {rows,present,lists,shots,rim,package,join} TABLE UPSTREAM STAGE2 PACKAGE SKILLS NEW --plays PLAYS
python scripts/m15_replica_matchups.py TABLE SKILLS
python scripts/m15_replica_mornings.py SKILLS EXPORTS MORNINGS --table TABLE --shots NEW   # skills on each file's morning
python scripts/m15_epm_implied.py UPSTREAM PRIOR EXPORTS OUT        # which form fits EPM
python scripts/m15_replica_fidelity.py {skills,sums,carry,search,newcomers,agree,everywhere,daily} UPSTREAM MORNINGS LABELS EXPORTS OUT
python scripts/m15_replica_fidelity.py daily UPSTREAM MORNINGS LABELS EXPORTS OUT --seasons 2025 2026   # for --older
python scripts/m15_replica_games27.py UPSTREAM LABELS NEW OUT FORECASTS RESULT --exports EXPORTS --older
python scripts/m15_replica_offseason.py {ratings,daily} UPSTREAM LABELS EXPORTS OUT RESULT   # memory in season and over the summer
python scripts/m15_epm_next_game.py TABLE EXPORTS RESULT            # which game the exports belong to
```
