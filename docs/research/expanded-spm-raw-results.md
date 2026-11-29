# Expanded-history raw-box SPM and EI

[#169](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/169) completed the registered raw-box block-cadence comparison. Expanded-15 met the development rule against matched-ten. The estimated absolute margin was small, and the comparison against frozen raw EI stayed inconclusive. Opening K0 agreement worsened on both sides. Keep the frozen raw reference while the Skills and daily stages examine the result.

## Fits and population

Five origins produced five coefficient sets each. The 2018–19 pilot replay reproduced the coefficient records and opening forecasts byte for byte. The final matched-five, matched-ten, expanded-fifteen and conditional-sixteen fits used 2,276, 4,315, 6,326 and 6,742 player-seasons after the positive-minute box and 250-per-side screens. Expanded-fifteen started from 7,368 labels. All 20 RAPM parent checkpoints and all 46 final reliability entries verified, with a minimum corrected split-half reliability of 0.545. The final screen excluded no season.

The comparison fixes the estimator, W2, the 8,000/8,000 EI penalties, pre-possession context and exact scoring keys. The new scoped loaders reproduced the archived raw EI forecast in every block to 1e-6. Each fold produced 60 converged fits including the reference replays. Forecasts took 19.5 and 19.4 seconds on development and outer folds, with peak RSS 2,020 and 1,719 MiB.

## Predictive results

MSE deltas below use squared points per 100 possessions. Intervals resample whole games 2,000 times. The effect estimates cover a realized-lineup possession forecast on previously examined development seasons.

| Comparison and cohort | Possessions | Δ MSE | Game-cluster 95% interval |
| --- | ---: | ---: | --- |
| Expanded-fifteen minus matched-ten, 2021–23 regular | 418,731 | −0.161 | [−0.270, −0.057] |
| Expanded-fifteen minus matched-ten, 2023–24 regular | 210,324 | −0.183 | [−0.364, +0.012] |
| Expanded-fifteen minus matched-ten, 2024–25 regular | 208,155 | −0.315 | [−0.451, −0.189] |
| Expanded-fifteen minus matched-ten, pooled 2023–25 regular | 418,479 | −0.249 | [−0.359, −0.138] |
| Expanded-fifteen minus matched-ten, pooled 2023–25 playoffs | 26,725 | −0.139 | [−0.334, +0.064] |
| Expanded-fifteen minus frozen raw EI, pooled 2023–25 regular | 418,479 | −0.204 | [−0.469, +0.054] |
| Conditional-sixteen minus expanded-fifteen, pooled 2023–25 regular | 418,479 | +0.042 | [+0.014, +0.067] |

The primary week-cluster interval was [−0.363, −0.127]. The pooled MSE changed from 14,261.110 to 14,260.861, a relative reduction of about 0.0017%. Summed-points team-game RMSE decreased from 10.9478 to 10.9423. That metric conditions on played possessions. The pregame team-margin and win analysis is separate.

The descriptive decomposition assigns −0.170 MSE to using the expanded labels on shared training seasons, and −0.079 to adding labeled seasons after that relabeling. The second week interval spans zero. Expanded-fifteen improved prior-only predictions by −0.690 MSE against matched-ten. Applying only the offense deviation improved MSE by −0.360, and applying only the defense deviation by −0.667. These ablations share the full prior and do not identify isolated causal contributions. Including 2012–13 worsened both regular-season fold pools.

The outer all-game contrast was −0.625 [−1.072, −0.204] on 64,295 possessions with a cold player and −0.178 [−0.277, −0.084] on 380,909 possessions with history for all ten players. Within 281,095 possessions with every player above the registered on-court exposure cutoff, the delta was −0.203 [−0.276, −0.129]. These overlapping cuts describe where the predictive changes appeared.

## Opening agreement and interpretation

All models scored the same 1,829 player-seasons across 681 distinct players against the frozen K0 surrogate. Expanded-fifteen minus matched-ten RMSE increased by +0.0574 [0.0474, 0.0681] on offense, +0.0153 [0.0105, 0.0209] on defense, and +0.0598 [0.0473, 0.0718] in total. Most of the offense gap came from adding the new labeled seasons after the relabeling step (+0.0491 of +0.0574). The defense components were +0.0102 for relabeling and +0.0051 for breadth. Full also scored worse than One-stat on both sides. The saved K0 report records role, minutes, age, recorded earlier seasons, exposure and cold-start cuts.

The different directions show why the surrogate and held-out possessions answer separate questions. Older fitted coefficients improve the late-season possession diagnostic slightly, with larger differences on cold-player possessions. The same change worsens agreement with the opening-season RAPM surrogate. The incumbent comparison and effect size give no evidence for promotion on this run alone.

## Replay pins

The fit producer was `006fcfdd79849e3b76f796c9f433ecba688f1063` and the outcome scorer was `890b2848a816ac4cf3c59be644b47eea7dfdf4c9`. Protocol SHA-256 `3130b68f7a9022d1fb33e0bbcfe5cec06fba25eeec5149f141d66247ff4f46da`.

| Private artifact | SHA-256 |
| --- | --- |
| `raw/pins.json` | `1ffa139c94965abc6f61af85b4cc4aa0b24e7a5fccc39224d665a7e959c75c7b` |
| `k0-raw.json` | `fc66cbe3cdcfb5f1abf23582abca627c8ed4dcb1be41aad3cc5468dcd6961f80` |
| Development EI prediction manifest | `02d93409b24d017530bb18b8ab0de6cba5f00cfd0edccfffd4547b025631279e` |
| Development EI score | `7f918cdb776e1065a8e3b1471106cb9dbc568faea869a43b9638d53dbaed0be4` |
| Outer EI prediction manifest | `2d96b8411cebbc0a3ddf08d71a70ad6c662df3f021a9c1265bbc3dc5ea8d0ea4` |
| Outer EI score | `f866207730679834f3619fa77a287a7ad4b5560680dd4a70d2496f60b30bac7a` |

Artifacts are under `data/processed/spm/issue-169-v1-006fcfd`. The EI stage is in `evaluation-890b284/raw`.
