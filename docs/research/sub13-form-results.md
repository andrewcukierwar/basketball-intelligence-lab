# A shooting adjustment did not improve team form

**Stop at development.** On 2,460 previously exposed regular-season games, accounting for unusual conversion on past free throws and threes raised RMSE by 0.0026 vs unchanged Rotation. The point estimate improved in 2021–22 and worsened in 2022–23. Both the adjusted and raw versions missed the benchmark. Keep the [#729 decision](sub13-results.md) and incumbent unchanged.

## What the test isolates

[Issue #734](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/734) holds Return minutes fixed. Both new arms use the same earlier team errors after accounting for projected pregame strength and opponent. Raw uses the observed scoring margin in each past game. Adjusted removes its estimated conversion surprise, holding attempts fixed. Neither arm uses current game shot counts for prediction. See the [prespecified rules](sub13-form-protocol.md) and [aggregate decision](sub13-form-decision.json).

**Experimental.** All 13,208 eligible games including warm history had complete, reconciling historical scoring inputs. Both years retained every one of the 1,230 games. The original development workload summaries and Rotation score dictionaries matched exactly. Bias is forecast minus observed, in points or home-win probability. The logistic intercept and slope describe calibration on each scored sample and never update its predictions.

| Season | Arm | RMSE | Bias | Log loss | Brier | Win bias | Intercept | Slope |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2021–22 | rotation | 13.7732 | 0.682 | 0.60931 | 0.21002 | 0.0223 | -0.112 | 1.025 |
| 2021–22 | raw | 13.7820 | 0.679 | 0.60919 | 0.20996 | 0.0222 | -0.112 | 1.028 |
| 2021–22 | adjusted | 13.7624 | 0.697 | 0.60926 | 0.21001 | 0.0228 | -0.116 | 1.030 |
| 2022–23 | rotation | 12.5592 | -0.237 | 0.63021 | 0.21978 | -0.0189 | 0.118 | 0.855 |
| 2022–23 | raw | 12.5522 | -0.233 | 0.62976 | 0.21954 | -0.0191 | 0.119 | 0.856 |
| 2022–23 | adjusted | 12.5764 | -0.234 | 0.63071 | 0.22009 | -0.0189 | 0.117 | 0.859 |
| Pooled | rotation | 13.1802 | 0.223 | 0.61976 | 0.21490 | 0.0017 | 0.006 | 0.940 |
| Pooled | raw | 13.1814 | 0.223 | 0.61948 | 0.21475 | 0.0016 | 0.006 | 0.942 |
| Pooled | adjusted | 13.1827 | 0.232 | 0.61999 | 0.21505 | 0.0020 | 0.003 | 0.945 |

## Decision

Intervals below are for RMSE differences. The first arm minus the second is negative on improvement. Resample whole Monday–Sunday clusters with all their games, including partial schedule weeks at season edges. There were 25 weeks per season. Use 10,000 draws and seed 535. Log loss is a point safeguard.

| Sample | Adjusted − Rotation | Weekly 95% | Adjusted − Raw | Weekly 95% |
| --- | ---: | ---: | ---: | ---: |
| 2021–22 | -0.0108 | -0.0389, 0.0162 | -0.0196 | -0.0594, 0.0192 |
| 2022–23 | 0.0172 | -0.0014, 0.0349 | 0.0242 | 0.0032, 0.0444 |
| Pooled | 0.0026 | -0.0153, 0.0197 | 0.0013 | -0.0229, 0.0246 |

Adjusted passes the log-loss and both bias limits. It fails the two-season test, the required 0.05 pooled gain and the comparison against Raw. Pooled MSE is **173.784**, 4.784 above 169. This is a development result on a different sample from the three-season stress comparison. No retuning, new stress forecasts or prospective claims follow.

## Reproduction

Use the [same locked environment and private paths](sub13-review.md#reproduce-725), a clean checkout of `6bc81d2a3b7e465154a06d971cb86446b742623a` for the original digest, and a fresh private output path. The runner uses the pinned #669 ledger and historical #686 boxes. It reads the frozen development record only.

```sh
python -m bil.evaluation.sub13_form_screen --data "$ROOT/data" \
    --ratings "$V2/684/final-r1/ratings.csv" --output "$OUT/form"
```

The decision SHA-256 is `0921f2da5a228155d367c8af32ced347f54940fa4a494dd27bbd4636e48ee245`. It includes the source and private prediction hashes. An alternate calculation grouped the saved rows by ISO year/week and reproduced all nine paired intervals plus margin MSE, bias, log loss and win bias for all nine score blocks within 1e−10. This calculation checks the scoring arithmetic only.
