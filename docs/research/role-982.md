# Can box-score roles and lineup results improve JALEN player ratings?

**Original method, Experimental results.** December 26, 2026.
`retrospective_exposed`, `prospective_claim: false`.
[Issue #982](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/982) ·
[Locked protocol and development choices](role-982-protocol.md) ·
[Full results, input and output hashes](role-982-results.json)

**Keep JALEN v1.** In the two later seasons the rebuilt ratings effectively tied
v1 on possessions and lost 0.023 points of margin RMSE with the same projected
minutes. Both intervals include zero. The [predefined screen](role-982-protocol.md#paired-tests)
required lower pooled error on both tests, a negative upper confidence limit
on possessions and no season with higher possession error. The model missed
all three requirements. It stays offline.

## What the ratings measure

Each player's offense and defense have two parts.

1. **Box estimate.** Learn how players with similar prior roles performed in
   lineups. One ridge regression estimates separate offensive and defensive
   coefficients from signed lineup sums of 89 features. Inputs include creation,
   shooting, rebounding, workload, changes in minutes and gaps between games.
   Learn the coefficients from completed seasons only. Refresh each player's
   inputs from dates before the game.
2. **Lineup adjustment.** Starting in 2010–11 a daily Gaussian filter attributes
   the remaining variation to offensive and defensive player effects. It keeps
   the covariance between players and adjusts for game state. Short careers and
   changes in minutes increase the variance allowed for drift. Team effects
   have zero variance. No JALEN rating, market price or outside player rating
   enters either step.

The [estimator](../../src/bil/models/role_982.py) centers both parts across
the players in each snapshot. Offense measures points added per 100 possessions.
Positive defense means points prevented, so the two add to net. Standard deviations
include the covariance of offense and defense for net, conditional on the box
estimate. They omit uncertainty about that estimate, the chosen settings and
the model itself. They have no demonstrated coverage for individual talent.

## How the player estimates compared

Lower RMSE is better. Differences are adaptive minus v1 players. The paired 95%
intervals use 10,000 draws of Monday–Sunday weeks, seed 535. The later pool
combines 25 weeks from 2025–26 with 10 from 2026–27 through December 23.
Development covers 2020–21 through 2024–25 and informed model selection.
Previous projects had already used both later seasons. The intervals condition
on the selected models and exclude selection uncertainty.

### Actual points on subsequent possessions

Each possession gets equal weight. For this test only, use the **realized**
players on each side, weighting segments by their share of each possession.
Predict actual points times 100 with the pregame ratings, an intercept and
eight pre-possession controls. Each arm's slopes use earlier seasons only.
Scoring two points on one possession counts as 200 on this scale. This tests
lineup information conditional on who played. It cannot establish individual
causal effects.

| Sample | Games | Possessions | v1 players | Adaptive | Difference [95% interval] |
| --- | ---: | ---: | ---: | ---: | ---: |
| Development | 5,917 | 1,170,585 | 118.44911 | 118.43982 | −0.00929 [−0.01287, −0.00574] |
| 2025–26 | 1,216 | 242,397 | 118.87355 | 118.87056 | −0.00299 [−0.01572, +0.01033] |
| 2026–27 to Dec 23 | 441 | 86,559 | 119.38271 | 119.39134 | +0.00863 [−0.00477, +0.02148] |
| **Later pool** | **1,657** | **328,956** | **119.00774** | **119.00782** | **+0.00008 [−0.01004, +0.01048]** |

- Holding both player slopes at one gave a pooled difference of +0.00125
  [−0.00881, +0.01158].
- In 234,531 later possessions involving at least one player with under 2,500
  earlier box possessions the difference was −0.00339 [−0.01524, +0.00821].
  It changed from −0.00776 last season to +0.00924 this season. The subset
  includes veterans on the court with those players.

### Pregame home margin

Each game gets equal weight. Both player-only arms use the same rebuilt T−30
minutes and [weekly five-feature regression](../../src/bil/evaluation/readable_975.py),
fit separately on strictly earlier weeks. Both omit team effects. The **full v1**
column is the separate production replay with team and context signals. Its
difference from the player-only forecasts cannot be attributed to talent alone.

| Sample | Games | v1 players | Adaptive | Difference [95% interval] | Full v1 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Development | 5,995 | 13.40648 | 13.41078 | +0.00430 [−0.01812, +0.02662] | 13.35598 |
| 2025–26 | 1,225 | 14.00275 | 14.01778 | +0.01503 [−0.04174, +0.07377] | 13.85880 |
| 2026–27 to Dec 23 | 451 | 14.12740 | 14.17352 | +0.04612 [−0.05049, +0.12635] | 14.17369 |
| **Later pool** | **1,676** | **14.03640** | **14.05986** | **+0.02346 [−0.02551, +0.07137]** | **13.94423** |

Against full v1 the pooled difference was +0.11563 [+0.04542, +0.19068].
In an additional sensitivity check after grading, dropping each of the 35
weeks in turn from the saved errors left the player-only margin difference
positive every time (+0.01413 to +0.03440). The possession difference changed
sign (−0.00213 to +0.00238). These overlapping samples are descriptive.

## Which changes helped?

Each row compares the locked model with a version missing one component.
Negative differences favor the full adaptive model. These later-season checks
are explanatory and had no role in selecting a replacement.

| Removed component | Possession RMSE difference [95% interval] | Margin RMSE difference [95% interval] |
| --- | ---: | ---: |
| Lineup adjustment (box only) | −0.00831 [−0.01351, −0.00302] | −0.04750 [−0.09239, −0.00277] |
| 51 additional role and activity features (38 left) | −0.00505 [−0.01110, +0.00142] | −0.03838 [−0.07857, −0.00191] |
| Player-specific drift (common rates) | +0.00025 [−0.00020, +0.00069] | +0.00194 [−0.00126, +0.00528] |

Lineup information helped relative to the box estimate alone, mostly in
2025–26. In the short current season that comparison reversed on both measures.
The added role features helped pooled margin forecasts. Allowing players to
change at different speeds gave no clear benefit. The multiple comparisons
and short second season limit how well these findings may generalize.

## Coverage and reproducibility

- The December 25 M15 recovery run (`nightly-20261225T172921Z`) supplied
  5,563,144 panel possessions starting in 2003–04, including available playoffs,
  plus 796,784 box appearances starting in 1996–97. The [protocol](role-982-protocol.md)
  describes the training target and leverage weights. The 2018–19 and 2019–20
  seasons warm up the comparisons. There are 867,720 private player rows on
  1,333 pregame dates. Only earlier dates can enter a snapshot. Revised history
  assumes earlier games were available and cannot establish actual receipt times.
- Both tests use the same daily player pool. Missing players get the 15th
  percentile for that side and arm. At least one player needed this fallback
  on 4,799 possessions in 2025–26 and 2,605 in 2026–27 (2.25% combined).
  Projected rotations needed it for only 0.40 of 804,480 player-minutes,
  all in one 2026–27 game. Realized and projected lineups differ.
- The [#974 replay](pressure-974.md) supplies the shared calendar, rotations
  and v1 comparisons. Of 452 current regular-season finals, 451 had forecasts
  and 442 had panel data. The panel includes 194 possessions from game
  0022600189 with no forecast, leaving 441 paired games.
  Ten forecast games have no panel, including 0022600432. Use
  its schedule-confirmed −8 margin in place of −11. In 2025–26 nine forecast
  games lack panel data. All such games still count for margins.
- The design was committed at `151887c2` before fitting. The final settings and
  [source](https://github.com/andrewcukierwar/basketball-intelligence-lab/tree/0351fc110f05a6f91adfc227ff4262f28c452655)
  were locked at `0351fc11` before later scoring. The longer run reproduced all
  seven development snapshot files and ten prediction files byte for byte.
- Additional private checks used the saved player estimates. Sparse matrices
  of lineup shares and a QR factorization of the earlier-season regressions
  reproduced every later calibrated possession prediction across all five
  arms. An augmented least-squares calculation agreed on all 7,671 adaptive
  margins and all four player controls in both later seasons. Discrepancies
  were below 1e−9. Resampling weekly error totals by draw counts agreed on
  all RMSEs, paired differences and interval endpoints within 1e−9.

For a private replay, use a clean checkout of the locked commit. Set `W` to the
pinned #974 copies of `shared.pkl`, `schedule.parquet`, `ratings.parquet` and
`joint.json`, `P` to the run's `season/panel-cache-v2`, `LOGS` to the matching
private v3 night's `logs.pkl` and `OUT` to an empty private directory. Use only
trusted local copies. The [fit driver](../../src/bil/evaluation/role_982_fit.py)
checks the input digests. These runs used Python 3.14.3, NumPy 2.5.5, SciPy
1.18.1, PyArrow 26.0.1 and DuckDB 2.0.1. Byte identity can depend on the build.

```sh
umask 077
export PYTHONPATH="$PWD/src"
export OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
python -m bil.evaluation.role_982_fit "$W" "$P" "$LOGS" "$OUT/frozen-dev"
python -m bil.evaluation.role_982 "$W" "$P" "$LOGS" "$OUT/frozen-dev" "$OUT/grade-frozen-dev"
python -m bil.evaluation.role_982_fit "$W" "$P" "$LOGS" "$OUT/frozen" --later
python -m bil.evaluation.role_982 "$W" "$P" "$LOGS" "$OUT/frozen" "$OUT/grade-frozen" \
  --compare-dev "$OUT/grade-frozen-dev"
```

The [scorer](../../src/bil/evaluation/role_982.py) writes `report.json` beside
the private predictions. It labels seasons by start year and lists the order
of the lineup coefficients under `arms`. Only aggregate results and digests
are checked in. The published ratings, live forecasts and recorder are unchanged.
