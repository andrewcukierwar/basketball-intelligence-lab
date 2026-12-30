# M15 · EPM replica: prior, game layer, main test (#1047, steps 2 and 3)

- **Objective:** a self-contained arm after EPM's documented method, and a test whether it improves APEX + JALEN 50/50.
- **Done:** priors with a side each, a game layer, the freeze, the held-back check, the main test, [report](../research/m15-epm-replica.md).
- **Result:** the main test failed. Equal thirds +0.014 [−0.007, +0.035] on 3,690 games of 2021–24. Replica alone +0.126. Nothing adopted.
- **Kept closed:** 2024–26, by the frozen rule. The held-back 2022–23 exports are now used up.
- **What did not hold:** the game layer's gain (−0.009 on 2018–21, +0.001 on 2021–24) and the replica's parity with APEX's ratings.
- **What did:** the skills package improves next-game forecasts in both windows.
- **Review:** GPT-6.3 Astra (Freehand, medium) before each score and at the freeze.
- **Next:** the maintainer decides on the direction. #1047 and #1038 stay open. The January 1 trial and live jobs are untouched.
- **Branch:** `claude/issue-1047-prior-and-layer`; freeze commit `47a9aab2`.
