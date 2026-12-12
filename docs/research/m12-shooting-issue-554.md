# Shot mix, conversion and eFG% (#554, M12.4.3)

Parent #48. Implementation: `src/bil/models/m12_shooting.py`
(`m12-shooting-issue-554-v1`), tests `tests/test_m12_shooting.py` (19 tests).
Evidence class: **retrospective proxy development replay** on pinned private
artifacts. Historical `observed_date` values in the #485 pin equal
`game_date` (0 rows differ in the loaded pin), so nothing here is witnessed
pregame availability and no adoption claim is made. No frozen or shared
module was modified; no outcomes were used to tune any rule.

**Verdict (credible negative).** Lagged team chart rates are already near the
ceiling of what strictly-prior aggregates carry. The blended
offense+opponent-defense `combined` arm does not beat lagged team rates on
game eFG% absolute error in either pooled development fold or pooled Gold
(dev pooled −0.11%, week interval spans zero; Gold pooled +0.04%, spans
zero; a single Silver season shows −0.37% with an interval just below zero,
below the contract's 1% practical floor). `mix_only` is significantly worse
in pooled Gold, `conversion_only` is neutral everywhere, and the #485
expected-points arm (`combined_xfg`) is worse in every slice with pooled
week intervals entirely above zero. Shot-level zone probabilities improve
microscopically under blending (mix log loss −0.001 to −0.002), but that
does not convert into eFG% accuracy, dominated in these folds by a
−3 to −5 percentage-point underprediction of rim/midrange conversion from
the unweighted expanding window. Keep the measurement layer and the named
fallbacks for #556; do not adopt any candidate channel from this evidence.

## Keys, clocks and provenance

- Shared key `(game_id, team_id)`, regular season `002` only, with opponent
  from the box/chart pairing. Daily origin is Eastern midnight on
  `game_date` (`bil.evaluation.eligibility.eastern_origin`); a prior game
  contributes only when `game_date < target game_date` **and**
  `observed_date < target game_date`. Same-day games are invisible to each
  other (current-day mutation proof in the tests).
- Hash verification is fail-closed and precedes any read of file contents:
  for each of the 19 `#485` seasons the shot file's SHA-256 must equal its
  feature-manifest `outputs.shot.sha256`, and that manifest's
  `pilot_manifest_sha256` must equal the registered `season_sources()`
  lineage (`bil.models.lebron.luck`). For boxes, the snapshot and team-log
  SHA-256 come from the existing `BOX_PINS` table in the same module
  (2003–2025); a filename is never treated as a pin. All 19 chart hashes,
  all 23 box team-log hashes and all pilot lineages verified on the pinned
  artifacts used below.
- #485 expected-points timing: a season-`S` shot's `xfg`/`xpts` was fit only
  on prior regular seasons observed before July 1 of `min(S, 2023)`. Prior
  games' expected points are therefore strictly earlier-only, but the model
  is frozen before season `S` and stale for 2023+ (training capped
  2023-07-01). The adapter zeroes a season's xFG sums if its manifest
  `training_before` violates that rule (never triggered on this pin), and
  current-game xFG/location never enter the pregame path. 2004–05 has no
  xFG parent (all-null), diluting expanding-window xFG coverage below 95%
  for most evaluated rows.

## Frozen model

Zones (location-based, from the chart zone string): `rim` = Restricted
Area; `midrange` = In The Paint (Non-RA) + Mid-Range; `three` = the three
chart three zones; `unknown` = null/Backcourt/any other zone, plus
chart-unmatched attempts (null made/three in early seasons, 458 rows in
2008–2017 training data, 12 in evaluated seasons). Team heaves
(`shot_class=team_heave`, 1,088 regular-season rows in 2025–26 Silver only)
are not box attempts: they are counted separately and excluded from every
denominator. All other attempts stay in mix denominators, including
unknown-outcome attempts, which stay out of conversion denominators only.

Each group component (league, team offense, opponent defense) estimates mix
shares, conditional conversion and within-zone three fraction with empirical
shrinkage toward the lagged league component at fixed pseudo-attempts
(mix 250, conversion/three/xFG 100). `combined` is the equal-weight average
of shrunk team and opponent components; `combined_xfg` blends combined
conversion 50/50 with shrunk prior mean-xFG (`xpts`/`xfg` aggregates).
Arms: `lagged_league`, `lagged_team`, `mix_only` (combined mix + league
conversion), `conversion_only` (league mix + combined conversion),
`combined`, `combined_xfg`, and box-only fallbacks
(`box_only_lagged_league/team/combined` from lagged two/three box counts,
twos split by the league-chart rim fraction). If no league chart exists,
chart arms fall back to their box counterparts with a flag; if no prior
history exists at all, a flagged frozen default is issued. Shares are
renormalized to sum to one, conversion is clipped to [0, 1], and predicted
eFG% is reconstructed as made-two rate + 1.5 × made-three rate per attempt
(invariant-checked; failure raises). The predictions CSV contains **only**
pregame fields — key, cutoff, flags, prior attempts, and per arm `pred_efg`,
`made_two_rate`, `made_three_rate`, `pred_3pa_share` (plus combined zone
mix/conversion) — so #556 can rebuild expected counts as `attempts × rate`
with no grading input. Actuals exist only in the scorer (`score_prediction`)
and in aggregate reconciliation counts.

## Results (identical keys, fallback included)

Primary metric: absolute eFG% error per team-game vs box
`(FGM + 0.5·3PM)/FGA`, all 2,460 box team-games per season scored including
chart-missing games (22/44/24/50/18 per season 2021–22…2025–26).
Uncertainty: paired Monday–Sunday Eastern-week bootstrap, 10,000 draws,
seed 535 (whole-game sensitivity for the primary contrast). Deltas are
candidate − control, lower is better.

| Slice | lagged league | lagged team | mix only | conv only | combined | combined xFG | box team |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2021–22 | .05698 | .05678 | .05688 | .05686 | .05673 | .05705 | .05743 |
| 2022–23 | .06026 | .06047 | .06036 | .06030 | .06039 | .06090 | .06151 |
| Dev pooled | .05862 | .05862 | .05862 | .05858 | .05856 | .05898 | .05947 |
| 2023–24 Gold | .06030 | .06004 | .06034 | .06012 | .06013 | .06084 | .06124 |
| 2024–25 Gold | .05823 | .05794 | .05824 | .05790 | .05789 | .05853 | .05916 |
| Gold pooled | .05926 | .05899 | .05929 | .05901 | .05901 | .05969 | .06020 |
| 2025–26 Silver | .05769 | .05772 | .05765 | .05755 | .05750 | .05810 | .05889 |

Primary paired deltas (`combined − lagged_team`, relative): dev pooled
−0.11% [−0.00023, +0.00011]; Gold pooled +0.04% [−0.00012, +0.00017];
Silver −0.37% [−0.00041, −0.00001] (whole-game [−0.00042, −0.00001]).
Whole-game intervals agree with week intervals. None reaches the contract's
≥1% relative reduction with an upper week bound below zero, so every
candidate channel is inconclusive-to-negative under the registered gates;
`mix_only` in pooled Gold is +0.50% [+0.00007, +0.00052] (worse), and
`combined_xfg − lagged_team` is +0.60% / +1.18% / +0.67% in dev pooled /
Gold pooled / Silver with week intervals entirely above zero. Point deltas
of `combined_xfg` over `combined` are +0.0004 to +0.0007 MAE in every slice.

Shot-level probability scores (team-game means over chart-covered games,
2,410–2,438 per season): combined mix log loss beats lagged team by
≈0.001–0.002 in each era (e.g. Gold pooled 1.1315 vs 1.1328) and joint
log loss similarly, while conversion Brier is tied (≈0.233–0.234). Box-only
arms are far worse on shot scores (mix log loss ≈1.18, Brier ≈0.243):
charts carry real zone information, but the marginal team/opponent blending
does not improve eFG%.

Calibration (combined conversion, pred − actual, known-outcome attempts):
rim −4.9pp (dev), −4.6pp (Gold), −5.0pp (Silver); midrange −2.5/−2.9/−2.8pp;
three +0.2/−0.4/+0.1pp; unknown ≈0 in dev/Gold (834/931 attempts) and
−47pp on 28 attempts in Silver (tiny-n, do not interpret). The xFG arm is
worse in the same direction (rim −5.2pp dev). No recalibration was fitted —
calibration is reported conditionally by zone, era and coverage only, per
the falsification rule. Coverage conditionality is degenerate in these
folds: every evaluated row has ≥10,000 prior team chart attempts, so the
box fallback never triggers outside the synthetic tests (flag counts are
empty); team xFG coverage sits in the 50–95% bucket except 388 Silver
team-games ≥95%, with similar gaps either way. Chart↔box reconciliation on
covered team-games is essentially exact (season chart-minus-box FGA:
0, −3, +2, +1, −1), so the negative result is not explained by excluding
unmatched attempts: the unknown share in evaluated seasons is ≤0.5% of
attempts and primary scoring uses complete box denominators.

## Falsification outcome

Keep only supported channels: **none of mix-only, conversion-only,
combined, or the xFG channel is supported** as an adoption candidate under
the contract gates. The measurement layer (keyed predictions, invariants,
box fallback, scorer) is retained for #556 reuse. A recency-weighted
expanding window is the obvious follow-up hypothesis for the rim/midrange
underprediction, but registering it now would be tuning on these exposed
outcomes; it needs its own frozen protocol on uninspected data.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2
"$ROOT/.venv/bin/python" -m pytest tests/test_m12_shooting.py -q
"$ROOT/.venv/bin/ruff" format src/bil/models/m12_shooting.py tests/test_m12_shooting.py
"$ROOT/.venv/bin/ruff" format --check .
"$ROOT/.venv/bin/ruff" check src/bil/models/m12_shooting.py tests/test_m12_shooting.py
PYTHONPATH=src "$ROOT/.venv/bin/mypy"
"$ROOT/.venv/bin/python" -m bil.models.m12_shooting \
  --data-root "$ROOT/data" \
  --output /tmp/m554-shooting/evidence.json \
  --predictions-output /tmp/m554-shooting/predictions.csv
```

The CLI hash-verifies every chart and box file before use, streams chart
rows through DuckDB (2 threads), and writes the evidence JSON plus the
pure-pregame predictions CSV only to paths that must not already exist,
outside the repository. Verified run used for the numbers above: 19s wall,
456 MB peak resident (2 threads), 12,300 prediction rows, rerun
byte-identical in all scored fields.

## Limitations

- Retrospective proxy only; `observed_date = game_date` throughout the pin.
- Unweighted expanding priors since 2004 lag conversion drift (the
  rim/midrange gaps above); no recency weighting was tuned or applied.
- Coarse zones merge paint-non-RA with midrange and corner with
  above-the-break threes; documented frozen tradeoff, anomalies absorbed by
  empirical within-zone three fractions.
- Silver unknown bucket rests on 28 known-outcome attempts.
- Fallback paths are exercised only by synthetic tests; they never trigger
  on the pinned folds.
- Playoffs/play-in are out of scope (002 only); 2026–27 was not read.
