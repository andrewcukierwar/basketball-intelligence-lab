# Lagged rebounding in the defensive box prior (#288)

**Decision.** Retain box defense. The added rebound features did not meet the predeclared target-error screen. No possession evaluation or candidate promotion followed. The [registered pilot](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/288#issuecomment-7325655108) uses exposed historical targets and is separate from the frozen #221 comparison and the EPM readiness gates.

## Design and lineage

Use only the #168 matched-five latest K365 target vintages and #257's preceding completed regular-season box and tracking aggregates. The 2021–22 and 2022–23 folds each train on earlier closes only. All eligible targets have at least 250 possessions in both roles. The model uses the four #30 defense box feature definitions, the registered 0.05 penalty, and defensive possession exposure weights. The augmented and matched box models train on identical complete keys. On unsupported evaluation keys the candidate uses the full-box prediction exactly. This is a retrospective test of a K365 target surrogate with shared historical fit windows across vintages. It does not measure independent possession outcome error.

The two added features are adjusted chances per 36 official box minutes and adjusted defensive conversion shrunk with 50 chances of prior exposure at the lagged season's pooled rate. The opportunity numerator counts recorded tracking chances after deferrals. The official minutes denominator does not assume uniform tracking coverage. Unavailable or inconsistent counts fail eligibility. The data contain no separate contested chance denominator. [Source audit](tracking-aggregate-preflight.md) · [Target receipts](expanded-rapm-modern-receipts-v1.json)

| Frozen fold | Forecast SHA-256 | Independent witness |
| --- | --- | --- |
| 2021–22 | `93e5cc13afd00c0a5a64a8a32d1077bed7b031ca3f8ef9112545d35a5172b5e9` | [December 1 21:04:13 UTC](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/288#issuecomment-7325696363) |
| 2022–23 | `b6f06b1a8a57a82ce4eeee46d42aa83f28475a6ba8684567ee1ee741edc9c83c` | [December 1 21:04:56 UTC](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/288#issuecomment-7325714262) |

An independent pre-fit review identified that the earlier draft buffered both folds before saving the first freeze. The executed runner fits a single fold per call. The 2021–22 receipt was published before 2022–23 training could use the earlier target, and both receipts were published before a separate scorer opened the held-out scores. These are experiment chronology witnesses, distinct from historical pregame data-availability evidence.

## Results

Defense target RMSE is in points per 100 possessions. Deltas are augmented minus the listed comparator, with paired 95% whole-player intervals from 2,000 resamples.

| Fold and comparison | Keys | Box RMSE | Augmented RMSE | Delta and interval |
| --- | ---: | ---: | ---: | --- |
| 2021–22, all keys vs full box | 478 | 1.04458 | 1.04342 | −0.00116 [−0.00555, +0.00322] |
| 2022–23, all keys vs full box | 456 | 1.02211 | 1.02125 | −0.00087 [−0.00468, +0.00299] |
| Pooled, all keys vs full box | 934 | 1.03367 | 1.03266 | −0.00102 [−0.00439, +0.00224] |
| Pooled, supported keys vs matched box | 786 | 1.05218 | 1.05107 | −0.00110 [−0.00492, +0.00291] |

The 148 unsupported keys retained exact box predictions. Pooled full-key MAE changed from 0.81383 to 0.81293, while the later fold's MAE worsened from 0.80395 to 0.80634. The candidate failed its positive-evidence screen even on the supported cohort. These results leave strict timing and possession prediction untested rather than treating lagged totals as dated tracking observations.

The private run is stored in `data/processed/rebound-prior-pilot-288`. Both model manifests, forecast CSVs and score JSON repeated byte for byte. A separate DuckDB key join and row-level player bootstrap reproduced all six point estimates and intervals within `1e-12`. Score SHA-256 `79c715c9c33d7ab41907504b5578075c7be455d7d6202385bdae2db499b66c2b`.
