# The EPM replica, refitted for likeness (#1047)

**The replica now follows EPM closely at every date we hold.** Over all 36 export files its total rating agrees with EPM's at r 0.967. On five dates of 2022–23 that were not used in the structural search it is 0.973; the [frozen replica](m15-epm-replica.md) had 0.909 there. Its forecasts of 465 games of 2026–27 agree with EPM's published ones at r 0.972, typically 1.6 points apart. It is not an exact copy: defense and this season's spread are not fully matched.

Evidence: **Experimental**, retrospective. Likeness was the goal here, not accuracy, and nothing is adopted. EPM values are from [Dunks & Threes](https://dunksandthrees.com), private exports, non-commercial, aggregates only.

**What EPM's values were used for ([ADR-0148](../DECISIONS.md)).** The SPM's weights are fitted on our own possessions of 2003–04 to 2022–23, the seasons EPM documents, and the game weights on our own margins of 2021–24. EPM's values calibrated the rest: each box skill's memory and pull, the level and slope of what it is pulled to, which stats count on which side, label windows, ridges, the RAPM's settings, a multiplier on each side's prior (1.2 on both), and how much more a prior counts for players with many minutes. No market data was read, and no margin of 2024–26.

## Ratings

Agreement weighted by EPM's minutes. "Spread" is ours over EPM's. "Miss" is the standard deviation of the differences, in points per 100. The replica's level is not EPM's: its totals are 1.4 points higher on average. A common difference in level cancels when both teams' minutes add up to the same.

| Files | Chose settings | Offense r | Defense r | Total r | Total spread | Total miss |
|---|---|---|---|---|---|---|
| 11 dates, October 2023 to April 2024 | **yes** | 0.977 | 0.948 | 0.975 | 0.97 | 0.65 |
| 5 dates, 2022–23 | no* | 0.977 | 0.942 | **0.973** | 0.97 | 0.67 |
| 4 season ends and starts, 2023–24 | no* | 0.975 | 0.939 | 0.974 | 0.94 | 0.70 |
| June 2025 and June 2026 | no* | 0.963 | 0.936 | 0.956 | 0.86 | 1.01 |
| 14 dates of 2026–27 | exposed* | 0.969 | 0.936 | **0.961** | 0.91 | 0.85 |
| All 36 | | 0.971 | 0.938 | 0.967 | 0.93 | 0.77 |

\* The files of 2026–27 set no value, but we saw their agreement between steps. They helped to rank the defensive inputs and to find the playing-time term. They are not a clean test. The files marked "no" were not used in the structural search, but four versions were scored on them. The basketball outcomes of 2022–23 are in the SPM's training seasons.

## Games of 2026–27

Correlation with EPM's published margin, the standard deviation of the difference, and the error on real margins (465 games).

| | r with EPM | Miss | Margin RMSE |
|---|---|---|---|
| EPM | | | 13.86 |
| **Replica** | **0.972** | **1.61** | 14.08 |
| Replica without the game layer | 0.963 | 1.86 | 14.07 |
| JALEN | 0.956 | 2.02 | 14.21 |
| APEX | 0.956 | 2.11 | 14.17 |

- From November 20 onward (239 games) the replica is 1.45 points from EPM.
- **EPM's own ratings, put through our minutes and our layer, narrow the gap to 1.23 points** (r 0.984) on 427 games. This implicates the ratings, but does not isolate their contribution from refitting, sample differences or minutes. Those four weights were fitted to EPM's forecasts as a diagnosis and are not kept.
- The form of the layer was picked with these games in view. Its weight was not.
- 465 games say little about accuracy. The replica's lead over APEX and JALEN has not been tested, and EPM is still ahead.

## What EPM seems to do

All **Inferred**, from how well each form reproduces its numbers.

1. **Defense is rated on points without shooting luck.** Opponents' threes, and to a small extent free throws, count at the league's rate. That lifts the best player-held-out r in our diagnostic grid from 0.924 to 0.946 on defense. Offense is rated on real points.
2. **The daily RAPM forgets half in about 300 days.** Offense is pulled to its prior by 4,000 possessions, defense by more.
3. **Skills appear to decay by both possessions and calendar time.** The possession half-lives we fitted are about 1,000 for shot volume, 2,000 to 3,500 for most counts, 7,000 for steals and over 15,000 for shooting percentages. The selected count model has no explicit age adjustment to past games.
4. **Three-point % leans on free-throw % and three-point volume.** With that form alone our r goes from 0.85 to 0.97, and to 0.98 in 2026–27.
5. **Offense is mostly points, assists, shot volume, free throws and turnovers.** Weights learned from our own possessions come out close to those that fit EPM best.
6. **Defense rests on matchups and the rim:** turnovers of the player guarded, shots defended at the rim and their %, then steals, blocks, rebound chances and few fouls. Stats of a player's own offense count little.
7. **Players with few minutes are drawn in.** Letting the prior count more for regulars and less for deep reserves brings offense closer to EPM in particular.
8. **For a game, players are adjusted to the opponent.** Shifts for teammates, home and rest, as we model them, bring us no closer.

The diagnostic weights appear similar in 2023–24 and 2026–27. We cannot establish that the system was unchanged.

## What does not match yet

- **Defense.** Even weights fitted to EPM itself, on all our features, reach only about 0.96 in 2023–24 and 0.95 in 2026–27 with players held out. On offense the best we saw is about 0.98. So the replica is near the best agreement observed with these inputs. EPM weighs forced turnovers and blocks more than our possessions do.
- **Spread.** Our total is 3% narrower than EPM's in 2023–24 and 9% in 2026–27. The cause is not known.
- **June 2025 and June 2026** are the group that agrees least, 0.966 and 0.949.
- EPM's game-specific projected minutes are unavailable. Its exported player-level `p_mpg` is used only to weight agreement.

## Corrected here

- The [report on the frozen replica](m15-epm-replica.md) said that what was left lay in undisclosed inputs or choices the exports do not show. Much of it did show, once the RAPM was inverted for the prior.
- Its skills package improved forecasts of the next game but moved most skills away from EPM's. This version uses other skills.

## Limits

- EPM recomputed its history, so agreement on old dates is with its present model.
- Several hundred settings were compared on the 11 choosing dates. Agreement transferred to the withheld EPM exports, though their basketball outcomes were included in training.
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
python scripts/m15_replica_games27.py UPSTREAM LABELS NEW OUT FORECASTS RESULT --exports EXPORTS
```
