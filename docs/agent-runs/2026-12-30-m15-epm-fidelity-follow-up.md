# M15 · EPM replica: spread, defense inputs and older games (#1047)

- **Objective:** the maintainer passed on an outside review of #1051 and asked to keep going on what still differs from EPM.
- **Older games:** the unchanged replica agrees with EPM's published forecasts on 2,450 games of 2024–26 at r 0.969 and 0.974. The maintainer noted that these probably come from EPM's old model. Their margins stay sealed.
- **Spread:** the drop after 2024 is clearest in our offensive box-score prior. Fitting the weights to EPM's own older ratings does not fully close it. The rest is unexplained.
- **Dropped:** wingspan, shots defended by distance, defensive play types, rim defense times height, points from their parts, other minutes. How good the men guarded are helped this season's diagnosis, but the search did not pick it.
- **Changed code:** only the game comparison (`--older`, files' age) and a test that margins of 2024–26 are not read. The replica itself is unchanged.
- **Not used:** the market figures in the outside review (ADR-0084).
- **Open:** why our offense is narrower than EPM's after 2024; defense beyond r 0.95. New exports would be the only unseen ratings.
- [Report](../research/m15-epm-fidelity.md). Branch `claude/issue-1047-spread`.
