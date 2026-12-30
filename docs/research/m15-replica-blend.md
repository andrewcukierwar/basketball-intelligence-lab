# The refitted replica beside APEX and JALEN: plan (#1047)

Written before any game was scored with this version. **Experimental**, retrospective. The maintainer asked for this test on December 30, 2026. It does not touch the January 1 trial, the live jobs or any adopted model.

**Question.** The first replica failed as a third member: +0.014 [−0.007, +0.035] on 2021–24. The [refitted one](m15-epm-fidelity.md) is much closer to EPM. Does it improve the 50/50 blend of APEX and JALEN on real margins?

**The replica of a season knows earlier seasons only.** Its usual weights come from seasons through 2022–23, so its forecasts of 2021–23 would know their own results. For this test everything fitted is refitted for each season on the seasons before it: what players like him usually do, the parts of three-point % and expected minutes, and the SPM. Its ratings, tonight's opponent and T−30 minutes then go into a small game model (sum of ratings, home court, rest), refitted weekly on earlier games since 2018–19. For 2026–27 the labels end with 2022–23, because 2024–26 is sealed.

**Main test, once.** RMSE of equal thirds (replica, APEX H2, JALEN v1) less that of APEX and JALEN 50/50, on the 3,690 regular-season games of 2021–24. The interval is 95%, from 4,000 draws of whole weeks.

| Result | Reading | What follows |
|---|---|---|
| Interval below zero | Passes | We propose a confirmation to the maintainer: a live shadow, or opening 2024–26 |
| Better, interval includes zero | Undecided | Reported as such; the maintainer decides whether a confirmation is worth it |
| Not better | Fails | No blend with this version |

Nothing is adopted in any case. An added member is a Tier 2 change (ADR-0145), so it needs clear superiority.

**Secondary, decides nothing:** 464 games of 2026–27; learned weights; the replica alone and with one of the two; each season.

**How small a difference can it see?** From the distance between the forecasts alone, without scoring them: about ±0.019 for equal thirds on 2021–24 and ±0.047 on 2026–27. A true gain of 0.01 would most likely come out undecided.

**What is not clean.**

- The replica's structure (memories, pulls, features, ridges) was chosen on EPM's ratings of 2023–24 and 2026–27, and EPM's ratings contain results of those seasons. This favors the replica somewhat in 2023–24, so that season is also read apart.
- The mix of minutes and the form of the opponent's layer were picked with EPM's forecasts of 2026–27 in view. We already know from the fidelity report that the replica alone has a lower RMSE there than APEX and JALEN. That window is no test.
- APEX was developed with 2021–24 in view, which favors it. All three windows have been used in development before.
- 2024–26 stays sealed. No EPM value and no market data enters the test.

Run: `python scripts/m15_replica_walk.py`, `python scripts/m15_replica_tonight.py --cut`, `python scripts/m15_replica_blend.py {spread,score}`.
