# The EPM replica: result (#1047)

> A later version, [refitted for likeness](m15-epm-fidelity.md), agrees with EPM much better. The test below was not repeated with it.

**The main test failed.** Adding the replica as an equal third to APEX and JALEN did not demonstrate an improvement over the 50/50 blend: +0.014 [−0.007, +0.035] on 3,690 regular-season games of 2021–24. The interval crosses zero, so harm is not shown either. Alone, the replica is 0.126 worse than the blend [+0.063, +0.188]. By the frozen rule 2024–26 stays closed. Nothing is adopted. The [refitted replica](m15-replica-blend.md) failed the same test later.

Evidence: **Experimental**, retrospective. Rules, code and files were [frozen](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1047#issuecomment-8211950711) before any of these games was scored, and the test was run once. No EPM value entered a fit, a choice or a score, and no market data was read. EPM values are from [Dunks & Threes](https://dunksandthrees.com), non-commercial, aggregates only.

## What was built

| Stage | Change | Test | Result |
|---|---|---|---|
| 1. [Skills](m15-skills-package.md) | Context of past games; a better guess for thin evidence | Next-game loss | Stays: −1.4% [−1.8, −0.9] of the control's gain over the league rate |
| 2. Prior | Offense and defense with their own label pulls and ridges | Margins 2016–18, three finalists | "Best on possessions": −0.011 [−0.026, +0.003] |
| 2. Daily RAPM | None | | |
| 3. Game layer | Every skill adjusted to tonight, weighed by a game-day SPM | Margins 2018–21, on against off | Stays by the rule: −0.009 [−0.030, +0.013] |

- The defensive label pull ended at the limit of its search. The prior dropped the rim columns.
- One label window of all finished seasons, as EPM documents it, changed nothing: +0.001 [−0.013, +0.016]. RAPM from 2001 was not run: at a 400-day half-life, possessions before 2008–09 weigh under 1%.
- In the game-day SPM, a point of opponent effect on offense counts for about a third. Teammates, home and rest count for about a tenth on offense.

## Main test

Margin RMSE, 2021–24. APEX is its stored H2 forecast, JALEN its stored v1.

| | RMSE | Against APEX + JALEN 50/50 |
|---|---|---|
| APEX + JALEN 50/50 | 13.157 | |
| **Equal thirds with the replica** | 13.170 | **+0.014 [−0.007, +0.035]** |
| Learned weights | 13.161 | +0.004 [−0.003, +0.012] |
| JALEN | 13.175 | +0.018 [−0.007, +0.046] |
| APEX | 13.184 | +0.028 [−0.001, +0.054] |
| Replica + APEX | 13.196 | +0.039 [+0.005, +0.073] |
| Replica | 13.282 | +0.126 [+0.063, +0.188] |

Equal thirds are worse in 2021–22 and 2023–24, better in 2022–23. APEX was developed with these seasons in view, which favors it.

## Is it the ratings or the game model? Both

Made after the score; it decides nothing. All ratings in the same small game model, same games.

| | Against APEX's ratings |
|---|---|
| JALEN's ratings | +0.006 [−0.029, +0.041] |
| Replica and APEX's ratings together | +0.007 [−0.016, +0.030] |
| Second design | +0.048 [+0.001, +0.096] |
| **Replica** | **+0.055 [+0.008, +0.102]** |
| APEX's full head | −0.043 [−0.084, −0.004] |

- **The replica's ratings scored slightly worse than our second design's** (no interval between the two). On 2018–21 the replica was level with APEX's (+0.002). That did not hold.
- **The game layer showed no clear gain here:** on against off +0.001 [−0.015, +0.016].
- **APEX's head is worth about 0.04** over a simple sum of ratings, and the replica has no such head.

## Does it resemble EPM more? Partly

The five held-back dates of 2022–23, opened once after the freeze. Spread is ours over EPM's.

| | Offense r | Spread | Defense r | Spread | Total r |
|---|---|---|---|---|---|
| **Replica** | 0.948 | 0.82 | 0.869 | 1.28 | 0.909 |
| Second design | 0.956 | 0.85 | 0.874 | 1.51 | 0.898 |
| APEX | 0.949 | 0.93 | 0.842 | 1.55 | 0.909 |

- **Three-point %** agrees far better, r 0.950 instead of 0.878. But its spread is now too wide, 1.43 instead of 0.82.
- **Defense** is less wide than before, but does not agree better.
- Ratings as a whole hardly moved toward EPM. We copied the documented steps, not EPM's defense. **Inferred:** what is left lies in its undisclosed inputs or in choices the exports do not show.

## What this means

- **This route did not demonstrate a margin improvement over our blend.** The main test did not score EPM. Better skills reached next-game stats but not margins, as in [JALEN v4](jalen-v4-results.md).
- The errors of replica, APEX and JALEN correlate at 0.99.
- It does not show that EPM's method is no better. EPM's 2026–27 lead is on few games, mostly in the first month, and we cannot see its defense inputs, its minutes or its game model.

## Limits

- Both historical windows have been used in development before. A pass would have needed a live shadow; a failure needs none.
- EPM's history was recomputed and may contain later knowledge, so agreement is not a target.

## Checks

- Daily ratings and shifts up to 2020–21 were identical when three more seasons were added.
- Priors and game-day weights do not change when their own season or a later one is altered.
- GPT-6.3 Astra reviewed each stage before it was scored, and agreed to the choices and the freeze. Its findings, all fixed first: a search wider than the frozen list, silently missing seasons, a split of tonight's changes that did not add up, and a run order that would have left scored seasons without a layer.

## Run it

```sh
python scripts/m15_replica_prior.py {skills,sums,search,ratings,choose,histories} UPSTREAM JALEN OLD PACKAGE LABELS OUT
# the layer's own test, 2018-21
python scripts/m15_game_layer.py {ratings,shifts,sums,score} UPSTREAM JALEN PACKAGE LABELS PRIOR OUT
# the layer for the main test: ratings, then shifts, then sums, in a directory of its own
python scripts/m15_game_layer.py --last 2024 {ratings,shifts,sums} UPSTREAM JALEN PACKAGE LABELS PRIOR LAYER
python scripts/m15_replica_final.py UPSTREAM JALEN FORECASTS PRIOR LAYER OUT
```

The game layer, held-back check and main test refuse a second score.
