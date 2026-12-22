# Choosing v10's settings on five seasons: protocol (#831)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Written before any variant was scored. The only
number seen first is v10's own error by season.

**Why.** v10's settings were fixed or chosen on 2,460 games. A real gain of 0.02 to 0.05 RMSE cannot be seen on that many. v10's
full inputs reach back to 2018-19.

**Base.** Frozen v10. The fast solver here matches its margins to 1e-12.

**Seasons.** Choose on 2018-19 to 2022-23, 5,829 games. The six older published-model arms start in 2021-22, so before that v10 uses its
own blend of xRAPM and SDV. Report 2023-24 to 2025-26, 3,680 games, once, after the choice is written. Every one of these seasons
has been seen before in this project.

## Arms, one change each

| Factor | v10 | Arms |
| --- | --- | --- |
| R1 half-life of this season's evidence, days | 700 | 350, 175, 90 |
| R2 half-life of earlier seasons' evidence, days | 700 | 350, 1400 |
| R3 weight kept per season | 0.80 | 0.65, 0.90 |
| R4 player ridges, offence and defence | 4000, 5000 | half, double |
| R5 team ridge | 10000 | 2500, 40000 |
| R6 playoff weight | 1 | 0.5, 2 |
| H1 half-life of the head's training games, seasons | none | 3, 6 |
| H2 clip training margins | none | ±35, ±25 |
| H3 ridge on every head column but the constant and rating | 1× | 0.3×, 3× |
| H4 rating families | fixed 1/4, 1/2, 1/4 | let the head move weight between xRAPM and SDV (penalty 100) |
| H5 team form | none | each team's average past v10 error, half-life 10 or 30 games, shrunk by 10 games (penalty 100) |
| H6 fast rating | none | xRAPM at 90 days minus xRAPM at 700 days, as a column (penalty 100) |

That is 22 arms.

## Rule

1. Compare each arm with v10 by margin RMSE on the choosing seasons. Intervals resample weeks, 10,000 draws, seed 535.
2. A factor passes if its best arm's **99%** interval is below zero. The stricter interval is because many arms are tried.
3. Put all passing arms together. The result becomes the research challenger only if its 95% interval against v10 is below zero and its
   win log loss is no more than 0.001 worse. If one arm alone beats the combination, the combination still stands or falls by itself.
4. If nothing passes, v10 stays.

Then report the later seasons and the closing line. The close may use news after T−30. Neither can change the choice.

**Never:** odds or published ratings as new inputs, or any change to live jobs, the trial or enrollment.
