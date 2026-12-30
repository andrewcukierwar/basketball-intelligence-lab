# The refitted replica beside APEX and JALEN (#1047)

**Experimental**, retrospective, December 30, 2026. The maintainer asked for this test. It does not touch the January 1 trial, the live jobs or any adopted model.

**The main test failed.** With the refitted replica as an equal third, RMSE on 3,690 games of 2021–24 is 0.016 higher than with APEX and JALEN 50/50 (95% −0.004 to +0.036). Harm is not shown either, since the interval includes zero. By the rule set beforehand, blending of this version on these games ends here. Nothing is adopted and 2024–26 stays closed.

## Result

RMSE less that of APEX and JALEN 50/50; negative is better. 95% intervals from whole weeks.

| | 2021–24, 3,690 games | 2026–27, 464 games (secondary) |
|---|---|---|
| APEX + JALEN 50/50, RMSE | 13.157 | 14.174 |
| **Equal thirds** | **+0.016 [−0.004, +0.036]** | −0.052 [−0.092, −0.009] |
| Learned weights | +0.013 [−0.002, +0.029] | −0.025 [−0.040, −0.010] |
| Replica + APEX | +0.042 [+0.008, +0.076] | −0.080 [−0.131, −0.029] |
| Replica + JALEN | +0.036 [+0.005, +0.068] | −0.051 [−0.132, +0.046] |
| Replica alone | +0.126 [+0.067, +0.187] | −0.100 [−0.220, +0.031] |
| APEX alone | +0.028 [−0.001, +0.054] | −0.001 [−0.083, +0.070] |
| JALEN alone | +0.018 [−0.007, +0.046] | +0.048 [−0.023, +0.129] |

Equal thirds by season: 2021–22 +0.017, 2022–23 +0.002, 2023–24 +0.027. In 2023–24, where EPM's ratings could have favored the replica, it does worst.

- **Closer to EPM did not mean better on these games.** The first replica gave +0.014 as an equal third and +0.126 alone. The refitted one gives the same to within 0.002. The two tests differ in more than the ratings, so this is not a clean comparison of versions.
- **It showed little that complements the other two on 2021–24.** Its errors correlate 0.990 with APEX's and 0.989 with JALEN's (those two: 0.993), and alone it is clearly worse than their blend.
- **This season points the other way, and that is not evidence for adoption.** The window was secondary, has 464 games, was used to shape the replica's opponent and minutes, and we knew before that the replica did well there. The intervals cover none of that. Games not yet played could tell whether it lasts.

The rest of this page is the plan, frozen before scoring at `2cb15118`. The test was run once.

## Plan

**Question.** The first replica failed as a third member: +0.014 [−0.007, +0.035] on 2021–24. The [refitted one](m15-epm-fidelity.md) is much closer to EPM. Does it improve the 50/50 blend of APEX and JALEN on real margins?

**What a season's replica knows.** Its usual weights are fitted on results through 2022–23, so its forecasts of 2021–23 would know their own results. For this test everything the replica fits on basketball outcomes is refitted for each season on the seasons before it: what players like him usually do, the parts of three-point % and expected minutes, and the SPM. Its ratings, tonight's opponent and T−30 minutes then go into a small game model (sum of ratings, home court, rest), refitted weekly on earlier games since 2018–19.

**What is fixed and was set with later knowledge.** One version of the replica is used for all seasons. Its structure and some of its numbers were read off EPM's ratings of 2023–24 and 2026–27: memories and pulls, the level and slope of what a skill or a player's minutes are pulled to, features, ridges, the size and tilt of the prior, and how much lower newcomers start, which is the 2026–27 setting in every season.

**Main test, once.** RMSE of equal thirds (replica, APEX H2, JALEN v1) less that of APEX and JALEN 50/50, on the 3,690 regular-season games of 2021–24. The interval is 95%, from 4,000 draws of whole weeks.

| Result | Reading | What follows |
|---|---|---|
| Interval below zero | Passes | We propose an independent confirmation to the maintainer, best a live shadow, or opening 2024–26 under rules of its own |
| Better, interval includes zero | Undecided | Reported as such; the maintainer decides whether a confirmation is worth it |
| Not better | Fails | No more blending of this version on these games, with no other weights either |

Nothing is adopted in any case. An added member is a Tier 2 change (ADR-0145) and needs clear superiority. **A pass here would not show that yet:** this is a screen on games that development has already used.

**Secondary, decides nothing:** 464 games of 2026–27; learned weights; the replica alone and with one of the two; each season.

**How small a difference can it see?** From the distance between the forecasts alone, without scoring them: about ±0.019 for equal thirds on 2021–24 and ±0.047 on 2026–27. A true gain of 0.01 would most likely come out undecided.

**What is not clean.**

- **The main window's real margins helped shape this replica.** The [fidelity report](m15-epm-fidelity.md) compares forms of the game layer on margins of 2021–24: the opponent beside the RAPM or through it, weights for offense and defense, weights that vary by game, whole rotations. The present form was kept with those numbers in view. The first replica was tested on the same games.
- EPM's ratings contain results of the seasons they were read from. That favors the replica somewhat in 2023–24, so that season is also read apart.
- The mix of minutes and the form of the opponent's layer were picked with EPM's forecasts of 2026–27 in view. We already know that the replica alone has a lower RMSE there than APEX and JALEN. That window is no test.
- APEX was developed with 2021–24 in view, which favors it.
- Height, weight and position come from one player index, for this season's newcomers from a roster of December 28. They are not as of each date.
- For 2026–27 the SPM's labels and the refitted baselines end with 2022–23. Its skills, daily RAPM, minutes and opponents do use player statistics and possessions of 2024–26, as every earlier version did. What stays sealed is a comparison with the game margins of 2024–26.
- The interval does not cover the choice of the model or dependence beyond a week.
- No EPM value and no market data enters the test.

**Learned weights** (secondary) are refitted weekly on earlier games, add up to one, may be negative and are drawn to equal thirds by a ridge of 1,000.

## Pins

First 16 characters of SHA-256 of the private inputs: ratings 2019 `cba9e8b666f1c2af`, 2020 `5a2458f42b0b0333`, 2021 `e8f9d60922f5b5a3`, 2022 `75a10be1c437e79f`, 2023 `51dffc17403d02a1`, 2024 `d893c9011c4a8b9a`, 2027 `11cd2954989134d6`; stored forecasts `f2a5f40833606d12`; structure `search.json` `2098ede37c37f674`. The 3,690 and 464 paired games: `e8e34bd2e24b9537`, `0517fbe1ad5bffac`. The test is run once, as `m15_replica_blend.py score`, into `walk/blend.json`.

Run: `python scripts/m15_replica_walk.py`, `python scripts/m15_replica_tonight.py --cut`, `python scripts/m15_replica_blend.py {spread,score}`.
