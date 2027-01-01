# Which history should the M12 v2 prior use? Protocol (#699)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Written before scoring. No live or enrolled
model changes, and #680's config stays frozen.

**Question.** #684 found that a prior trained on 2003 to Y−3 did 1.52 MSE worse than v1's one-season prior on 2021-22 and 2022-23.
Is the cause the long history, the era weighting, the weight given to small samples, or the residual start?

**Base.** #684's `A3_h730`: full prior with rookies, context ridge, 730-day decay. It is the frozen config without the Kalman step,
which moved development MSE by 1.5.

**Arms.** Each changes one thing in the base.

| Factor | Base | Arms |
| --- | --- | --- |
| Prior seasons (latest N before the residual start) | all from 2003 | last 1, 3, 6 |
| Era half-life, seasons | 6 | 3, none |
| Prior weight `n / (n + W)` | W = 1000 | 250, 4000 |
| Residual start | Y−2 | Y−1, Y−3 |

**Folds.** Choose on 2014-15 to 2020-21 without 2017-18, whose panel is partial. #684 never chose on these. Confirm on 2021-22 and
2022-23. Report 2023-24 to 2025-26 only.

**Measure.** Possession MSE pooled over folds, on raw points. Intervals resample calendar weeks, 10,000 draws, seed 535. The first 30
days of each season are reported as openings.

**Rule.** For each factor, take the arm with the lowest choosing MSE if its interval against the base is below zero. Put the winners
together in one arm. Recommend it only if it also beats the base on the choosing folds and its confirmation interval is below zero.
Otherwise keep the base. Nine arms are tried and all are reported, without a multiplicity correction.

**Side check, reported only.** #684's `A1` with v1's exact history (prior 2019, residual from 2020) on 2021-22 and 2022-23. It
separates the history effect from the other differences between `A0` and `A1`.
