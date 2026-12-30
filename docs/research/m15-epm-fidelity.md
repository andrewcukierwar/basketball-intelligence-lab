# The EPM replica, refitted for likeness (#1047)

**The replica follows EPM closely at every date we hold.** Over all 36 export files its total rating agrees with EPM's at r 0.974, typically 0.68 points per 100 apart. On five dates of 2022–23 outside the current search it is 0.977; the [frozen replica](m15-epm-replica.md) had 0.909 there. Its forecasts of 465 games of 2026–27 agree with EPM's published ones at r 0.976, typically 1.53 points apart. It is not an exact copy: defense and this season's spread are not fully matched.

Evidence: **Experimental**, retrospective. Likeness was the goal here, not accuracy, and nothing is adopted. EPM values are from [Dunks & Threes](https://dunksandthrees.com), private exports, non-commercial, aggregates only.

**What EPM's values were used for ([ADR-0148](../DECISIONS.md)).** The SPM's weights are fitted on our own possessions of 2003–04 to 2022–23, the seasons EPM documents, and the game weights on our own margins of 2021–24. EPM's values calibrated the rest: each box skill's memory and pull, the level and slope of what it is pulled to, the same for minutes a game, which stats count on which side, label windows, ridges, the RAPM's settings, a multiplier on each side's prior, how much more a prior counts for players with many minutes, an offset for new players, and how expected minutes are mixed for the games. The offset is added after the SPM's fit: at zero NBA possessions it is −1.6 points on offense and −0.25 on defense, on average over the chosen forms, and it fades as possessions add up. So that part of the prior does not come from our possessions. No market data was read, and no margin of 2024–26.

## What was wrong before

An earlier version of this report said the replica was near the best agreement our inputs allow. That was wrong. Two notes from an outside review led to these changes:

1. **This season's newcomers had no size, position or draft pick in the replica's inputs.** The player index ends with the 2025 class, so newer players counted as undrafted and average-sized. EPM's numbers for newcomers follow size and pick closely. We had the data in another file; the replica did not read it. We supplied it for 76 players in the 2026–27 rows, 66 of whom have played. Draft picks and combine measurements are from before the season. Height and position come from a roster of December 28 applied to the whole season, and we have not checked that every listing was the same in October. On December 15, 2026 the rookies with 12 or more minutes now agree at r 0.87 instead of 0.81.
2. **The ratings now know how new a player is:** draft pick, seasons in the league and possessions so far. Players with little exposure had been rated about 0.35 too high on offense this season.
3. **Games now use minutes closer to EPM's.** Our T−30 model lets many doubtful players cost the stars minutes, above all on opening night. In the game the review named, Oklahoma City at San Antonio, our distance from EPM shrank by about a third. Two things changed. The minutes if a player plays are now half our model's and half those EPM would list for him, rebuilt from our own data (r 0.98 with its listed minutes). And a team's excess over 240 comes from the end of the bench. We did not separate the two effects here.

The structure is now also chosen on this season's files, by a fixed half of the players. The other half shows whether it transfers.

## Ratings

Agreement weighted by EPM's minutes. "Spread" is ours over EPM's. "Miss" is the standard deviation of the differences, in points per 100. The replica's level is not EPM's: its totals are 1.5 points higher on average. A common difference in level cancels when both teams' minutes add up to the same.

**Players excluded from this round's structural search.** Earlier versions and exploratory comparisons had already exposed both halves. This split checks transfer across players within the observed files; it is not an untouched validation set.

| Files | Offense r | Defense r | Total r | Total spread | Total miss |
|---|---|---|---|---|---|
| 11 dates, October 2023 to April 2024 | 0.979 | 0.954 | **0.977** | 0.99 | 0.61 |
| 14 dates of 2026–27 | 0.978 | 0.944 | **0.970** | 0.93 | 0.71 |

**All players:**

| Files | Total r, before | Total r, now | Total spread | Miss, before | Miss, now |
|---|---|---|---|---|---|
| 11 dates, October 2023 to April 2024 | 0.975 | 0.977 | 0.99 | 0.65 | 0.62 |
| 5 dates, 2022–23 | 0.973 | **0.977** | 0.99 | 0.67 | 0.62 |
| 4 season ends and starts, 2023–24 | 0.974 | **0.979** | 0.96 | 0.70 | 0.62 |
| June 2025 and June 2026 | 0.956 | 0.970 | 0.88 | 1.01 | 0.85 |
| 14 dates of 2026–27 | 0.961 | 0.973 | 0.93 | 0.85 | 0.71 |
| All 36 | 0.967 | **0.974** | 0.95 | 0.77 | 0.68 |

- "Before" is the version merged earlier on December 30. The first and fifth row include the players who set the structure. The other files are outside the current search, but their agreement was seen between versions. They are not a clean test, and nothing we hold still is.
- The basketball outcomes of 2022–23 are in the SPM's training seasons.

By group, December 15, 2026, players with 12 or more minutes, not weighted:

| | Players | Total r |
|---|---|---|
| 33 and older | 36 | 0.980 |
| Under 33, third season or later | 270 | 0.971 |
| Second season | 42 | 0.968 |
| Rookies | 31 | 0.873 |

## Games of 2026–27

Correlation with EPM's published margin, the standard deviation of the difference, and the error on real margins (465 games).

| | r with EPM | Miss | Margin RMSE |
|---|---|---|---|
| EPM | | | 13.86 |
| **Replica** | **0.976** | **1.53** | 14.06 |
| Replica, minutes as our T−30 model gives them | 0.974 | 1.56 | |
| Replica before these changes | 0.972 | 1.61 | 14.08 |
| Replica without the game layer | 0.968 | 1.76 | 14.06 |
| JALEN | 0.956 | 2.02 | 14.21 |
| APEX | 0.956 | 2.11 | 14.17 |

- From November 20 onward (239 games) the replica is 1.30 points from EPM, before that 1.75.
- **EPM's own ratings, put through our minutes and our layer, narrow the gap to 1.18 points** (r 0.985) on 427 games. This implicates the ratings, but does not isolate their contribution from refitting, sample differences or minutes. Those four weights were fitted to EPM's forecasts as a diagnosis and are not kept.
- The form of the layer and the mix of minutes were picked with these games in view. The weights were not.
- 465 games say little about accuracy. The replica's lead over APEX and JALEN has not been tested, and EPM is still ahead.

## Games of 2024–26

EPM also published forecasts for 2,450 games of these seasons. The version before this one was already compared with them, but no setting, and not the mix of minutes, was chosen on them. The real margins of these seasons were not read. EPM probably made these forecasts with an earlier version of its model, so this shows how alike the two are, not where the replica is wrong.

| r with EPM, then miss | Replica | Same, minutes as projected | APEX | JALEN | Replica's spread over EPM's |
|---|---|---|---|---|---|
| 2024–25 (1,225 games) | **0.969**, 1.97 | 0.967, 2.02 | 0.951, 2.46 | 0.954, 2.56 | 1.07 |
| 2025–26 (1,225) | **0.974**, 1.71 | 0.972, 1.78 | 0.943, 2.73 | 0.958, 2.41 | 1.02 |
| 2026–27 (465) | **0.976**, 1.53 | 0.974, 1.56 | 0.956, 2.11 | 0.956, 2.02 | 0.93 |

The new minutes bring the replica closer in both older seasons too, where they were not chosen. The new ratings do not: with the old ones and the old minutes the misses were 1.96 and 1.71.

The replica is the same model throughout, so a change of EPM's model could explain why the last column falls. We cannot show that it does.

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
- **Rookies.** Their total agrees at 0.87, well below everyone else.
- **Spread.** Our total is 1% narrower than EPM's in 2023–24 and 7% in 2026–27. Between the two, the change is mostly on offense: our spread over EPM's goes from 1.00 to 0.94 there, on defense from 0.94 to 0.92. The next two points were measured on the version before this one.
  - The narrowing is clearest in the offensive prior, whose own spread fell by about a tenth while EPM's offense kept roughly its spread. This does not isolate every part of the final rating.
  - Fitting the weights differently does not fully close the gap. Diagnostic fits to EPM's ratings of 2022–23 or 2023–24 on the replica's offensive inputs give 0.92 to 0.95 in 2026–27; all our features together reach 0.97. Our points skill also became narrower beside EPM's, from 0.85 to 0.82. The cause of the rest is not known.
- **June 2025 and June 2026** agree at 0.976 and 0.965, with the narrowest spread (0.89 and 0.87).
- **The first weeks of the season.** Games before November 20 are still 1.75 points from EPM, later ones 1.30. The changes above hardly helped the first four weeks as a whole (1.82 instead of 1.83), though the largest misses shrank. As a diagnosis we replaced our ratings with those of EPM's latest file before each game and fitted the four game weights to EPM's forecasts anew each time. In the first four weeks the miss goes from 1.67 to 1.52 with EPM's ratings for all, and to between 1.57 and 1.72 for one group of players at a time; the groups overlap. So most of the early gap remains even with EPM's ratings, which points to minutes or the form of its game model. Later it goes from 1.28 to 1.08.
- EPM's game-specific projected minutes are unavailable. Its exported player-level `p_mpg` weights rating agreement and was tested in a separate diagnosis. It is never an input of the replica.

## Tried and dropped

These were tested on what the version before this one missed on defense, with players held out and all its features in place. Fits to EPM here are diagnosis only.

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
- **Age of the ratings.** With EPM's own ratings the miss is 1.19 on 103 games played on the day of a file and 1.18 on 324 others. So we saw no better agreement with fresh files, but these are different games and this does not isolate the effect of age.

## Corrected here

- The [report on the frozen replica](m15-epm-replica.md) said that what was left lay in undisclosed inputs or choices the exports do not show. Much of it did show, once the RAPM was inverted for the prior.
- Its skills package improved forecasts of the next game but moved most skills away from EPM's. This version uses other skills.

## Limits

- EPM recomputed its history, so agreement on old dates is with its present model.
- Thousands of settings were compared on half of the players, over 25 dates. Agreement held for the other half, but both halves share teams, dates and league levels.
- The mix of minutes (half and half) was chosen on EPM's forecasts of this season's 465 games, so their agreement is no clean test. The games of 2024–26 were not used for it.
- The SPM's label seasons include 2021–23, two of the three seasons that set the game weights, as in EPM's own documentation.
- This says nothing about whether the replica improves our blend. That is a later question and needs games not used here.
- The diagnosis of which target fits best used skills from before each player's last game, so a few players there are one game behind. The ratings above use skills as of each file's morning.

## Run it

```sh
python scripts/m15_replica_skills27.py {rows,present,lists,shots,rim,package,join} TABLE UPSTREAM STAGE2 PACKAGE SKILLS NEW --plays PLAYS
python scripts/m15_replica_matchups.py TABLE SKILLS
python scripts/m15_replica_mornings.py SKILLS EXPORTS MORNINGS --table TABLE --shots NEW   # skills on each file's morning
python scripts/m15_epm_implied.py UPSTREAM PRIOR EXPORTS OUT        # which form fits EPM
python scripts/m15_replica_fidelity.py {skills,sums,carry,search,agree,everywhere,daily} UPSTREAM MORNINGS LABELS EXPORTS OUT
python scripts/m15_replica_fidelity.py daily UPSTREAM MORNINGS LABELS EXPORTS OUT --seasons 2025 2026   # for --older
python scripts/m15_replica_games27.py UPSTREAM LABELS NEW OUT FORECASTS RESULT --exports EXPORTS --older
```
