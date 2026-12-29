# M15 · Thin slice of the skills challenger (#1038, delivery 3)

**Conditioning players on tonight's teammates and opponents did not beat the plain sum of the same ratings.** On 3,619 games of 2018–19 to 2020–21 it made margin RMSE worse by 0.0025 [+0.0005, +0.0046]. Evidence class: **Experimental**, retrospective. The design was [registered](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1038#issuecomment-8198687646) before any game was scored, after a review by Gemini Neon. No EPM output or market data was read. 2021–22 onward was not run.

## Result

| Arm | Margin RMSE | Change from static, 95% interval |
|---|---:|---|
| Static: minutes × rating, home, back-to-back | 13.2807 | |
| Teammates, counted in full | 13.2913 | +0.0107 [−0.0068, +0.0273] |
| Teammates, fitted | 13.2824 | +0.0017 [+0.0006, +0.0029] |
| Opponents, counted in full | 13.2814 | +0.0007 [−0.0039, +0.0056] |
| Opponents, fitted | 13.2815 | +0.0008 [−0.0009, +0.0026] |
| Both, counted in full | 13.2918 | +0.0111 [−0.0057, +0.0273] |
| **Both, fitted (the registered read)** | 13.2832 | **+0.0025 [+0.0005, +0.0046]** |

It is worse in each of the three seasons. Over the whole period the teammate shift earns a weight of 0.05 ± 0.39, where 1 would mean it is worth what it says. The opponent shift earns 0.08 ± 1.30, which says nothing either way.

For context, on the same games APEX H2 scores 13.101 and JALEN v1 13.236. H2 was developed with these seasons in view, so its lead is flattered. This slice has box skills only and no tuning of its game model.

## The players do change

With a fuller load, that is with fewer of the usual shot-takers around, players do what the design expects. Slopes from 1998–99 to 2015–16, and from T−30 minutes in 2016–17 to 2019–20:

| Per unit of predicted load | Long history | T−30 seasons |
|---|---:|---:|
| Twos attempted | 1.02 ± 0.01 | 1.06 ± 0.04 |
| Threes attempted | 0.47 ± 0.03 | 0.52 ± 0.05 |
| Free throws attempted | 0.98 ± 0.04 | 1.13 ± 0.09 |
| Turnovers | 0.85 ± 0.03 | 1.13 ± 0.07 |
| Assists | 0.53 ± 0.03 | 0.88 ± 0.06 |
| Two-point % | −0.045 ± 0.007 | −0.094 ± 0.018 |
| Three-point % | −0.006 ± 0.013 | 0.000 ± 0.023 |

At 10% more load a player takes 10% more twos and makes about 0.5 to 1 point less of 100. The long history agrees with the T−30 seasons on shots, but understates assists and turnovers, so the registered rule switched those to the T−30 slopes. The predicted usage is good; the step from it to points is not.

## Why it failed

This part was done after the score and describes the result.

- **The shift has the wrong sign.** Per 0.10 of extra load it credits a short-handed team with 0.95 points. Those teams in fact fall 0.52 ± 0.40 points *below* the plain sum.
- **Likely cause: the load is counted twice (Inferred, not tested).** The prior is fitted on real lineups. A lineup short of shot-takers has a low sum of volumes, and its weak results are already in the weights on volume. Raising the volumes back to a full team then adds value that the lineup never had. Volume × accuracy terms were not enough to stop this.
- **There was little to win.** If the shifts had been exactly right, they would have gained at most 0.013 RMSE for teammates and 0.001 for opponents. With only box skills, an average opponent moves a player very little beyond ordinary defensive strength; that shift's correlation with the opponent's defense is 0.01, so the centering worked.

This agrees with [earlier work](jalen-v4-results.md), where knowing exactly who sits was worth about 0.002.

## What it does not show

- It tests this conditioning on box skills. Tracking and matchup skills could give larger opponent terms.
- It does not test a prior fitted on players' *conditioned* skills, which would remove the double count.
- It says nothing about how EPM's own version works.

## Checks

14 tests on made-up players: the prior and the weekly RAPM recover known values, load moves only when teammates change, a team keeps one team's possessions, an opponent moves no average player, and later games change no earlier load or forecast. The RAPM settings (half-life 800 days, pull 4,000) came from 2014–18 possessions; the half-life hardly matters there.

One design was tried. Slopes and prior weights for 2016–17 used that season's own games, which only train the game model.

```sh
python scripts/m15_thin_slice.py {skills,ratings,games,score,why} TABLE UPSTREAM OUT
```
