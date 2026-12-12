# Game pace and league level forecasts (#553, M12.4.2)

Parent #48. Implementation: `src/bil/models/m12_pace.py`
(`m12-pace-issue-553-v1`), tests `tests/test_m12_pace.py`.
Evidence class: **retrospective development evidence** on pinned private
artifacts (canonical `season_sources()` cohort, 2004-05…2025-26 with its
documented gaps). Historical publication proxies below are labelled
retrospective; nothing here enrols games or makes a prospective claim.
Contract: [m12-contract.md](m12-contract.md) (#535).

**Verdict (falsification rule applied).** The dated candidate beats the fixed
per-48 comparator by 9–14% pace MAE in every evidence set (Monday-week 95%
intervals entirely below zero), but it does **not** beat simple rolling team
pace: the candidate-minus-rolling MAE point estimate is slightly positive in
every set (+0.01…+0.04) with week intervals covering zero. Per the issue's
falsification rule, **retain the simple rolling estimate**; the candidate's
extra structure (league handoff, opponent adjustment, shrinkage, recent
blend) buys nothing measurable over last-10 team pace. Two further gates
also block any adoption reading: paired target coverage is 88–91% of the
schedule, below the contract's 95% other-outputs gate, so the result is
diagnostic development evidence, not a replacement decision. Downstream,
changing pace and league level together improves regulation-total MAE, but
margin MAE is unchanged in every set (the level alone cannot move a margin
at fixed efficiency deviations — see below), so no margin or talent claim
follows. The matched frozen #536 projected **player** signal (ratings and
projected minutes held fixed) tells the same story even more sharply: in
same true per-48 units (candidate pace vs fixed per-48 pace, both applied
to the reconstructed raw signal), the Gold-pooled pace-only ΔMAE is +0.0001
and Silver −0.0047, both intervals covering zero, and the league level
alone moves margins by exactly zero (see the separate player-signal
section; its totals are unavailable in the #536 fixture).

## Units, target and clock

- **Shared keys** (for reuse by #556): canonical `game_id`, `team_id`s,
  `game_date`, and the forecast origin `cutoff_eastern_midnight` (Eastern
  midnight on `game_date`, ISO with the correct EST/EDT offset).
- **Target (regular `002` only):** a shared game target exists only when
  **both** #552 sides are headline-admitted (`bil.data.pace_four_factors`).
  Its pace is the mean of the two true accepted possession counts over the
  official duration, normalised per 48 regulation minutes:
  `mean_poss * 48 / (48 + 5 * OT periods)`, with OT periods from box minutes
  (48 regulation, 53/58/…). One-sided and missing targets are counted
  separately, never scored, and never enter feature history; estimated or
  reported possessions are never substituted, and stable-RAPM rows are
  never a denominator.
- **League level:** points per possession, possession-weighted
  (`total_pts / total_poss`) over the same verified games.
- **Clock:** strictly earlier played dates only. A game enters history only
  after its full Eastern date passes; same-date games are invisible even
  when played earlier that day (fixture-tested by poisoning same-date and
  future records). This is equivalent at date granularity to #537's
  strict-rolling selection (Eastern cutoff day; played dates strictly
  before the scheduled game; later-row mutation cannot change earlier
  selections): #537 labels these historical pins `retrospective_date_proxy`
  because the pins carry final box dates rather than witnessed
  `available_at` revision clocks, and this module inherits exactly that
  retrospective-proxy status — no witnessed-availability claim is made.

## Controls and the exact #39 unit

Every arm issues a prediction for every scheduled regular game (fallback
included), so all comparisons are on identical keys. Scoring joins to games
with a shared target; the prediction-issuance coverage is 100%.

| Arm | Definition |
| --- | --- |
| `candidate` | Frozen rule below. |
| `fixed_39_per48` | **Primary fixed comparator.** Mean regulation pace48 refit on #39's development games (2021-22, 2022-23), OT-normalised as above, on admitted shared targets: **98.218** (2,212 games). On the development folds this refit is a retrospective in-sample constant (it uses both dev seasons); on Gold/Silver it is frozen before those seasons. |
| `rolling_team` | Simple average of the two teams' last-10-games mean pace48 (strictly earlier; STD → prior → league → fixed fallbacks). |
| `season_to_date` | Average of the two teams' raw current-season means (prior/league/fixed fallbacks). |
| `league_expanding` | Expanding strictly-earlier league mean over the whole loaded history (from 2004-05; dominated by the slow early era, bias ≈ −3.5 — a deliberately naive control, not a primary comparator). |

#39's original unit is preserved, not scored against per-48 targets in its
own unit: averaging the reported box `poss` column over the 4,920 dev
regular-season team-games replicates **99.928 ≈ 99.93 possessions per
team-game** (OT at full duration) — the exact #39 pace. Its per-48 reported
refit is 99.279, about +1.06 above the true-possession refit, matching
#552's convention gap; the primary comparator therefore uses true
possessions so candidate and control share one target definition. The
original 99.93 remains reserved for the original #39 margin control (#535).
Fixed dev league level: **1.1377 points/possession**; dev pace48 SD 4.444.

## Candidate (frozen rule, not tuned on outcomes)

Constants were fixed in code before scoring and were not adjusted after
seeing results:

- **League handoff:** current-season league mean shrunk toward the
  prior-season league mean with a 100-game pseudo-count (the #395
  opening-fortnight lesson: early levels lean on the prior instead of
  chasing the noisy first fortnight), then a 0.2-weight 30-day recent blend
  once ≥20 recent games exist. Prior season = most recent completed season
  with admitted games before the cutoff.
- **Team tendencies:** season-to-date and last-10 adjusted means. Opponent
  adjustment subtracts half the opponent's shrunk deviation from the league
  component (`coef = 0.5`, pace is shared). STD shrinks at 8 pseudo-games
  toward the carried prior deviation (prior-season team deviation × 0.5);
  recent shrinks at 4 pseudo-games toward STD; tendency = 0.5·STD + 0.5·recent.
  Game pace = average of the two teams' tendencies (equivalently league
  component plus half each deviation). Teams with no current-season games
  use the carried prior; teams with no history at all fall back to the
  league component, then the fixed refit — always with a named flag.
- **Interval:** candidate ± 1.645·σ (5th/50th/95th), σ = SD of pace48 over
  strictly earlier prior+current-season games (expanding/fixed fallbacks).
- **League level:** same handoff form (100 pseudo-games to prior level,
  0.25-weight 30-day recent blend at ≥10 games).

## Results (10,000-draw paired intervals, seed 535)

Primary uncertainty is #535's: resample complete Monday–Sunday Eastern
weeks, recomputing the paired metric (whole-game resampling is reported as
sensitivity in the evidence JSON and agrees closely).

Pace MAE / RMSE / bias (candidate − control; negative is better):

| Set | Scored | Candidate MAE | Fixed MAE | Rolling MAE | vs fixed ΔMAE [week 95%] | vs rolling ΔMAE [week 95%] | 90% cov. |
| --- | ---: | ---: | ---: | ---: | --- | --- | ---: |
| 2021-22 (dev fold) | 1,113 | 3.145 | 3.455 | 3.126 | −0.310 [−0.383, −0.235] | +0.019 [−0.026, +0.063] | 94.1% |
| 2022-23 (dev fold) | 1,099 | 3.238 | 3.635 | 3.227 | −0.397 [−0.451, −0.346] | +0.011 [−0.011, +0.031] | 92.5% |
| 2023-24 Gold | 1,122 | 3.093 | 3.502 | 3.050 | −0.409 [−0.477, −0.337] | +0.043 [−0.017, +0.098] | 94.5% |
| 2024-25 Gold | 1,082 | 3.248 | 3.649 | 3.238 | −0.401 [−0.460, −0.346] | +0.010 [−0.022, +0.043] | 93.3% |
| Gold pooled | 2,204 | 3.169 | 3.574 | 3.142 | −0.405 [−0.451, −0.359] | +0.027 [−0.007, +0.061] | 93.9% |
| 2025-26 Silver | 1,103 | 3.409 | 3.985 | 3.369 | −0.576 [−0.664, −0.483] | +0.040 [−0.007, +0.085] | 92.8% |

RMSE deltas tell the same story (candidate −0.38…−0.70 vs fixed; +0.01…+0.06
vs rolling, intervals covering zero). Interval coverage is 92–95% against a
90% nominal (mean width ≈14.4–15.2): slightly conservative, because σ is the
raw pace dispersion, not the smaller forecast-error dispersion. Scoring-level
bias (predicted − actual ppp): candidate −0.012, −0.013, −0.002, −0.005,
−0.003 (Gold pooled) and −0.003 (Silver) — a small persistent under-prediction
from prior-season shrinkage lag; the fixed dev level's bias ranges −0.023…
+0.014 across sets (the two development-fold values are **in-sample**, like
every dev-fold use of the fixed constants — see Downstream).

Slices (pace MAE, candidate vs rolling vs fixed; Gold pooled unless noted):

- **Opening fortnight** (days 0–14 from the season's first scheduled game;
  96–98 scored games/season): candidate 3.14 vs rolling 3.12 vs fixed 3.46.
  The handoff prevents the season-to-date blow-up (3.25) but does not beat
  rolling even in the window it was designed for.
- **No current-season history** (either team; only 16–19 games/season):
  candidate 3.81 vs rolling 4.01 vs fixed 3.96 (Gold pooled) — the one slice
  where the candidate's prior carry helps, on very small counts.
- **Schedule disruption** (proxy: either team on ≤1 day's rest, ≥5 days'
  rest, or a ≥3-day rest gap, from strictly earlier scheduled dates;
  ~340–383 scored games/season): candidate 3.11 vs rolling 3.10 vs fixed 3.46.
  Composition over the 6,150 scheduled eval games (2,048 disruption games,
  33%; triggers overlap): back-to-back (rest ≤1d) 89.7% of disruption games,
  rest ≥5d 11.5% — including 79 offseason-return games (a >60-day rest,
  3.9% of the slice, i.e. each team's first game back is disruption-flagged
  by construction) — rest gap ≥3d 5.1%, opening-fortnight overlap 11.2%.
- **Overtime-actual games** (diagnostic slice): candidate ≈ rolling
  (Gold pooled 3.24 vs 3.24); regulation-only games are near-identical to
  the overall numbers.

## Downstream: pace alone, level alone (totals and margins separately)

Holding trailing team efficiency deviations fixed (season-to-date offence /
allowed points-per-possession deviations from league, shrunk at 800
possessions, prior-carried when empty), regulation scores are
`pace48 * (league_ppp100 + ½(off_dev + opp_def_dev)) / 100`. Actuals are
OT-aware: totals and margins normalised by `48/(48+5·OT)`. Arms: control
(fixed pace + fixed level), `pace_only`, `level_only`, `both`.

**In-sample labelling (all dev-fold fixed uses).** The fixed pace and fixed
level are fit on the 2021-22/2022-23 dev games, so on those folds *every*
fixed downstream use is in-sample: the fixed pace arm, the downstream
`control`/`level_only` arms, the fixed-level component inside `pace_only`,
and `level_bias_fixed`. Only Gold/Silver downstream uses are
frozen-beforehand. Separately verified: the candidate itself never falls
back to the fixed constants on any eval game (0 of 6,150 scheduled games in
2021–2025 carries a fixed-fallback flag; the two opening-night games each season
use prior-only handoff, and no-current-history teams use prior carry).

Gold pooled regulation-total MAE: control 15.30 → pace-only 14.58 →
level-only 15.14 → both **14.45**; Silver: 16.23 → 15.06 / 15.63 → **14.80**.
Mean total changes vs control (Gold pooled): pace-only +0.59
(mean |change| 2.36), level-only +2.54 (2.63), both +3.13 (3.66).
**Margins do not move with the level at all** (mean |change| exactly 0.0 —
the league level cancels in the home-minus-away difference at fixed
deviations) and move negligibly with pace (mean |change| 0.028 points;
margin MAE 11.61 in every arm). This is the falsification guard in action:
totals improve, margin and talent claims do not follow. This module owns no
player ratings or minutes; the efficiency input is the trailing team-level
control, and `downstream_scores` accepts any fixed deviations #556 supplies.

## Matched #536 frozen projected player signal (separate from team results)

Acceptance criterion: *"Hold player ratings and minutes fixed and change pace
alone, then the league level alone."* The team-efficiency control above does
not by itself satisfy the player half of that sentence, so the same
sensitivity is reported against the frozen #536 signal
(`ensemble_all_projected`, projected-minutes view), loaded only through
`read_fixture` + `verify_fixture`
(`bil.evaluation.m12_reference`) from `/private/tmp/bil-m12-ref-536-out2`:

- Verification: manifest SHA-256
  `bc9e053b…520fb3f`; `verify_fixture` max gap 3.6e-12; frozen pace
  99.92825203252032 per team-game (identical to our #39 replication);
  ensemble intercept 2.0117. The loader also re-derives the ensemble from
  the manifest heads/weights (`ensemble = intercept + Σ w·(proj_i − a_i)/b_i`)
  with max error 7.1e-15 before any use, failing closed otherwise.
- Method and units: each arm's raw signal `(proj_i − a_i)/b_i` is
  proportional to pace at fixed ratings/minutes. The frozen pace
  (99.928 reported possessions **per team-game**) is used *only* to
  reconstruct that original raw signal from the stored projected margin.
  Both pace arms then put **true possessions per 48** in the numerator over
  the same reconstructed signal — `pace_only` at the dated candidate pace,
  `pace_only_fixed` at the fixed per-48 refit (98.218) — so their paired
  contrast is same-unit (their difference is
  `(candidate − fixed)/frozen · (projected − intercept)`). The older
  pace-vs-control contrast mixes the per-48/per-game unit change with the
  pace change and is retained only as a labelled diagnostic. Scoring is
  primarily against the OT-aware regulation-normalised actual margin
  (final margin diagnostically). `level_only` is exactly the control for
  margins. **Totals from the player signal are unavailable**: the #536
  fixture stores no projected totals and no offence/defence split, so no
  player-signal total is fabricated; the team-efficiency totals above
  remain the totals evidence, kept separate.
- Overlap (fixture regular ∩ prediction ∩ both-admitted target, oriented;
  orientation mismatches vs box finals: 0): Gold 2023-24 **1,122** of 1,230
  fixture games (all scored games), Gold 2024-25 **1,077** of 1,225
  (5 scored games absent from the fixture), Gold pooled **2,199**,
  Silver **1,099** of 1,225 (4 scored games absent). Development seasons
  2021-22/2022-23 have no #536 fixture cohort.

Regulation-margin MAE by arm and the **same-unit** contrast
(pace-only minus pace-only-fixed; negative is better), with both the
Monday-week interval (primary) and whole-game sensitivity interval:

| Set | Overlap | Control MAE* | Pace-fixed MAE | Pace-only MAE | ΔMAE [week 95%] (game) | Mean \|Δ arms\| |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| Gold 2023-24 | 1,122 | 10.902 | 10.906 | 10.909 | +0.003 [−0.002, +0.009] ([−0.002, +0.009]) | 0.057 |
| Gold 2024-25 | 1,077 | 10.779 | 10.782 | 10.779 | −0.003 [−0.009, +0.002] ([−0.009, +0.002]) | 0.059 |
| Gold pooled | 2,199 | 10.842 | 10.845 | 10.845 | +0.000 [−0.004, +0.004] ([−0.004, +0.004]) | 0.058 |
| Silver 2025-26 | 1,099 | 11.405 | 11.413 | 11.408 | −0.005 [−0.011, +0.002] ([−0.012, +0.003]) | 0.084 |

\*Control is at the original reported per-team-game pace (reconstruction
unit only); only the two pace arms share the true per-48 unit, so only
their contrast is interpretable as a pace-forecast effect.

Level-only: ΔMAE and mean |change| are exactly 0.0 in every set (identity,
not an estimate). Conclusion: at fixed player ratings/minutes, substituting
the dated pace forecast for the fixed per-48 pace changes projected margins
by ≈0.06–0.08 points on average between arms and neither helps nor hurts
measurably (Gold pooled ΔMAE +0.0001); the totals improvement in the team
section must not be read as a player-signal margin gain.

## Coverage accounting (the gap)

Predictions are issued for all 1,230 scheduled regular games per season.
Scored (both-admitted) coverage: 2021-22 1,113 (90.5%; 66 one-sided, 51
neither), 2022-23 1,099 (89.3%; 78/53), 2023-24 1,122 (91.2%; 54/54),
2024-25 1,082 (88.0%; 45/103), 2025-26 Silver 1,103 (89.7%; 47/80).
The remaining games have predictions but lack paired targets.
Target availability is determined only at scoring time. All sets have 25 nonempty Monday-weeks per season (50 pooled),
meeting the ≥20-week floor, but paired coverage <95% fails the contract's
adoption gate regardless of the point estimates.

## Fixtures

`tests/test_m12_pace.py` (29 tests): OT duration and regulation pace; Eastern
-midnight EST/EDT offsets; Monday-week keys; shared-target reconciliation
(106/104 possessions over 53 minutes), two-admitted-sides requirement,
one-sided accounting; the #39 refit formula and 99.93-unit replication;
strict chronology (same-date poisoning); all-arms fallback with no history;
opening-handoff arithmetic and fortnight slice edges (day 14 in, day 15
out); prior carry for teams without current-season history; exact rolling
control; opponent-adjustment direction; rest/disruption slices; seasons
filter retaining full-schedule rest context; hand-computed downstream
scores, level-cancels-in-margin and pace-scales-margin identities,
orientation flip; OT-aware regulation actuals; deterministic seed-535 week
bootstrap and game sensitivity; scoring on identical keys across Gold/Silver
sets; coverage accounting; fail-closed input-hash verification; #536
player-signal pace rescaling (hand-computed), same-unit candidate-vs-fixed
arm difference, level-only identity, matched overlap scoring and
no-overlap reporting.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_pace.py -q
"$ROOT/.venv/bin/ruff" check .
"$ROOT/.venv/bin/ruff" format --check .
PYTHONPATH=src "$ROOT/.venv/bin/mypy" src
TMP_OUT="${TMPDIR:-/tmp}/m12pace553"; mkdir -p "$TMP_OUT"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.models.m12_pace \
  --data-root "$ROOT/data" \
  --output "$TMP_OUT/evidence.json" \
  --predictions-csv "$TMP_OUT/predictions.csv" \
  --reference-fixture /private/tmp/bil-m12-ref-536-out2
```

(`--reference-fixture` is optional; without it the evidence records
`player_signal_536.available: false`. With it, the fixture is loaded only
via `read_fixture`/`verify_fixture` and the matched section above is scored.)

The CLI verifies, per loaded season, the pilot manifest digest, the
possession-table digest listed in that manifest, and the team box-log digest
(`BOX_PINS`), failing closed on any mismatch, and refuses to overwrite
existing outputs. Full run: ≈25 s wall (10,000 draws), output outside the
repository; no raw data enters git (the predictions CSV contains only
forecasts and schedule keys).

## Limitations

- Development-fold fixed uses are retrospective in-sample refits (both dev
  seasons): the fixed pace arm, every downstream control/`level_only` arm
  and the fixed-level component of `pace_only`, and `level_bias_fixed`.
  Only Gold/Silver fixed comparisons are frozen-beforehand. Candidate
  features are strictly expanding everywhere, and the candidate never
  falls back to the fixed constants on dev games (0 games; verified flags).
- There is **no independent preregistration** for this module: the frozen
  constants were fixed in code before scoring within this run, but no
  external registration timestamp exists. All folds (development, Gold,
  Silver) are retrospective development evidence under #535, and the
  #395 handoff constants were not independently preregistered either.
- Paired coverage (88–91%) is set by #552 both-sides admission on the pinned
  PBP builds, not by this module; below the 95% gate, so no adoption claim.
- The league recent-30 blend dilutes the prior handoff weight after ~20
  recent games (by design, frozen); the opening slice shows no gain over
  rolling regardless.
- Silver 2025-26 rests on the `issue-166-silver-v1` PBP build; its admitted
  coverage (89.7%) is reported separately and never pooled with Gold.
- Canonical cohort gaps (e.g. 2011-12, 2013-14, 2017-18 have box pins but no
  `season_sources()` PBP build) mean the earliest history starts 2004-05
  with missing seasons; the prior-season fallback uses the most recent
  completed season with admitted games.
- Schedule disruption is a retrospective played-date rest proxy (89.7%
  back-to-back by trigger share; ≥5-day rest includes 79 offseason-return
  games); actual postponement reasons are not observed.
- Team downstream efficiency is a trailing team-level control
  (`downstream_scores` takes deviations as given). The separate #536
  player-signal section holds projected ratings/minutes fixed for margins;
  player-signal **totals** are unavailable in the #536 fixture (no projected
  totals or offence/defence split) and are not constructed here.
- The interval σ is a raw-dispersion estimate (conservative coverage);
  a residual-based σ would need its own frozen registration.
