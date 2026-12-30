# EPM gap audit (#1047)

**Our skills already match EPM's closely. The gaps are in defense, in three-point %, and in a game layer we never built.** Settings of the daily RAPM are not a gap. On the 2023–24 games EPM's ratings forecast margins no better than ours. Its 2026–27 lead sits mostly in the first month, on few games. Evidence: **Experimental**, diagnostic, retrospective. EPM's method statements are **Documented**; readings of its form are **Inferred**.

Source of EPM values: [Dunks & Threes](https://dunksandthrees.com), private exports, non-commercial research under [ADR-0148](../DECISIONS.md). Only aggregates appear here. The diagnostic fits below read EPM values. No predictive model was trained, tuned or selected on them, and no market data was read (ADR-0084).

## What was compared

| Files | Used for |
|---|---|
| 15 dates, June 2023 to October 2024 | Skills and ratings, against ours on the same mornings |
| 14 dates of 2026–27 | EPM's ratings in our game model, and its published forecasts |
| 2 later dates | Only to see that history was recomputed with the new model: it was |
| 5 dates, 2022–23 | **Unopened** until the list below is frozen |

The values in a file dated D fit what was known before the games of D. But its history was recomputed later, so we cannot prove that every number was available that day.

"Second design" is our [SPM and daily RAPM](m15-stage2-spm.md). "Spread" is the ratio of standard deviations, ours over EPM's.

## Stage 1 · Skills: close

Agreement on six mornings of 2023–24, weighted by playing time. The right side shows the memory and the pull with which our game logs reproduce EPM's skill best. That fit is in-sample, so its r flatters.

| Skill | r | Spread | Half-life, possessions | Pull, opportunities | r of that fit |
|---|---|---|---|---|---|
| Twos attempted | 0.990 | 1.00 | 970 | 57 | 0.994 |
| Threes attempted | 0.993 | 1.03 | 970 | 33 | 0.998 |
| Free throws attempted | 0.994 | 0.97 | 2,200 | 144 | 0.997 |
| Offensive rebounds | 0.991 | 0.99 | 3,100 | 164 | 0.998 |
| Defensive rebounds | 0.993 | 0.99 | 2,300 | 164 | 0.997 |
| Assists | 0.981 | 1.01 | 1,600 | 73 | 0.992 |
| Turnovers | 0.983 | 0.98 | 3,300 | 328 | 0.988 |
| Steals | 0.984 | 0.97 | 7,000 | 623 | 0.994 |
| Blocks | 0.980 | unit differs | 2,100 | 782 | 0.985 |
| Two-point % | 0.951 | 0.95 | 7,700 | 73 | 0.975 |
| Free-throw % | 0.975 | 0.94 | 8,500 | 18 | 0.987 |
| **Three-point %** | **0.849** | **0.79** | 22,400 | 189 | 0.963 |

- For counts, a clock in possessions fits better than one in days, except that the two are close for rebounds and steals. For percentages they tie.
- Three-point % is the one clear difference: EPM remembers longer and lets players differ more.

## Stage 2 · Ratings: offense close, defense not

| Against EPM, 2023–24 | Offense r | Spread | Defense r | Spread | Total r |
|---|---|---|---|---|---|
| Second design | 0.952 | 0.86 | 0.870 | **1.46** | 0.911 |
| Its prior alone | 0.920 | 0.84 | 0.782 | 1.29 | 0.874 |
| APEX | 0.950 | 0.91 | 0.830 | **1.53** | 0.907 |

- **Our defense is about 1.5 times as wide** and moves twice as much after one game day (0.135 against 0.059 points).
- **It also favors tall players** by 0.22 (second design) and 0.31 (APEX) points per standard deviation of height, after matching the spread.
- **EPM looks linear.** Its published skills explain 91% of its offense and 58% of its defense for players left out of the fit. Trees explain less. The rest of its defense may reflect possessions, or tracking it does not show.
- **RAPM settings are not the gap.** The settings we had chosen on outcomes come within 0.002 of the best r among 64 other combinations, on offense and on defense. The grid gave both sides the same pull. Keeping them fixed is a decision about scope, not proof that they equal EPM's.
- **The defensive prior is part of it.** Giving tracking half the weight instead of a quarter raises its r from 0.784 to 0.804. A harder label pull gives 0.792. Longer label windows and luck-adjusted labels bring it no closer. EPM's own prior is not in the files, so this compares our prior with its final ratings.

## Games: two different answers

Ratings of the same file dates, same T−30 minutes, same small game model. Negative favors EPM.

| | Games | EPM against APEX |
|---|---|---|
| Ratings, 2023–24 | 276 | +0.029 [−0.196, +0.274] |
| Ratings, 2026–27 | 427 | −0.136 [−0.338, +0.097] |
| Published forecasts, 2026–27 | 478 | **−0.295 [−0.500, −0.063]** |
| · before November 20 | 226 | −0.410 [−0.704, −0.041] |
| · after | 252 | −0.186 [−0.444, +0.058] |

Against the 50/50 blend of APEX and JALEN the published forecasts lead by 0.281 [−0.453, −0.100].

- **On the 427 shared games the published lead is 0.288 and the ratings' lead 0.136.** What makes up the rest is not known: conditioning, minutes, calibration and ratings fresher than our weekly files all count.
- **The ratings' lead is in the first month:** −0.27 on 188 games, −0.03 on 239 later ones. It comes from regulars who stayed on their team (−0.24), not from rookies, movers or players with little history. We found no cause, and one month is thin evidence.
- **EPM's forecasts hold more than its ratings times our minutes.** Those explain 95% of them. The rest has a standard deviation of 1.54 points, and real margins follow it with a weight of 1.44 ± 0.34, so it is information. EPM documents a layer that adjusts players to the game; how much of the 1.54 is that layer cannot be seen from here.
- **Two patterns in the rest.** Compared with a plain sum, EPM's forecasts count offense less than defense (−1.7 points per standard deviation) and mark down lineups whose usage adds up to more (−0.7). Six such terms together bring the 1.54 to 1.27.

These readings are retrospective: each week is forecast with weights from all other weeks, later ones included. With earlier weeks only, EPM's ratings are +0.117 against APEX on 207 games of 2023–24 and −0.193 on 358 of 2026–27: the same signs.

## Do the differences matter in our own years?

6,240 games of 2016–21, our ratings and real margins only.

| Question | Answer |
|---|---|
| Is defense too wide? | **Perhaps slightly.** Weights: offense 0.78 ± 0.04, defense 0.68 ± 0.05. Two weights instead of one gain 0.002 |
| Should a lineup with too much usage be marked down? | **Not supported.** The sign is the other way: +4.5 ± 3.1 per unit |
| Are tall lineups overrated? | **Not clear.** −0.14 ± 0.12 |
| Are ratings too wide in the first month? | **Hardly.** Weights 0.70 ± 0.05 early, 0.75 ± 0.03 later |

So looking more like EPM is not the same as forecasting better. A plain correction of the finished ratings gains almost nothing. Each change below therefore has its own test on outcomes.

## Ranked gaps

| # | Gap | Size | Confidence it is real | Change | Test on outcomes |
|---|---|---|---|---|---|
| 1 | **No game layer.** EPM adjusts each stat to tonight's teammates, opponents, home, rest and season type before rating the player | Unknown; all that our sum leaves out has a spread of 1.54 points | High that it exists; low on its form | Put these inputs inside each stat's model, on all skills, and carry the changed skills through a separate game-day SPM | Margins, layer on against off |
| 2 | **Defensive prior** too wide, too tall, perhaps too little tracking | r 0.78; spread 1.3 | High | A new defensive SPM: tracking share, label pull and spread chosen together on outcomes; no height penalty is imposed | Later possessions, then margins |
| 3 | **Skills ignore part of the context.** Past games are adjusted for the opponent, but not for home, rest, teammates or time of season; shots are not split into rim and midrange | Not visible in the files | Documented; size unknown | One joint package: correct past games for all of these; split two-pointers | Next-game loss of each stat |
| 4 | **Three-point %** | r 0.85, spread 0.79 | High | Longer memory and weaker shrinkage, against the present two-clock estimate | Next-game loss |
| 5 | **Offense a little narrow** | Spread 0.86 | Medium | None of its own; follows from 2 to 4 and is checked again | Margins |

**No change:** RAPM memory and pulls, longer label windows, luck-adjusted labels, tree-based SPMs, a height correction of finished ratings, a first-month correction.

**A warning on gap 1.** Our [thin slice](m15-thin-slice.md) of such a layer, with box skills only, made margins worse by 0.0025 [+0.0005, +0.0046]. The new one must differ in kind: all effects inside each stat's model, tracking skills, and an SPM fitted for game days. It may still fail.

## Rules frozen with the list

Agreed by Claude and GPT-6.3 Astra before any of it is built.

1. **Order:** skills (3, 4), defensive prior (2), daily RAPM as it is, game layer (1).
2. **Skills:** a package stays if its next-game loss on 2018–21 is better, or if the upper end of its 95% weekly interval is worse by no more than 1% of what the control gains and EPM documents the form. The control's gain is its lower loss than the plain league rate, with the same weights.
3. **Defensive prior:** screened on later possessions; at most three finalists; the best on T−30 margins of 2016–18 wins.
4. **Game layer:** one test, on against off, margins of 2018–21. It must improve RMSE and harm no season by more than 0.02. The full documented version is reported either way.
5. **Histories as EPM documents them** (20 years of box labels, six of tracking, RAPM from 2001) are run once as a sensitivity, cut off before each forecast.
6. **Then everything is frozen** and the five 2022–23 files are opened once, for agreement only. What they show changes nothing.
7. **Main test, 2021–24, once:** equal thirds of replica, APEX and JALEN against APEX and JALEN 50/50, on common regular-season games with the same T−30 minutes. Intervals for the paired RMSE difference come from draws of whole weeks. It passes if the 95% weekly interval is below zero. Replica alone and learned weights are secondary. An unclear result is reported as unclear.
8. **Only after a pass:** 2024–26, once, same test. All these seasons have been seen in some form, so even then only a new live shadow would be real proof. That needs the maintainer's approval.

## Limits

- **Timing is approximate in two places.** RAPM settings are compared on the first slate on or after a file's date, and our skills on the player's next game. No game lies between, only a few days of fading.
- 276 and 427 games decide nothing; they set priorities.
- EPM's history was recomputed. It may know things that were not known on those dates, so its 2023–24 result may be flattered.
- EPM's prior and its minutes are not in the files.
- 2026–27 results and EPM's values for 2023–24 and 2026–27 are now exposed. They cannot serve as fresh proof.

## Run it

```sh
python scripts/m15_epm_audit_games.py UPSTREAM JALEN SECOND EXPORTS FORECASTS OUT
python scripts/m15_epm_audit_skills.py SKILLS EXPORTS OUT
python scripts/m15_epm_audit_ratings.py UPSTREAM SKILLS SECOND EXPORTS OUT
python scripts/m15_epm_audit_rapm.py UPSTREAM SKILLS SECOND EXPORTS OUT
python scripts/m15_epm_audit_layer.py UPSTREAM JALEN SKILLS SPM EXPORTS FORECASTS OUT
```

The exports are private. Without them only the tests run.
