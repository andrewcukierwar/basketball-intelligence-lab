# M15 · The refitted replica in a blend (#1047)

- **Objective:** the maintainer asked for a blend test of the refitted EPM replica with APEX and JALEN before any further iteration.
- **Done:** everything the replica fits on basketball outcomes was refitted for each season on earlier seasons only (`scripts/m15_replica_walk.py`, `--cut` in `scripts/m15_replica_tonight.py`). Plan, rule and pins were frozen at `2cb15118` and posted on #1047, then `scripts/m15_replica_blend.py score` was run once.
- **Result: fails.** Equal thirds +0.016 [−0.004, +0.036] against APEX and JALEN 50/50 on 3,690 games of 2021–24; the replica alone +0.126. On 464 games of 2026–27 the sign is the other way (−0.052 [−0.092, −0.009]). That window was secondary and had shaped the replica.
- **Follows:** no more blending of this version on 2021–24, with no other weights either. Nothing adopted; 2024–26 stays closed.
- **Review:** GPT-6.3 Astra reviewed code and plan before the freeze. It asked for fuller disclosure that these games had already shaped the replica, which was added.
- **Not touched:** margins of 2024–26, market columns, the January 1 trial, live jobs, any adopted model. No EPM value entered the test.
- **Open, for the maintainer:** whether to record the replica's forecasts live, before tip-off, to see if this season's sign lasts; and whether to build a version tuned for outcomes.
- [Report](../research/m15-replica-blend.md). Branch `claude/issue-1047-blend`.
