# Scaled boxPIPM prior for `lebron-classic` (#384)

`lebron-classic` uses the documented boxPIPM coefficients (S5) unchanged. Against BIL's independent RAPM targets (#28), the classic prior ranks players almost as well as `lebron-2026`'s ridge (r 0.54–0.60 across padding variants, 0.54–0.58 for (ii), against 0.59–0.62). But its spread is too wide, so its RMSE is worse than predicting zero (#316). #384 asks how much of `lebron-classic`'s forecast gap to `lebron-2026` comes from this over-dispersion.

The code is `bil.models.lebron.classic_scaled` (build) and `classic_scaled_eval` (comparison), and the results are in [lebron-classic-scaled-v1.json](lebron-classic-scaled-v1.json).

**Evidence class.** **Experimental.** Only development rows are used (before 2023-07-01). The scalars come from #28 targets of origins that close by 2022–23. No LEBRON, boxLEBRON or EPM value is read or fit. The documented classic arm is unchanged (project plan rule 3).

## Design

| Item | Value |
| --- | --- |
| Arm `classic_scaled` | The frozen v3 classic prior times (s_off, s_def), per output season *s* and padding variant |
| Scalars | Possession-weighted least-squares slope through the origin of the #28 targets on the season-matched descriptive classic prior. Each is fit at the latest extended-reference origin closing *s*−1 or earlier, dated exactly as the `lebron-2026` ridge (#316). 2004–05 and 2005–06 have no such origin and keep 1, so the scaled arm equals the unscaled one for most of 2005–06. The scalars are fit on the season-end prior and applied to the as-of prior too. |
| Fitted values (ii) | s_off 0.54–0.77, s_def 0.19–0.29 across output seasons |
| Target folds | #316's folds: train at the contiguous origin closing *s*−1, score season *s* (2021–22, 2022–23) |
| Forecasts | #381's and #382's design: every regular-season development possession scored once, variant A, window level, frozen λ and fixed α = 3,000, game-clustered 95% intervals. No selection. |
| Seasons | `classic`: 2005–06 to 2022–23 (15 seasons, 2.97 M possessions). The gap to `lebron-2026` is measured on `lebron-2026`'s 8 development seasons, 2014–15 to 2022–23 without 2017–18 (1.60 M), each configuration with its own frozen λ. |

The prior-only arm is uncentered, as in #381. The model arms are the result.

## Results

**#28 target folds, padding (ii), weighted RMSE:**

| Fold | Side | Unscaled | Scaled | Zero | Scalar |
| --- | --- | --- | --- | --- | --- |
| 2021–22 | Offense | 1.827 | **1.413** | 1.786 | 0.48 |
| 2021–22 | Defense | 1.681 | **1.085** | 1.173 | 0.27 |
| 2022–23 | Offense | 2.045 | **1.346** | 1.759 | 0.50 |
| 2022–23 | Defense | 1.696 | **1.052** | 1.106 | 0.28 |

Scaled, the classic prior beats the zero baseline on both sides. Both fold scalars are smaller than the slopes in #384's diagnosis: defense 0.27–0.28 against 0.479 (a little over half), and offense 0.48–0.50 against 0.605. Those slopes came from published boxLEBRON regressed on our prior; that comparison was not used here.

**Possession forecasts** (paired MSE differences; frozen λ, then fixed α):

| Contrast | All | Days 0–14 | 2020–23 |
| --- | --- | --- | --- |
| Scaled − unscaled, (ii), frozen λ | **−0.88 [−1.35, −0.42] better** | **−1.78 [−3.54, −0.18] better** | **−1.63 [−2.83, −0.30] better** |
| Scaled − unscaled, (ii), fixed α | **−1.15 [−1.59, −0.69] better** | **−3.92 [−5.85, −2.04] better** | **−1.72 [−2.86, −0.50] better** |
| Scaled (i) − (ii), frozen λ | −0.01 [−0.17, +0.14] | **+1.19 [+0.44, +1.95] worse** | −0.16 [−0.49, +0.17] |
| Scaled (i) − (ii), fixed α | −0.03 [−0.19, +0.13] | +0.85 [−0.11, +1.78] | −0.14 [−0.47, +0.21] |
| Scaled (iii) − (ii), frozen λ | **+0.26 [+0.07, +0.45] worse** | **+3.90 [+2.64, +5.16] worse** | −0.05 [−0.44, +0.34] |
| Unscaled (i) − (ii), frozen λ (for reference) | **+1.12 [+0.88, +1.38] worse** | **+3.47 [+2.24, +4.67] worse** | **+1.72 [+1.06, +2.38] worse** |

**Gap to `lebron-2026`** (`classic` − `2026` on 2014–23):

| Arm | All | Days 0–14 | 2020–23 |
| --- | --- | --- | --- |
| Unscaled, frozen λ | +7.70 [+6.37, +9.01] | +37.3 [+28.3, +46.7] | +8.65 [+6.20, +10.99] |
| Scaled, frozen λ | +6.69 [+5.59, +7.79] | +34.3 [+25.8, +43.4] | +7.03 [+4.98, +9.03] |
| Unscaled, fixed α | +4.90 [+3.80, +6.04] | +13.2 [+6.9, +19.9] | +5.82 [+3.63, +7.95] |
| Scaled, fixed α | +3.73 [+2.89, +4.58] | +8.6 [+2.9, +14.4] | +4.10 [+2.41, +5.76] |

Every gap row is "worse" for `classic`.

## Conclusions

- **Scaling fixes the prior's scale.** On the #28 target folds, the scaled classic prior moves from worse than zero to better than zero on both sides. Possession forecasts improve by 0.9–1.7 points overall and in 2020–23, and by 1.8–3.9 in the first two weeks.
- **Falsification: the gap to `lebron-2026` mostly remains.** Scaling closes 13% of the overall gap under the frozen λ (7.7 to 6.7) and 24% under the fixed α (4.9 to 3.7). #381's fixed α closes more (7.7 to 4.9), and the two combine to 3.7. Most of `lebron-classic`'s deficit is elsewhere. Its season-only window and its early-season fits are the likely sources (**Inferred**, not tested here): in the first two weeks the gap is still 34 points under the frozen λ. Over-dispersion is a real but secondary cause. The arm is not promoted.
- **Padding.**
  - With the scale removed, (i) is level with (ii) overall and in 2020–23, and (ii) leads it only in the first two weeks (about 1 point). Much of (ii)'s advantage over (i) for unscaled `classic` came from shrinking an over-dispersed prior, as #384 suspected.
  - (iii) is still worse than (ii) overall (+0.26 [+0.07, +0.45]) and by about 4 points in the first two weeks. For `2026` (#382), (iii) − (ii) is inconclusive overall.
  - So the (i)-versus-(ii) ordering for `classic` now resembles `2026`'s, but the (iii) ordering does not. The two configurations are scored on different seasons (15 against 8).
- **Status.** The documented classic arm is unchanged. A maintainer reopening the reference could add a scaled classic prior alongside #381's fixed α. Neither closes the gap to `lebron-2026`.
- **Not done.** #384 also asks for "matched M11 benchmark metrics". These were not run: every M11 benchmark period from 2023 on is out of sample, and this arm is not frozen.

**Code retired in #392.** LEBRON v2 consolidated this study's solver, folds and levels into `bil.models.lebron.rapm`, and removed the study module. The commands below run at commit `c4cdc94`, where the code and pinned builds match these results.

## Reproduction

```sh
uv run python -m bil.models.lebron.classic_scaled --out data/processed/lebron-box-prior-classic-scaled-v1
uv run python -m bil.models.lebron.classic_scaled_eval --summary docs/research/lebron-classic-scaled-v1.json
```

- **Build.** Takes seconds. Its manifest SHA-256 is `4ef9a2d0fd7dfe8e51fa081e90e4520686b0ee5c69a647be996b2c7bb9532910`, and `classic_scaled_eval.py` pins it.
- **Evaluation.** About 3–6 minutes.
