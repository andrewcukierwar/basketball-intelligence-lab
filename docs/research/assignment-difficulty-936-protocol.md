# Assignment difficulty on held-out games: protocol (#936)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Written before scoring.

**Why.** JALEN v4's Idea 7 found that defenders who guard better scorers are better than their ratings say (+0.0006 game R², chosen and judged
on seasons through 2024-25). It has never been scored on 2025-26, nor on top of v10.

**Input.** For each player and game day, the average rating of the scorers he guarded in earlier games: `rating_weighted / rating_pp` from
`matchups-v2-reviewed`, half-life 250 days, padded with 200 possessions of the league average, minus that average. This is Idea 7's own
definition. `usage` is the same with `usage_weighted / usage_pp`. A game's value is the sum over the home team's v10 minutes / 48, less the
away team's. Only matchups from days before the game count.

**Test.** Take v10's stored 30-minute margins (#835 `base`). Before each season, regress their errors on the input over all earlier seasons
since 2018-19, without a constant, and add the fitted term. The first scored season is 2019-20.

| Arm | Terms |
| --- | --- |
| `rating` (primary) | rating of the scorers guarded |
| `usage` | usage of the scorers guarded |
| `both` | the two together |

**Rule.** 2019-20 to 2024-25 are the seasons in which Idea 7 was designed. 2025-26 is held out and scored once, for all arms.
The feature is worth adding to a rating only if `rating` lowers RMSE in both periods and its 95% interval, resampling weeks, is below zero
in the first. One season cannot show a gain of the expected size (about 0.004) by itself, so the coefficient and its error are reported too.
