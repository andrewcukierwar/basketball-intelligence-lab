# Expanded-history SPM, Skills and daily EI results

Both expanded-fifteen variants passed the registered development rule against their matched-ten controls. The Skills variant cut block-cadence possession MSE by 0.412 on a baseline of 14,260.581, a 0.0029% reduction. Opening player-impact agreement worsened for both variants. The daily replay found pregame margin improvements of less than 0.006 points of RMSE against matched-ten, with wide enough intervals against the incumbent and team-rating baseline to leave the practical benefit unresolved. Retain the frozen raw-box incumbent and archive both candidates for a separately registered confirmation. [Registration](expanded-spm-protocol.md), [raw-box block results](expanded-spm-raw-results.md)

## Eligibility and Skills clocks

The independent audit verified all 20 RAPM target checkpoints, four final diagnostic groups and the label bytes. The lowest corrected split-half reliability was 0.5448. The final screen dropped zero seasons. The five chronological fits used the registered 250-per-side and positive-minute gates. At the final origin the two feature variants share effective training counts of 2,276 for matched-five, 4,315 for matched-ten, 6,326 for expanded-fifteen and 6,742 for the conditional 2012–13 arm. Expanded-fifteen contains 2,772 player-seasons from 2004–11, 1,278 from 2012–17 and 2,276 from 2018–23. These are historical training eras. The outcome evidence comes from recent eras only. Older source strata and season-level coverage remain in the #161 registration and fit receipts. The six extra box-only seasons entered Skills history under the same source checks. Neither fitted variant consumed EPM ratings.

The first Skills build stopped on an ambiguous player-date in the 2007–08 box archive. The independently reviewed remedy excluded both exact appearances from Skills inputs only. The archive scan found one collision. The unchanged three-prior-season #148 methodology then produced 11 required historical bundles. This includes four unaffected early bundles that were reused after their original artifact hashes and reconstructed source views matched. The archived recent bundles also passed the source-view check. The final expanded-fifteen feature audit found 480 missing three-point percentages in raw-box features and zero in the Skills features. [Clock policy](expanded-spm-skills-day-policy.md), [cohort and source strata](expanded-rapm-cohort.md)

## Block-cadence possession results

Every comparison within a fold uses the same realized lineups and possession keys. Negative changes favor the first arm. MSE is in squared points per 100 possessions. The primary interval resamples whole games. The archived raw reference reproduced within `1e-6` in every block. The five-season Skills refit was close to the frozen Skills replay, with outer regular MSE difference +0.000256.

| Skills comparison and cohort | Possessions | Δ MSE | Game-cluster 95% interval |
| --- | ---: | ---: | --- |
| Expanded-fifteen minus matched-ten, 2021–23 regular | 418,731 | −0.286 | [−0.396, −0.184] |
| Expanded-fifteen minus matched-ten, 2023–24 regular | 210,324 | −0.419 | [−0.550, −0.291] |
| Expanded-fifteen minus matched-ten, 2024–25 regular | 208,155 | −0.404 | [−0.538, −0.275] |
| Expanded-fifteen minus matched-ten, pooled 2023–25 regular | 418,479 | −0.412 | [−0.508, −0.319] |
| Expanded-fifteen minus matched-ten, pooled 2023–25 playoffs | 26,725 | −0.224 | [−0.470, +0.030] |
| Expanded-fifteen minus frozen raw, pooled regular | 418,479 | −0.896 | [−1.775, −0.035] |
| Expanded-fifteen minus frozen Skills, pooled regular | 418,479 | −0.336 | [−0.569, −0.106] |
| Expanded-fifteen Skills minus expanded-fifteen raw, pooled regular | 418,479 | −0.692 | [−1.612, +0.221] |

For the primary Skills comparison, the week-cluster interval is [−0.515, −0.314]. The week interval against frozen raw is [−1.880, +0.122] and against frozen Skills is [−0.607, −0.076]. The last two rows are additional descriptive contrasts. They use the two pinned outer forecasts, verify every scored key, and apply the same 2,000-draw paired bootstrap with seed 169. The direct Skills–raw prior-only contrast was −1.571 MSE [−2.624, −0.458] by game and [−2.662, −0.509] by week, while its paired post-update EI interval spans zero. Better box priors may leave less room for improvement once the fit sees possession outcomes. On these same rows the raw expanded-fifteen vs matched-ten change was −0.249 [−0.359, −0.138].

For Skills, relabeling shared seasons accounts descriptively for −0.252 of the −0.412 MSE change. Adding target seasons gives a further −0.160 [−0.222, −0.099]. The prior-only same-family change was −0.794 [−0.935, −0.657]. Offense-only and defense-only possession deviations give −0.540 and −0.716 in their respective matched comparisons. Both use the full prior, so these are overlapping ablations. Adding 2012–13 increased outer regular MSE by +0.041 Skills and +0.042 raw.

The Skills contrast is larger when at least one player fell outside the feature family's available prior box history. The all-game cold slice is −1.169 [−1.554, −0.777] over 58,485 possessions. All-ten history is −0.284 [−0.364, −0.205] over 386,719 possessions, and all-ten exposure at 1,000 or more is −0.267 [−0.353, −0.178] over 281,095 possessions. The corresponding raw deltas are −0.625, −0.178 and −0.203. The history flag is feature-specific, so the raw and Skills cold slices differ in membership. The saved reports carry the remaining exposure and intercept-fallback slices.

## Opening player agreement

The same 1,829 K0 player-seasons from 681 players entered all comparisons. These outcomes are frozen opening-season RAPM surrogates. Expanded-fifteen minus matched-ten Full RMSE increases for Skills were +0.0594 [0.0506, 0.0675] offense, +0.0118 [0.0079, 0.0157] defense and +0.0594 [0.0479, 0.0700] total, with player-cluster intervals. The equivalent raw numbers were +0.0574, +0.0153 and +0.0597. In Skills, as in raw, the offense gap is much larger than the defense gap. The per-fold artifacts include Full, Zero, Mean and One-stat RMSE, MAE and bias, along with minutes and age slices when the age parent exists.

| Descriptive K0 slice | Raw player-seasons | Raw Δ total RMSE | Skills player-seasons | Skills Δ total RMSE |
| --- | ---: | ---: | ---: | ---: |
| High shot volume, at least 15 FGA per 36 minutes | 381 | +0.1015 | 365 | +0.0975 |
| No observed prior box season | 254 | −0.0110 | 254 | −0.0110 |
| 1–3 observed prior box seasons | 685 | +0.0790 | 685 | +0.0654 |
| 8 or more observed prior box seasons | 398 | +0.0606 | 398 | +0.0723 |
| Lower label exposure, 250–999 | 432 | +0.0996 | 432 | +0.0845 |
| Higher label exposure, 2,000 or more | 965 | +0.0308 | 965 | +0.0369 |

Experience is observed history, left-censored at 2001–02. The larger declines among high-volume shooters and lower-exposure labels indicate where the prior diverges most from the current K0 estimates. The forecasts and the K0 agreement measure different outcomes. The largest possession gains appear with sparse lineup history even as the full player cohort's K0 agreement falls, especially on offense.

## Daily EI and pregame outcomes

Each replay froze 414 dates across the two outer seasons, with pregame rows on 413 dates and canonical possessions on 412. The same-day EI update uses a strict earlier-date possession cutoff and the fixed W2 fit. The pregame replay uses #129's frozen earlier-season calibration, box-based projected minutes and team-only daily baseline. The raw replay reproduced the frozen possession and team forecasts. The Skills replay reused those digest-pinned reference arrays. The regular schedule contains 418,479 eligible realized-lineup possessions and 2,455 independently keyed pregame games. All cadence results are descriptive and retrospective.

| Daily comparison, pooled regular | Δ possession MSE [game 95%] | Δ pregame margin RMSE [game 95%] | Δ win log loss [game 95%] |
| --- | --- | --- | --- |
| Raw expanded-fifteen minus raw matched-ten | −0.220 [−0.297, −0.142] | −0.0037 [−0.0067, −0.0007] | −0.000144 [−0.000296, +0.000012] |
| Skills expanded-fifteen minus Skills matched-ten | −0.331 [−0.414, −0.247] | −0.0052 [−0.0086, −0.0018] | −0.000175 [−0.000347, −0.000002] |
| Raw expanded-fifteen minus frozen raw | −0.145 [−0.339, +0.049] | −0.0012 [−0.0069, +0.0047] | −0.000047 [−0.000383, +0.000307] |
| Skills expanded-fifteen minus frozen raw | −0.338 [−0.981, +0.284] | −0.0122 [−0.0307, +0.0051] | −0.000139 [−0.001187, +0.000857] |
| Raw expanded-fifteen minus daily team rating | — | −0.0017 [−0.1054, +0.0974] | −0.001524 [−0.007252, +0.004076] |
| Skills expanded-fifteen minus daily team rating | — | −0.0126 [−0.1168, +0.0826] | −0.001616 [−0.007196, +0.003899] |

The week intervals for margin RMSE versus matched-ten were [−0.0068, −0.0006] raw and [−0.0084, −0.0019] Skills. The Skills win log-loss week interval [−0.000356, +0.000012] spans zero. Skills possession changes versus matched-ten favor expansion in both regular seasons (−0.368 and −0.294), with inconclusive playoff ΔMSE of −0.195 [−0.433, +0.059] over 26,725 possessions. Raw margin RMSE versus the incumbent shifted from −0.0103 in 2023–24 to +0.0080 in 2024–25. Skills margin RMSE versus the incumbent moved from −0.0025 to −0.0219, with both game intervals spanning zero. Skills matched-five had lower pooled pregame RMSE and log loss than Skills expanded-fifteen by 0.0028 and 0.000266 respectively, a descriptive check with no registered interval for that pair.

Calibration slopes were 1.256 raw expanded, 1.244 Skills expanded, 1.252 frozen raw and 1.165 team rating, with negative intercepts between −0.092 and −0.083. The slopes exceed one under the fixed calibration. The same models had Brier scores 0.210505, 0.210504, 0.210532 and 0.211309. The pregame replay isolates differences in SPM training under daily updates. The separate 2025–26 comparison will test daily possession updates against the frozen box-only benchmark. [#166](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/166)

## Replay pins

The Skills fit producer was `933151f3d0e6f13a8ea0cc0aff1c635de4dc55f8`, the block scorer was `890b2848a816ac4cf3c59be644b47eea7dfdf4c9` and the daily producer and scorer were `3d8257cc60e8885ec8cf2fc057e1c195e228856c`. Protocol SHA-256 `3130b68f7a9022d1fb33e0bbcfe5cec06fba25eeec5149f141d66247ff4f46da`. Skills clock policy SHA-256 `4f880b41922359158ca8b9651b40769686005d2636e8e331a1e448260922848f`.

| Private artifact under `data/processed/spm/issue-169-v1-006fcfd` | SHA-256 |
| --- | --- |
| `skills-day-v1/pins.json` | `409d512fce223f0a738f9ba0143b792e40998a04ecafb4150d251ea8c87935a6` |
| `k0-skills.json` | `775e65f0c20c2d94e104f07fab2367fab0c3da712b3e3dc04e9c518ca82e1845` |
| Skills development block manifest | `19d54336a2dce5082b68cdb9ef2fb7fb2f461216c8a9fab57cfff775bbf94a7a` |
| Skills development block score | `ffc702be341dd15ea61f931a16de38712d5122a99969f3cfec24fbc054d054cf` |
| Skills outer block manifest | `290e11052bd4663924c08a97f44e05cf8bf827b7614d72f7fd5f901ccc562814` |
| Skills outer block score | `43bfb3e98077272cb0a107e0083364c0d435e594287d8cfe8c4159946d8eaf34` |
| `evaluation-890b284/outer-additional-pairs.json` | `caf51388829f3e9dc4127a78681676afc2e47bf8459b7dda767f8a052bdfe7c5` |
| Raw daily manifest | `84cd5da34c977791ffebadc5d2bfeafeb43f3d339ee20f17c46d8caf9ab1b730` |
| Raw daily score | `5b04f5ba21131e22f7d12872aa0caca51cb60f7d5cc968f7486d2d443f4c7ab1` |
| Skills daily manifest | `8a25170268c2135d2a827896a6062795140ce0579cc9cfab76e859a8a37617f6` |
| Skills daily score | `b7eea40386de08f051968d536c5fd0f1311fab762489a983fbe5a9acc0268c97` |

Block artifacts are in `evaluation-890b284/skills/{development,outer}`. Daily artifacts are in `daily-3d8257c/{raw,skills}`. Each day has a receipt binding its forecast arrays to the exact mode, producer and parent fit pins. The aggregate scorer verifies the complete calendar and all keys before reading outcomes.
