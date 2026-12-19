# Better minutes explain most of the historical margin gain

**December 19, 2026 · Experimental · [#723](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/723) · #726–729**

**Retain the incumbent.** Rotation with Return reached **13.863 RMSE** on 3,680 exposed NBA regular-season games. It improved on the original ensemble by 0.233. Giving the same projected minutes to that ensemble recovered 0.203. The remaining 0.030 advantage fell short of the [two-control rule](sub13-protocol.md) and its interval includes zero. The 13 target remains **23.177 squared points per game away**, a further 12.06% reduction in MSE. No future games were enrolled. See the [forward decision](sub13-readiness.md).

## What changed

The [review](sub13-review.md) found that the direct model could lose warm history or entire games when supplied sparse injury forecasts. Preserve the full training history. From 2021 on, use [printed reports](sub13-reports-726.md) to forecast 240 minutes per team at T−30. Then fit an earlier-games-only correction for changes in available strength, simultaneous absences and recent opponent-adjusted performance. Details and the superseded first screen are in the [model specification](sub13-model.md). This research leaves #170, #544 and #680 intact.

The corrected [development choice](sub13-development-a1.json) was frozen at 9aabfba before this experiment. The [aggregate stress result](sub13-stress-a1.json) records the source revision, input pins, forecasts digest, complete scores and gates. Development minute summaries matched exactly after extending history. RMSE and log loss matched within 1e−9 for each year and pooled, for B, Minutes and Rotation. The ten-arm replay checked every original arm margin and all 3,680 weighted predictions against #536 before changing minutes. No postgame participants determine the projection pool. Training targets mature under the original one-day lag. Earlier box and report times remain retrospective approximations.

## Final home margin including overtime

Score all 1,230 / 1,225 / 1,225 oriented games in the three seasons on identical keys. Ten games lacking usable home orientation in the source are outside #536. Gold pools the first two seasons. Silver is 2025–26. Combined scores pool squared errors by game. Every retained game has every forecast, including unsupported cases. The half blend and T−90 repeat are fixed descriptive diagnostics.

| Model | 2023–24 | 2024–25 | Gold | Silver | Combined |
| --- | ---: | ---: | ---: | ---: | ---: |
| Rotation + Return | 13.809 | 13.614 | 13.712 | 14.160 | 13.863 |
| Original B | 14.020 | 13.849 | 13.935 | 14.490 | 14.122 |
| B + Return | 13.936 | 13.703 | 13.820 | 14.358 | 14.001 |
| Original ten | 14.005 | 13.863 | 13.934 | 14.414 | 14.096 |
| Ten + Return | 13.812 | 13.696 | 13.754 | 14.166 | 13.893 |
| 50/50 diagnostic | 13.760 | 13.599 | 13.680 | 14.097 | 13.820 |
| T−90 diagnostic | 13.856 | 13.631 | 13.744 | 14.236 | 13.910 |
| Team only | 14.155 | 14.027 | 14.091 | 14.544 | 14.244 |
| ARC | 14.075 | 13.987 | 14.031 | 14.684 | 14.252 |
| BPM | 14.007 | 13.953 | 13.980 | 14.499 | 14.155 |
| PULSE | 14.074 | 14.037 | 14.056 | 14.698 | 14.273 |
| DARKO | 14.080 | 14.042 | 14.061 | 14.729 | 14.287 |
| EI | 14.140 | 14.032 | 14.086 | 14.753 | 14.312 |
| EPM v2 | 14.068 | 13.973 | 14.021 | 14.662 | 14.237 |
| LEBRON | 14.149 | 13.960 | 14.055 | 14.674 | 14.264 |
| OpenRAPM | 14.098 | 13.921 | 14.010 | 14.433 | 14.152 |
| PIPM | 14.441 | 14.278 | 14.360 | 14.990 | 14.573 |
| xPM | 14.099 | 13.880 | 13.990 | 14.511 | 14.165 |

The minutes-only step takes the B head from 14.122 to 14.001. The correction then takes it to 13.863. Minute attribution depends on the model. The +0.203 recovery above holds the original ensemble constant. It does not establish causality or improved player talent estimates. Even the fixed blend missed 13. Selecting it after seeing this table would break the protocol.

## Decision and uncertainty

Signed differences are challenger minus reference. Each 95% interval comes from 10,000 paired resamples with seed 535, recomputing RMSE on each draw. Monday weeks are primary. Whole games are a sensitivity. Both Gold pooled and Silver must pass against both references. Individual seasons and combined results have no vote.

| Sample | Reference | Difference | Weekly 95% | Game 95% |
| --- | ---: | ---: | ---: | ---: |
| 2023–24 | Original ten | -0.196 | -0.374, -0.009 | -0.390, -0.008 |
| 2023–24 | Ten + Return | -0.003 | -0.144, 0.139 | -0.134, 0.131 |
| 2024–25 | Original ten | -0.249 | -0.436, -0.084 | -0.426, -0.069 |
| 2024–25 | Ten + Return | -0.082 | -0.209, 0.036 | -0.211, 0.049 |
| Gold | Original ten | -0.222 | -0.351, -0.097 | -0.353, -0.096 |
| Gold | Ten + Return | -0.042 | -0.137, 0.053 | -0.136, 0.048 |
| Silver | Original ten | -0.254 | -0.382, -0.125 | -0.444, -0.066 |
| Silver | Ten + Return | -0.006 | -0.170, 0.151 | -0.163, 0.151 |
| Combined | Original ten | -0.233 | -0.329, -0.142 | -0.338, -0.127 |
| Combined | Ten + Return | -0.030 | -0.111, 0.053 | -0.108, 0.052 |

| Sample | Weeks | Both teams supported | RMSE | Absolute weekly 95% | MSE − 169 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2023–24 | 25 | 1198 / 1230 | 13.809 | 13.273, 14.360 | 21.692 |
| 2024–25 | 25 | 1211 / 1225 | 13.614 | 12.810, 14.403 | 16.338 |
| Gold | 50 | 2409 / 2455 | 13.712 | 13.232, 14.193 | 19.020 |
| Silver | 25 | 1212 / 1225 | 14.160 | 13.615, 14.678 | 31.507 |
| Combined | 75 | 3621 / 3680 | 13.863 | 13.505, 14.239 | 23.177 |

The challenger clears both margin hurdles against the original reference in both decision cohorts. Against the matched reference the gains are 0.042 and 0.006, below the respective 1% requirements (0.138 and 0.142), with both upper bounds positive. All four comparisons pass support, log loss, margin bias and win bias. Every season here had already been inspected in prior work.

## Error and calibration

The table reports mean signed margin error, mean forecast probability minus home win share, log loss, Brier score and a diagnostic logistic intercept and slope fitted on the scored rows. No refit feeds back into a prediction.

| Sample | Model | MAE | Bias | Win bias | Log loss | Brier | Intercept | Slope |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Gold | Rotation + Return | 10.718 | 0.201 | 0.0108 | 0.58998 | 0.20283 | -0.053 | 0.997 |
| Gold | Original ten | 10.879 | 0.066 | 0.0080 | 0.60163 | 0.20763 | -0.068 | 1.166 |
| Gold | Ten + Return | 10.736 | 0.049 | 0.0078 | 0.59479 | 0.20477 | -0.077 | 1.220 |
| Silver | Rotation + Return | 11.018 | 0.451 | 0.0001 | 0.58134 | 0.19829 | 0.001 | 0.992 |
| Silver | Original ten | 11.257 | 0.342 | -0.0013 | 0.59285 | 0.20326 | -0.023 | 1.172 |
| Silver | Ten + Return | 11.107 | 0.368 | -0.0003 | 0.58466 | 0.19978 | -0.040 | 1.231 |
| Combined | Rotation + Return | 10.818 | 0.284 | 0.0072 | 0.58711 | 0.20132 | -0.035 | 0.995 |
| Combined | Original ten | 11.005 | 0.158 | 0.0049 | 0.59871 | 0.20618 | -0.053 | 1.167 |
| Combined | Ten + Return | 10.860 | 0.155 | 0.0051 | 0.59142 | 0.20311 | -0.065 | 1.223 |

A separate calibration check after locking the decision used the same fixed #570 normal scale of 13.595 for every margin. Central 50%, 80%, 90% and 95% intervals around the challenger covered 51.41%, 79.81%, 89.51% and 94.24% of finals. Nominal 90% coverage was 90.02% on Gold and 88.49% on Silver. These are common-width diagnostics. The actual win probabilities used the earlier-season fit. The [planning script](../../scripts/sub13_planning.py) also emits ten probability bins for each of these arms.

## Workloads and failure slices

Equal weight per team and per game. Each team uses a common union of projected and actual participants, with regulation-normalized realized minutes for grading only. Participation share is the fraction of 240 forecast minutes allocated to players who played.

| T−30 rule | Minute MAE | Minute RMSE | Participation share | Heavy MAE | Unsupported MAE |
| --- | ---: | ---: | ---: | ---: | ---: |
| pure39 | 7.025 | 9.896 | 83.94% | 7.677 | 6.269 |
| out | 5.272 | 7.840 | 94.97% | 5.388 | 5.725 |
| weighted | 5.285 | 7.827 | 95.09% | 5.395 | 5.747 |
| return | 4.891 | 6.983 | 93.11% | 4.849 | 5.710 |

Return cuts workload MAE by 30.4% vs pure39. Status weighting alone puts more minutes on eventual participants. The recently absent, unlisted return assumption can assign too much to players who sit. At T−90 Return MAE is 5.270 with 91.60% participation share and 3,618 supported games. T−30 uses both teams on 3,621 of 3,680. Of 7,360 team forecasts, 49 had missing submissions, 18 had a revised printed tip and two had no game report. All 69 fell back on that side. The other side can still change. Another 619 status rows lacked a usable match. The broader [report audit](sub13-reports-726.md) covers five complete seasons before the orientation filter.

| Combined slice | Games | Original B | Original ten | Ten + Return | Rotation + Return |
| --- | ---: | ---: | ---: | ---: | ---: |
| heavy | 2584 | 14.222 | 14.164 | 13.887 | 13.866 |
| neutral | 4 | 23.471 | 22.381 | 23.591 | 23.795 |
| unsupported | 59 | 16.419 | 16.598 | 15.877 | 15.694 |

Heavy means at least 30 pure39 minutes explicitly Out across both teams. The 59 unsupported games include 13 Silver games with 20.317 challenger RMSE. The four oriented neutral games are too few to support a conclusion. All slice scores are descriptive.

## Closing spread after the decision

The [isolated evaluator](../../scripts/sub13_closing_diagnostic.py) checked both seals, verified #536 keys, dates and margins, then read the pinned [#671](market-odds-history-671.md) closing home handicaps, negating their sign. All keys matched. The close can incorporate later information. It cannot influence any forecast, hyperparameter or decision.

| Sample | Matched | Missing | Challenger | Closing RMSE | Difference | Weekly 95% |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2023–24 | 1230 | 0 | 13.809 | 13.572 | 0.237 | 0.077, 0.401 |
| 2024–25 | 1225 | 0 | 13.614 | 13.509 | 0.105 | -0.054, 0.271 |
| Gold | 2455 | 0 | 13.712 | 13.541 | 0.172 | 0.055, 0.286 |
| Silver | 1225 | 0 | 14.160 | 13.922 | 0.238 | 0.083, 0.395 |
| Combined | 3680 | 0 | 13.863 | 13.669 | 0.194 | 0.100, 0.288 |

Closing RMSE also exceeds 13. This comparison illustrates the difficulty of the target. It gives no bound on irreducible error. No external player rating or price was a label, predictor or selection variable.

## Reproduction and independent checks

Use the [baseline setup and private paths](sub13-review.md#reproduce-725), including the pinned #536 fixture. The #669 ledger must be `full-v6`. Existing public files contain aggregates only. Keep all game rows private.

1. Use the clean scoring revision `165dbd9770111fde3999d02d7dffd83372e1b049` and a new output directory for the first command below. This exact revision matters because the saved commit is part of the decision digest. Use the locked Python 3.14.3 research environment with two numerical threads. Later revisions may reproduce the metrics with a different decision hash.
2. Use the integrated revision for the other three commands on the original bytes. They check the original pins. The scorer derives the selections, validates the fixture and recomputes the decision separately. It uses recorded team-support counts. It does not repeat report extraction or fit a new model.

```sh
python -m bil.evaluation.sub13_stress --data "$ROOT/data" \
    --ratings "$V2/684/final-r1/ratings.csv" --fixture "$OUT/reference" --output "$OUT/stress"
python scripts/sub13_rescore.py --stress "$OUT/stress" --games "$OUT/reference/games.npz" \
    --decision-sha256 4288c84547e69cd0937825ce04d998d84c8b019a454a56fc9c3ba8382145a15a
python scripts/sub13_closing_diagnostic.py --stress "$OUT/stress" --fixture "$OUT/reference" \
    --lines "$ROOT/data/processed/market-eval-671/v2-38e2fde/lines.parquet"
python scripts/sub13_planning.py --stress "$OUT/stress"
```

The stress forecasts SHA-256 was `370929935b32f238d5c5a659e525c8c5cdee82f8cee94e17084f88ed693ba979`. The frozen development SHA-256 was `23eada988d6cd11486b871a111ad5c6bd984f92bea85a29abe87405b140c39cc`. Both predated the closing check. The independent calculation reproduced 95 model-by-sample score blocks, 15 weekly and 10 game comparisons, five absolute intervals, 60 checks and the retain verdict.
