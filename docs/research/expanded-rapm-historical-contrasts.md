# Additional expanded-history RAPM contrasts

These are the later, exposure-positive tests in the [#168 registration](expanded-rapm-target-protocol.md). Each forecast uses the latest closed target and a common reference-arm context, with realized lineup and pre-possession state as scorer inputs. See the [first contrast](expanded-rapm-first-history-result.md) for 2004–05's effect on the 2006–07 comparison. No downstream SPM or EI score is reported here.

## Conditional 2012–13 in the 2014–15 target

The matched fit used 211,889 target-kernel rows, and the conditional fit used 418,617, including 206,728 positive-weight 2012–13 possessions. The two closing-2014 runs converged at all target seasons. Both arms use 431 common eligible players and the same 215,087 stable possessions from 1,293 games in 2015–16. The retained schedule covers 1,208 of 1,230 regular-season games and 85 of 86 playoff games. See [the pinned registration](expanded-rapm-cohort-v1.json) for exact per-type stable-lineup coverage.

| Game type | Possessions | Δ RMSE (95%) | Δ MAE (95%) |
| --- | ---: | ---: | ---: |
| Pooled | 215,087 | −0.0027 [−0.0075, +0.0022] | +0.0016 [−0.0034, +0.0071] |
| Regular season | 201,472 | −0.0011 [−0.0058, +0.0037] | +0.0020 [−0.0031, +0.0074] |
| Playoffs | 13,615 | −0.0258 [−0.0463, −0.0059] | −0.0049 [−0.0297, +0.0188] |

The pooled and regular-season results are inconclusive. The playoff RMSE reduction is a secondary small-sample result. Keep 2012–13 in the sensitivity cohort under #161's documented missingness treatment.

The verified predictor and separately executed scorer ran at `e51aeaa6ac780c753e07726effb296405f1d1cfe`. The private checkpoint directory is `data/processed/rapm_targets/issue-168-history-origin-2014-1f5a674/`. The exact forecast receipt was `a63aa6a139faafae839323d38d29584f950b059d37e93b0677f5030389db254d`, prediction bytes `204c8a12414b6f825f701b378eb082661c08c58bd15cadf3a100b87b5d75959b`, outcome vector `970e12d3ba6609032e8b6f7d754ce0869463c3c6752b484a1e91472fcf1fe33b`, and aggregate score JSON `e48941a73820e2dd3e237f9612e4c66ec87a6a9a4cbca3bd6da3e157a139018d`.

## 2014–15 in the 2015–16 target

The expanded target uses 426,976 rows with nonzero kernel weight, including 211,889 from 2014–15. The matched target uses 215,087 2015–16 rows. Both fits converged. The forecast uses 425 common eligible players and matches 215,883 stable 2016–17 possessions in 1,288 games.

| Game type | Possessions | Δ RMSE (95%) | Δ MAE (95%) |
| --- | ---: | ---: | ---: |
| Pooled | 215,883 | −0.0206 [−0.0284, −0.0129] | −0.0191 [−0.0274, −0.0106] |
| Regular season | 203,036 | −0.0195 [−0.0275, −0.0110] | −0.0201 [−0.0285, −0.0113] |
| Playoffs | 12,847 | −0.0375 [−0.0783, −0.0001] | −0.0045 [−0.0431, +0.0348] |

The pooled reduction is small, consistent in size with the first historical contrast. These two comparisons support a limited development finding for the specific added years and fixed K365 window. Modern negative controls, reliability checks and SPM/EI outcomes are separate.

The predictor and scorer ran at independently reviewed `be0b741ff77388e2bcf8482191f5448dbe1d74fb`. Private artifacts are under `data/processed/rapm_targets/issue-168-history-origin-2015-1f5a674/`. The forecast receipt was `6f1a7ff0ced92405bdce02672753d99fc287858e0a8f9768863e2f3d4d756b7f`, prediction bytes `ca7d81c1480926b9b42b187104ece46d476222717898d2335b179c7f7e760d04`, outcome vector `cf652584cdec7697f3fc9767245d35d2320d7db3b0c93c612ea3d5d25fc92359`, and aggregate score JSON `ce79acff19b2566fdfa8fb4feb13bd3006724e10a9a51c77fbecf265ee2ce457`.
