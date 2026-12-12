# Shot mix, conversion and eFG% (#554, M12.4.3)

Parent #48. Implementation: `src/bil/models/m12_shooting.py`
(`m12-shooting-issue-554-v1`), tests `tests/test_m12_shooting.py` (24 tests).
Evidence class: **retrospective proxy development replay** on pinned private
artifacts. Historical `observed_date` values in the #485 pin equal
`game_date` (0 rows differ in the loaded pin), so nothing here is witnessed
pregame availability and no adoption claim is made. No frozen or shared
module was modified; no outcomes were used to tune any rule.

Amended after review of `da00d5f`: the original near-ceiling / credible-negative
framing is withdrawn. Every original arm uses an **unweighted expanding window
back to 2004**, which is badly biased in these folds (eFG bias −3.3 to −3.5pp
pooled, 3PA-share bias −11 to −13pp; measured table below). A simple
strictly-prior-season box control (added as an exploratory diagnostic, original
arms unchanged) is 8–14% better on eFG MAE in every slice and is retained as
the stronger incumbent control for #556. All conclusions below are restricted
to the tested history specification (unweighted expanding since 2004 for the
original arms; single prior season for the new controls); nothing here speaks
to recency-weighted or other history specifications, which remain untested.

**Verdict (restricted to the tested specification).** Under unweighted
expanding history since 2004, the blended offense+opponent-defense `combined`
arm does not beat lagged team rates on game eFG% absolute error in pooled
development or pooled Gold (dev pooled −0.11%, week interval spans zero; Gold
pooled +0.04%, spans zero; Silver −0.37%, interval just below zero but below
the contract's 1% practical floor). `mix_only` is worse in pooled Gold,
`conversion_only` is neutral under this specification, and the #485
expected-points arm (`combined_xfg`) is worse in every slice. All of these
arms are themselves 9–14% worse than the prior-season box league control.
The earlier claim that charts carry zone-mix information beyond boxes is
**retracted**: it rested on all-zone mix log loss, where box arms assign
probability 0 to the unknown zone and were floored at 1e-12 (836–938 floored
shots in pooled slices). On supported zones only, the prior-season control
has the best mix log loss. Conditional conversion Brier (scored separately,
known outcomes only) remains better for chart arms than box arms
(~0.233 vs ~0.241), but that does not rescue eFG% under this specification
because the −12pp 3PA-share bias dominates. Keep the measurement layer, the
named fallbacks and the prior-season controls for #556; do not adopt any
candidate channel from this evidence.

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
  artifacts used below. Limitation: a shot file verified against its own
  sibling manifest proves internal consistency only — that manifest is
  self-referential for the shot digest. The external anchor available is
  the manifest's `pilot_manifest_sha256` against the registered
  `season_sources()` lineage; the evidence JSON also records each
  manifest's own SHA-256 so a reviewer can pin them externally. No
  external registry of audited-manifest hashes exists in this repo.
- Coverage asymmetry: chart seasons present are 2004–05…2010–11, 2012–13,
  2014–15…2016–17, 2018–19…2025–26 (19). Missing from the 2004–2025 span:
  **2011–12, 2013–14 and 2017–18 have no chart season** (box pins exist for
  all three, and for 2003–04). Box fallback history therefore covers
  2003–2025 continuously while chart history has those three gaps; all
  arms are still scored on identical keys because box actuals are complete.
  Chronology mirrors the #537 retrospective rule (`observed_date` strictly
  before the Eastern-midnight cutoff, played date strictly before the
  target date) applied to feature/box rows directly rather than to #537
  manifest entries; box rows carry no `observed_date` in the pins, so
  their eligibility rests on played date alone (retrospective proxy).
- #485 expected-points timing: a season-`S` shot's `xfg`/`xpts` was fit only
  on prior regular seasons observed before July 1 of `min(S, 2023)`. Prior
  games' expected points are therefore strictly earlier-only, but the model
  is frozen before season `S` and stale for 2023+ (training capped
  2023-07-01). The adapter zeroes a season's xFG sums if its manifest
  `training_before` violates that rule (never triggered on this pin), and
  current-game xFG/location never enter the pregame path. The xFG arm uses
  prior mean `xfg` only; `xpts` sums are aggregated into `ZoneCounts` for
  provenance but are **not used in any rate** (earlier wording implying
  otherwise is corrected). 2004–05 has no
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
conversion 50/50 with shrunk prior mean-xFG (mean `xfg` only; `xpts` sums
are carried in `ZoneCounts` but unused in any rate).
Arms: `lagged_league`, `lagged_team`, `mix_only` (combined mix + league
conversion), `conversion_only` (league mix + combined conversion),
`combined`, `combined_xfg`, and box-only fallbacks
(`box_only_lagged_league/team/combined` from lagged two/three box counts,
twos split by the league-chart rim fraction). Exploratory review-prompted
diagnostics (original arms unchanged, no tuning):
`prior_season_box_league` / `prior_season_box_team` use raw two/three rates
from the strictly prior season only (their eFG is exactly that season's
league/team box eFG). Their fallback without prior-season history is the
expanding box league/team arm, then the frozen default, each flagged
(`prior_season_box_*_unavailable`); their per-arm rates are in the
predictions CSV for #556 like every other arm. If no league chart exists,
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

| Slice | lagged league | lagged team | mix only | conv only | combined | combined xFG | box team | PS box league † | PS box team † |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2021–22 | .05698 | .05678 | .05688 | .05686 | .05673 | .05705 | .05743 | .05372 | .05339 |
| 2022–23 | .06026 | .06047 | .06036 | .06030 | .06039 | .06090 | .06151 | .05337 | .05370 |
| Dev pooled | .05862 | .05862 | .05862 | .05858 | .05856 | .05898 | .05947 | .05354 | .05354 |
| 2023–24 Gold | .06030 | .06004 | .06034 | .06012 | .06013 | .06084 | .06124 | .05254 | .05256 |
| 2024–25 Gold | .05823 | .05794 | .05824 | .05790 | .05789 | .05853 | .05916 | .05235 | .05203 |
| Gold pooled | .05926 | .05899 | .05929 | .05901 | .05901 | .05969 | .06020 | .05244 | .05230 |
| 2025–26 Silver | .05769 | .05772 | .05765 | .05755 | .05750 | .05810 | .05889 | .05199 | .05267 |

† Exploratory prior-season controls (review-prompted). Per-season PS-league
MAEs .05372/.05337/.05254/.05235/.05199 reproduce the reviewer's
.0537/.0534/.0525/.0524/.0520. `combined − PS-league`: dev pooled +0.00502
(+9.4%, week CI [+0.00375, +0.00617]); Gold pooled +0.00657 (+12.5%,
[+0.00564, +0.00749]); Silver +0.00551 (+10.6%, [+0.00427, +0.00670]).

Measured biases (pred − actual; expanding arms vs PS league):

| Slice | combined eFG bias | combined 3PA-share bias | PS-league eFG bias | PS-league 3PA bias |
| --- | ---: | ---: | ---: | ---: |
| 2021–22 | −0.0275 | −0.1274 | +0.0051 | −0.0084 |
| 2022–23 | −0.0392 | −0.1071 | −0.0152 | +0.0110 |
| Dev pooled | −0.0334 | −0.1173 | −0.0051 | +0.0013 |
| 2023–24 Gold | −0.0374 | −0.1070 | −0.0024 | −0.0077 |
| 2024–25 Gold | −0.0319 | −0.1257 | +0.0023 | −0.0265 |
| Gold pooled | −0.0346 | −0.1164 | −0.0001 | −0.0171 |
| 2025–26 Silver | −0.0324 | −0.1128 | −0.0036 | +0.0057 |

The expanding window's three-point share (anchored near the 2004–2020
average) trails the evaluated eras by ~12pp; that, plus rim/midrange
conversion drift, is the bias mechanism. It applies to every original arm
(lagged league/team biases are near-identical to combined).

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
2,410–2,438 per season). **Retraction:** the earlier claim that box arms are
far worse on mix log loss (≈1.18 vs ≈1.14) was a floor artifact — box arms
assign probability 0 to the unknown zone, so their ~836–938 floored unknown
shots contribute −log(1e-12) each. The labelled, valid comparison is
supported-zone mix log loss (renormalized over rim/midrange/three, known
outcomes only): dev pooled combined 1.1239, lagged team 1.1245, box team
1.1266, PS-league 1.0930; Gold pooled 1.1185 / 1.1198 / 1.1225 / 1.0885.
The prior-season control has the best supported mix score (its 3PA share is
nearly unbiased), and blending still only improves supported mix by
≈0.001. Conversion Brier is scored separately on known outcomes and remains
better for chart arms (pooled ≈0.233–0.234) than box/PS arms (≈0.241–0.243);
that conditional-conversion edge does not offset the mix-share bias in eFG%.

Chart-supported-only eFG diagnostic (paired, same week bootstrap; the
full-schedule rows above remain primary): `combined − lagged_team` on
chart-covered rows only — dev pooled (n=4,854) −0.00006 [−0.00023, +0.00012];
Gold pooled (n=4,846) +0.00002 [−0.00012, +0.00017]; Silver (n=2,442)
−0.00022 [−0.00041, −0.00002]. Counts and intervals match the full-schedule
result; excluding chart-missing games changes nothing material, which
rules out missing-chart composition as the explanation.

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

Keep only supported channels, restricted to the tested history
specifications: **none of mix-only, conversion-only, combined, or the xFG
channel is supported** as an adoption candidate under the contract gates,
and all are dominated by the simpler prior-season box controls. The
measurement layer (keyed predictions, invariants, box fallback, scorer)
and the prior-season controls are retained for #556 reuse; #556 should
treat prior-season league/team rates as the stronger incumbent control.
A recency-weighted history is the obvious follow-up hypothesis for the
measured biases, but registering it now would be tuning on these exposed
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
rows through DuckDB (2 threads), and prechecks both outputs (existence and
mutual collision) before loading any data. Verified run used for the
numbers above: 22s wall, 503 MB peak resident (2 threads), 12,300
prediction rows; original-arm metrics are identical to the pre-review run.

## Limitations

- Retrospective proxy only; `observed_date = game_date` throughout the pin.
- Conclusions are restricted to the tested history specifications:
  unweighted expanding since 2004 (original arms) and single prior season
  (new controls). Unweighted expanding priors lag era drift badly
  (eFG bias −3 to −4pp, 3PA-share bias ~−12pp); no recency weighting was
  tuned or applied, and no claim is made about other specifications.
- Chart shot-hash verification is self-referential against the sibling
  manifest (external anchor: pilot lineage pin; manifest hashes recorded
  in the evidence JSON for external pinning). Chart seasons 2011–12,
  2013–14, 2017–18 are missing while box coverage is continuous.
- Coarse zones merge paint-non-RA with midrange and corner with
  above-the-break threes; documented frozen tradeoff, anomalies absorbed by
  empirical within-zone three fractions.
- Silver unknown bucket rests on 28 known-outcome attempts.
- Fallback paths are exercised only by synthetic tests; they never trigger
  on the pinned folds.
- Playoffs/play-in are out of scope (002 only); 2026–27 was not read.
