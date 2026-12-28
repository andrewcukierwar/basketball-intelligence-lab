# #1005 · Historical consistency of player expectations

Branch feat/m15-rotation-projection. Recorded the development-only plan on #1005 before running the comparison. No parameters were fitted. Use the same 2022–24 candidate rows and five-starter labels checked in #1012. Run from repo root with

```sh
OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 OMP_NUM_THREADS=1 .venv/bin/python scripts/m15_feasible_rotation.py artifacts/apex-upstream/2026-12-27/refresh-20261227T160806Z/minutes_v2_2027.parquet
```

For each paired game, minimize the sum of squared changes in play probability, unconditional start probability and projected minutes divided by 48. Keep units equally weighted. Enforce five expected starts, 240 minutes per side, start ≤ play, minutes ≤ 48 × play, joint play across opposing candidates ≤ 1 and zero projected minutes where the original minutes were zero. Only IDs and prior forecasts go into the solver. Outcomes enter after projection. All 3,943 games solved, 174,826 candidate sides. Runtime 24.05 s for projection and scoring after loading.

| Measure | Archived | Projected | Approximate 95% interval for change |
|---|---:|---:|---:|
| Play Brier | .05185365 | .05186818 | [−.00000472, .00003376] |
| Starter Brier | .02673381 | .02607984 | [−.00068896, −.00061899] |
| Misallocated minutes per side | 30.392607 | 30.392592 | [−.00004577, .00001485] |

Lower is better. Normal intervals use paired game contributions, centered by the pooled change times that game's denominator. They assume independent games and do not adjust for team dependence, season drift or multiple comparisons. All six season and phase splits improved on start Brier. Play Brier worsened slightly in each regular season. Candidate Brier scores exclude 18 omitted starters. Half-L1 includes omitted minutes with a zero projection.

The bounds ensure consistency of selected expectations only. They cannot verify a trade, enforce a unique roster per draw, or establish a joint distribution. A zero-minute player can still have positive play and start probabilities. No late-news overrides, game accuracy claim or promotion. Next, validate roster membership against dated evidence before changing the scenario policy.

Three synthetic tests passed, covering feasible inputs, conflicting teams, permutation, idempotence, zero-minute preservation, duplicate IDs and infeasibility. Ruff and mypy passed. No 2026–27 observations in the study.
