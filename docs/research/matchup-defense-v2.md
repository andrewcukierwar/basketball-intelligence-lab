# BoxScoreMatchupsV3 defensive features v2 (#486)

Historical results from the original run. See the [December audit and corrected results](m12-data-remediation.md) for the current evidence and artifact paths.

The feature engine is suitable for retrospective diagnostics. No tested block
cleared both the possession and low-minute K0 gates. Keep the frozen #221
box-only defense prior for production comparisons.

## Contract

`bil.features.defensive_tracking_v2` joins each directed source matchup to a
positive-minute defender box game by game, defender, team and opposing team.
The output grain is one defender per game and team. It includes game date,
source tier, pair count, exposure and missingness status. `missing` means no
linked pair, `invalid` means no usable pair exposure, and `zero_exposure`
preserves a real measured zero. Invalid partial possessions do not contribute
to count numerators. The output manifest binds each season to the exact
matchup input and Parquet digest.

`matchup_rates` computes rates on those counts or pooled counts. Difficulty
weights the guarded player's prior offensive rating, usage, and the box
creation proxy `(points + 2 × assists) per 36` by partial possessions.
It also reports a defender-time-weighted alternative. Opponent measures
require 100 minutes of rolling history and use only dates strictly before
the matchup. High usage is at least 25%. Guard, forward and center shares
are conditional on a recorded position, and versatility is one minus the
sum of squared position shares. Position labels cover 62.1–64.8% of
partial possessions. They generally describe starters, so these shares do
not establish whole-game matchup versatility.

The remaining rates cover switches, help blocks and attempts, defended 2P
and 3P volume and conversion, assisted and potential-assisted scoring,
shooting fouls, free throws and turnovers. Each rate keeps its own observed
denominator. A zero or missing denominator yields a missing rate. The
source switch and help-attempt fields are constant in the evaluated files.
Their correlations and incremental value cannot be estimated. The split
3P fields support a future luck study. The screen uses raw conversion.

All delivered seasons are `RETROSPECTIVE`. Historical event dates enforce
strictly earlier game use, and publisher dates refer to rebuilt archives.
Shufinskiy `COMMIT_DATED` evidence dates a repository revision, while
`CAPTURED` requires verified, project-witnessed capture receipts before
the origin. The retrospective builder refuses those two tier labels.
The October 2026 SDV rebuild differs from final Shufinskiy rows in 172 of
1,230 regular-season 2025–26 games. That comparison also found keys added
and removed by revisions. [Revision audit](defensive-tracking-refresh-audit.md)

## Pre-2023 replay

The scorer uses the exact archived #221 box predictions and possession keys.
Four chronological folds score 2019–20 through 2022–23 and use 2018–19 as the
earliest training season. Each increment is a ridge residual against box
defense, scaled by `n / (n + 500)` for a defender's partial possessions
`n`. With zero observed exposure the correction is exactly zero. Court
metrics use points per possession and paired game-clustered intervals.
Opening K0 uses held-out defense RAPM targets and player-clustered intervals.
The low-minute gate requires the upper interval bound to be at most +0.05.

| Block | Regular possession MSE Δ [95% CI] | Playoff possession MSE Δ [95% CI] | Under-15 K0 RMSE Δ [95% CI] |
| --- | ---: | ---: | ---: |
| Difficulty | +0.000170 [+0.000134, +0.000205] | +0.000126 [−0.000096, +0.000353] | −0.00226 [−0.01386, +0.00966] |
| Roles and help | −0.000002 [−0.000006, +0.000002] | +0.000023 [+0.000005, +0.000043] | −0.00311 [−0.00690, +0.00042] |
| Shooting and playmaking | −0.000255 [−0.000292, −0.000218] | −0.000282 [−0.000416, −0.000155] | +0.05044 [+0.02097, +0.07769] |
| Full | −0.000094 [−0.000143, −0.000046] | −0.000098 [−0.000357, +0.000168] | +0.04768 [+0.01831, +0.07655] |

The comparison covers 786,200 regular and 56,266 playoff possessions.
The 1,829 K0 player-seasons include 315 under 15 minutes, 571 at 15–25,
and 659 at 25 or more, with 284 without opening MPG. For the full block,
K0 Δ was −0.00046 [−0.01573, +0.01358] overall, +0.01117
[−0.01794, +0.03954] at 15–25, and −0.03184 [−0.05460, −0.00818]
at 25 or more. The useful possession signal is concentrated in shooting
and playmaking. It does not meet the low-minute guardrail.

Median split-half / adjacent-year correlations were 0.419 / 0.441 for
matchup rating, 0.629 / 0.643 for usage, 0.800 / 0.887 for guard share,
0.339 / 0.379 for position versatility, and 0.050 / 0.065 for raw
defended FG%. Differential stability did not predict model advancement.
The score JSON reports both correlations and common-player sample sizes
for every feature, with null for constant or unsupported series.

```sh
uv run --locked --extra pilot --extra openrapm --extra rapm python -m bil.features.defensive_tracking_v2 \
  --output data/processed/matchups-v2-reviewed --cutoff 2026-07-01
uv run --locked --extra pilot --extra openrapm --extra rapm python scripts/matchup_v2_validate.py \
  --matchups data/processed/matchups-v2-reviewed --output /tmp/matchups-v2-results.json
```
