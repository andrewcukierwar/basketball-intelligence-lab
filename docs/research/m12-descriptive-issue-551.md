# Descriptive impact and cumulative value for a selected period (#551)

**December 12, 2026 · Original design · retrospective development replay on pinned historical artifacts · no prospective claim**

Module: `src/bil/models/m12_descriptive.py` (`bil.models.m12_descriptive`,
version `m12-descriptive-issue-551-v1`). Tests:
`tests/test_m12_descriptive.py` (11 synthetic tests). This module is a
sibling of the #548 predictive rating (`bil.models.m12_impact`); it does not
modify that module or `bil.models.actual_impact`, and imports their public
APIs / constants only.

## STEP 0 — API map: #548 predictive ratings vs the #41 anchor

### #548 (`m12_impact.ImpactRating`, one row per player per eval-season game date)

Fields: `player_id`, `origin_date`, `season_start_year`, `team_id_at_origin`,
`team_source`, `off_per100`, `def_per100`, `net_per100` (aliases
`o_impact`/`d_impact`/`total_impact` in the CSV),
`prior_off_per100`/`prior_def_per100`, `residual_off_per100`/
`residual_def_per100`, `uncertainty_off_per100`/`uncertainty_def_per100`/
`uncertainty_net_per100`, `scoring_intercept_per100` (separate, never in the
player total), `exposure_off_before_origin`/`exposure_def_before_origin`
(fractional regular possessions strictly before origin, from
`PossessionPanel.exposure_before`),
`residual_exposure_off`/`residual_exposure_def` (exposures in the
checkpoint training window), `prior_appearances`, `fallback_status`,
`skills_fallback_any_included`, `in_prior_evidence_universe`,
`appearing_on_origin_date`, `residual_fit_through`, `arm_status`.

Clocks: the skill prior refreshes **daily** at each origin (history strictly
before the origin, `known_day = max(game_date, observed_date)`); the
on-court residual refreshes **weekly** (first regular game date of each
Eastern week), trained on an expanding window starting two seasons before
the eval season with `known_day` strictly before the checkpoint. Prior
coefficients are fit only on seasons `<= eval-3`, disjoint from the residual
window. Regular season only, raw points (no luck adjustment), ridges
4000/8000, per-checkpoint exposure-weighted centering with the intercept
adjusted by `+5*c_off - 5*c_def`.

### #41 anchor (`actual_impact`, extending #36 Expected Impact)

API: `preseason(inputs, season, output)` builds the October-1 anchor via
`expected_impact.prepare` (W2 = 730-day window strictly before the cutoff,
dated SPM box prior, context fit) + `fit_informed` (residual two-penalty
RAPM on `y - context - prior offset`), then `as_of_ratings` keeps the
cutoff-eligible roster and attaches an explicit per-side **cold prior**
(the SPM intercepts) for absent players. `heldout_predictions` then does
5-fold whole-game cross-fitting within the season: the
`uniform_anchor` candidate is anchor effects plus a residual fit on the
other folds' games at ridge 8000/8000 (`actual_impact.RIDGE`), with
context columns `[context, playoff]`; `season_only`, `weaker_anchor`
(ridge/2) and `playoff_emphasis` (playoff weight 4) are the other arms.

Clock differences: #41 has a **single preseason snapshot per season** (no
daily prior refresh, no weekly residual refresh), its within-season fits
are game-hash folds (retrospective cross-fit: a scored game's fold-mates
may include later games), it carries home/score/time context columns, and
it scores regular season and playoffs separately. #548 is chronological
and regular-only with daily priors and weekly residuals, but no context
columns.

### This module's clocks (different from both, by design)

| Mode | Fit window | Prior center | Label |
| --- | --- | --- | --- |
| Season-to-date | regular possessions in the **current season** with `known_day < origin` (expanding within season, resets each season) | frozen at season start (CLI: #548 prior state at the season's first regular date) | `season_to_date_as_of` |
| Completed period | all regular possessions in `[period_start, period_end]` inclusive | same frozen season-start prior | `retrospective_completed_period` |

## Definitions, signs and baselines

Signs follow #346: `net_per100 = off_per100 + def_per100` exactly, positive
defense is favorable (it subtracts from expected points allowed), and the
scoring intercept is a separate field. Each side decomposes exactly as
`off = prior_off_centered + residual_off_centered` (likewise defense),
centered by fit-window fractional exposures, mirroring #548's per-checkpoint
centering (prior and residual parts centered separately; constants recorded
in the evidence).

Estimator: the same prior-centered RAPM machinery as #548
(`m12_luck.fit_effects` on `y_raw - prior_offset`, raw actual points, no luck
adjustment), with ridges 4000/8000 times the prior-strength scale. The scale
is the exposed prior-strength parameter: larger = stronger shrinkage of
residuals toward the prior. Defaults: scale 1.0; frozen sensitivity grid
`{0.5x, 1x, 2x}`.

Baselines (both named in every record):

- **League average (primary):** `0.0` pp100 per side after exposure-weighted
  centering (`baseline_id = league_average_0.0pp100_centered`).
- **Replacement level:** offense `-1.7`, defense `-0.3`, total `-2.0` pp100
  (`replacement_baseline_id = replacement_-1.7off_-0.3def_-2.0total_pp100`).

#548 defines no replacement constant (verified by inspection: its only
center is the exposure-weighted league zero, and its cold handling is a
league-fallback skill prior). The frozen replacement split above is the
repo-documented BPM/PIPM split, whose total (`-2.0`) is also xPM's
documented replacement level. It is deliberately **not** #41's cold prior:
that value is the SPM intercept (about `-0.38` total under the #36 rule), a
league fallback for absent players, which would understate an end-of-bench
replacement level.

Cumulative points (exact identities, tested):

```text
cum_off_vs_league       = off_c * exposure_off / 100
cum_def_vs_league       = def_c * exposure_def / 100
cum_total_vs_league     = cum_off + cum_def
cum_off_vs_replacement  = (off_c + 1.7) * exposure_off / 100
cum_def_vs_replacement  = (def_c + 0.3) * exposure_def / 100
```

Exposure: fractional possessions per side from the design (segment shares).
Minutes: box-appearance minutes in the same calendar window when a minutes
source is supplied (the CLI; the #548 panel itself carries no minutes), else
`exposure_minutes = None` with `minutes_status =
unavailable_no_minutes_source_supplied` — never fabricated.

Uncertainty (frozen formula, comparative not calibrated):

```text
sd_side = sqrt(sigma2 / (diag_side + ridge_side_effective) + prior_var_side)
          * (1 + collinearity_side)
collinearity_side(i) = max_{j != i} coexposure(i,j) / exposure(i)  in [0,1]
```

`coexposure` is share-weighted same-side segment co-occurrence
(`C = W'W`, `W` entries `sqrt(share)`); a zero-exposure side gets
collinearity `1.0` (widest). Widening is monotone in low exposure and high
collinearity (tested directly on the formula and through a zero-exposure
record). `sigma2` is the fit-window mean squared residual; in the CLI,
`prior_var_side` is the #548 prior-fit training MSE per side, mirroring
#548's uncertainty decomposition without its skill-SD propagation term
(the descriptive prior is frozen, so there is no daily skill SD to propagate).

Zero exposure in a window: the per-100 effect is the frozen prior carried
through the window's combined centering (raw residual 0; the centered
residual component is then only the common centering shift every player
receives), flagged `no_exposure_in_window_prior_carried_undefined`, with
cumulative points exactly `0.0` against both baselines (no possessions, no
accrued value). The default universe is players exposed in the window; a
caller may pass an explicit universe to include absent players (the injury
worked example does).

Retrospective barrier: completed-period records are the separate dataclass
`RetrospectiveValue` with `mode = retrospective_completed_period` and
`retrospective = True`. Neither record type has a `pregame_features`
method; `ensure_pregame_eligible` accepts only season-to-date values and
raises `TypeError` for `RetrospectiveValue`. The season-to-date clock is
enforced by `DescriptiveValue` itself, not merely by these labels (see
"Repair" below): an origin is required and the fit window must end
strictly before it. The module's top-level imports contain no
pregame/snapshot builders (AST-checked in tests; data loaders for the CLI
prior construction are function-local), and `m12_impact` does not import
this module.

## Reconciliation (exact identity with the residual carried)

Per team `T` (points, baseline = centered intercept `I` per possession):

```text
actual_net_T = sum_{off=T} (y - I)/100 + sum_{def=T} (I - y)/100
             = allocated_T + opponent_context_T + model_residual_T
allocated_T  = own offensive effects on T offense poss.
               + own defensive effects on T defense poss.
opp_context  = - opponent defensive effects faced by T on offense
               - opponent offensive effects faced by T on defense
model_resid  = sum_{off=T} (y - yhat)/100 - sum_{def=T} (y - yhat)/100
unallocated_T = opponent_context_T + model_residual_T
```

`allocated + opponent_context + model_residual` is computed from independent
segment/possession sums and the builder fails closed if it differs from
`actual_net` beyond `1e-6 * max(1, |actual|)`. Player cumulative sums
reproduce `allocated_T` exactly when players stay with one team in the
window (synthetic test); segment attribution in the builder is authoritative
for traded players.

## Real-data replay: 2023–24 (fold `gold_2023_24`)

Bounded pinned replay for the single #548 fold with eval season 2023 (prior-fit seasons [2019, 2020], residual window from 2021). Completed period 2023-10-24 to 2024-04-14 inclusive: 240,310 regular possessions, 572 players with exposure, centered intercept 115.163 pp100, sigma2 14027.8. Prior fit: 764 examples per side, training MSE off 0.985 / def 0.393 (used as prior-variance terms). Season-to-date snapshots were written at the 25 weekly Monday-first-game origins (the first origin, 2023-10-24, has no strictly-earlier in-season possessions and therefore no descriptive values). Values CSV: 12,970 rows, SHA-256 `4e05da04600c7f88927f0464a7fb8d5719aec93fed4ee26af5dd44c4c74155b8`. Runtime 42.4 s, peak RSS 2.62 GiB at 2 threads (telemetry, not reproducible). Module SHA-256 at this run: `eca2507c72c0b7b57749e93eb84f027745fdbcc6218b008469a98fc45499b83f`.

### Team reconciliation, full season (points)

Maximum absolute mismatch over the 30 teams: 1.110e-10 points (computed from independent segment/possession sums; the builder fails closed beyond `1e-6 * max(1, |actual|)`). Actual net differentials sum to 2.205e-10 points over all teams; 0 possessions were excluded for missing team labels (none).

| Team | Actual net vs baseline | Allocated to own players | Opponent context | Model residual | Unallocated (ctx+resid) | Mismatch |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1610612737 | -163.303 | -76.792 | 8.081 | -94.592 | -86.511 | -9.27e-11 |
| 1610612738 | 918.271 | 685.339 | 22.297 | 210.634 | 232.932 | 4.92e-11 |
| 1610612739 | 226.545 | 166.662 | -2.959 | 62.842 | 59.883 | 2.38e-11 |
| 1610612740 | 361.000 | 225.430 | 15.314 | 120.256 | 135.570 | 7.39e-13 |
| 1610612741 | -115.820 | -120.508 | -16.646 | 21.335 | 4.689 | -5.16e-12 |
| 1610612742 | 144.939 | 135.959 | -1.249 | 10.229 | 8.979 | -1.53e-11 |
| 1610612743 | 440.910 | 371.427 | 22.916 | 46.566 | 69.483 | -3.11e-11 |
| 1610612744 | 222.119 | 177.482 | -12.009 | 56.646 | 44.637 | -1.89e-11 |
| 1610612745 | 132.881 | 40.352 | 3.998 | 88.531 | 92.529 | 2.60e-11 |
| 1610612746 | 240.787 | 255.859 | 3.765 | -18.838 | -15.072 | 2.65e-11 |
| 1610612747 | 58.607 | 126.909 | -48.110 | -20.193 | -68.303 | -5.00e-12 |
| 1610612748 | 65.545 | -19.291 | 20.868 | 63.968 | 84.836 | -7.18e-12 |
| 1610612749 | 204.271 | 247.535 | 2.242 | -45.507 | -43.265 | 3.61e-11 |
| 1610612750 | 540.090 | 358.521 | 27.251 | 154.318 | 181.569 | -5.46e-11 |
| 1610612751 | -201.877 | -178.193 | -4.714 | -18.970 | -23.684 | -1.21e-11 |
| 1610612752 | 346.152 | 258.251 | 2.440 | 85.460 | 87.900 | -1.15e-11 |
| 1610612753 | 187.365 | 34.951 | 38.160 | 114.253 | 152.413 | -2.23e-11 |
| 1610612754 | 221.029 | 177.949 | 4.591 | 38.489 | 43.080 | 6.59e-11 |
| 1610612755 | 230.635 | 132.898 | 23.878 | 73.859 | 97.737 | -2.49e-11 |
| 1610612756 | 261.516 | 227.368 | 8.544 | 25.605 | 34.148 | -2.09e-11 |
| 1610612757 | -750.455 | -553.742 | -25.716 | -170.997 | -196.713 | 1.11e-10 |
| 1610612758 | 85.906 | 92.902 | -41.998 | 35.002 | -6.996 | -6.68e-13 |
| 1610612759 | -484.119 | -388.626 | -37.775 | -57.718 | -95.493 | 7.64e-11 |
| 1610612760 | 593.484 | 446.830 | 21.239 | 125.414 | 146.654 | 8.69e-11 |
| 1610612761 | -532.939 | -340.902 | -6.726 | -185.310 | -192.036 | -8.95e-12 |
| 1610612762 | -423.787 | -285.998 | -13.832 | -123.957 | -137.789 | -3.75e-11 |
| 1610612763 | -545.180 | -451.407 | -2.518 | -91.256 | -93.773 | 9.84e-11 |
| 1610612764 | -764.697 | -598.963 | -19.562 | -146.171 | -165.733 | -8.13e-11 |
| 1610612765 | -693.906 | -537.676 | 9.989 | -166.219 | -156.230 | 5.63e-12 |
| 1610612766 | -805.967 | -610.529 | -1.758 | -193.680 | -195.438 | 7.30e-12 |

Reading example: the largest positive actual net (team 1610612738, 918.3 points) is only partly allocated to that team's own players; the rest is opponent effects faced and the model residual on its possessions, carried explicitly rather than forced into player totals. Allocated sums over a team's players (segment-attributed) equal the allocated column by construction of the same segment sums.

### Top cumulative values, full season (vs league average)

| Player | Team(s) | Net pp100 | Cum. vs league (pts) | Cum. vs replacement (pts) | Exp. off/def | Minutes |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 203999 | 1610612743 | 5.704 | 310.23 | 419.02 | 5442/5424 | 2736.5 |
| 1628983 | 1610612760 | 4.566 | 244.68 | 351.88 | 5362/5349 | 2552.7 |
| 1628973 | 1610612752 | 4.266 | 227.85 | 334.61 | 5343/5310 | 2726.3 |
| 1629029 | 1610612742 | 4.040 | 216.48 | 323.62 | 5359/5347 | 2624.0 |
| 202331 | 1610612746 | 4.107 | 206.18 | 306.60 | 5022/5012 | 2501.8 |
| 203507 | 1610612749 | 3.601 | 192.39 | 299.24 | 5343/5342 | 2567.2 |
| 2544 | 1610612747 | 3.508 | 179.70 | 282.15 | 5123/5120 | 2503.7 |
| 203081 | 1610612749 | 3.308 | 179.04 | 287.33 | 5419/5393 | 2578.4 |
| 1628369 | 1610612738 | 3.063 | 161.36 | 266.75 | 5272/5255 | 2645.2 |
| 1630169 | 1610612754 | 3.337 | 155.04 | 247.78 | 4642/4612 | 2223.5 |

### Prior sensitivity (full season, grid {0.5x, 1x, 2x})

| Scale | Ridges off/def | RMS resid. off | RMS resid. def | Mean \|net\| | Spearman cum. (full) | Spearman cum. (top-25) | Top-25 overlap |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.5x | 2000/4000 | 1.451 | 0.879 | 1.551 | 0.970 | 0.869 | 22/25 |
| 1.0x | 4000/8000 | 1.000 | 0.562 | 1.125 | 1.000 | 1.000 | 25/25 |
| 2.0x | 8000/16000 | 0.661 | 0.349 | 0.816 | 0.964 | 0.924 | 22/25 |

Stronger prior monotonically shrinks residual RMS and mean |net| (as the ridge path requires), while cumulative rankings are stable: full-exposure Spearman 0.970 (0.5x) and 0.964 (2x) vs 1x, with 22/25 and 22/25 top-25 overlap. Prior strength moves magnitudes more than ordering at this exposure level.

### Within-period held-out vs the #41 uniform anchor

Chronological split inside the completed period (train 119,581 possessions through 2024-01-17, test 120,729 from 2024-01-18; 616 test games, 13 Eastern weeks). Both arms fit only on the train split and grade identical test possessions. Labelled `within_period_held_out_not_prospective` throughout: the period and split were selected retrospectively.

| Arm | MSE | Bias (pred-actual) | Level-free MSE |
| --- | ---: | ---: | ---: |
| descriptive | 14075.52 | 0.572 | 14075.19 |
| uniform_anchor | 14071.70 | 0.448 | 14071.50 |
| anchor_only_diagnostic | 14077.21 | 0.524 | 14076.94 |

**Headline: descriptive minus uniform anchor = +3.81 MSE (week 95% CI [+0.88, +6.70]; whole-game [+1.33, +6.33]) — the descriptive arm is worse on the second half.** It beats the anchor-only diagnostic by 1.70 MSE, so train-window on-court evidence helps both refit arms, but the uniform anchor's extra pre-period history (below) wins here. Anchor construction: preseason anchor = season-start #548 prior plus residual RAPM fit on regular possessions in seasons 2021..2022 before 2023-10-24 at ridge 8000.0/8000.0 (n=479781). The descriptive prior, by contrast, is the frozen season-start #548 skill prior only (no pre-period RAPM residual), at ridges 4000/8000; the uniform arm adds a train residual at 8000/8000. No context columns are used (the #548 panel has none), unlike #41's `[context, playoff]` level fit. This comparison does not overturn #41's registered result (its playoff-emphasis delta was inconclusive); it is a within-period grading on one season/split.

### Worked examples

#### Hot-shooting stretch (largest descriptive–predictive gap)

Rule (disclosed, in evidence): among 1,763 player-calendar-months with >=500 total side possessions and >0 on each side, pick the largest (retrospective month net − predictive net), where predictive is the season-to-date descriptive just before the month (season_to_date_descriptive_before_month); tie-break player_id. No shooting-split mechanism is verified in this module — 'hot stretch' here means exactly this disclosed gap rule.

- Player: `1630224` (full-season team(s): 1610612745)
- Window: 2024-03-01 to 2024-03-31
- Retrospective month: off +2.018, def +0.214, net +2.232 pp100; exposures off 1132 / def 1126; cumulative vs league +25.25 pts, vs replacement +47.87 pts.
- Predictive before the month: off -0.603, def -0.469, net -1.072 pp100. Gap: +3.304 pp100.
- Full season for context: net -0.043 pp100, cumulative vs league -2.10 pts — the month is unrepresentative of the season total, which is the point of separating descriptive period value from predictive ratings.
- Top-5 gaps (player, month, pp100): `1630224` 2024-03 (+3.30), `1641709` 2024-01 (+3.28), `1641722` 2024-01 (+3.21), `1630558` 2024-04 (+2.89), `1626181` 2023-12 (+2.86).

#### Injury-absence-shaped stretch (zero-exposure month)

Rule (disclosed, in evidence): among players with >=1000 season side possessions, those with a calendar month of exactly 0 side possessions strictly between exposed months (32 candidates); choose the largest full-season cumulative vs league average. The panel carries no injury witness — this is a zero-exposure month, labelled an absence example, not a verified injury.

- Player: `1628384`; absent month: 2024-02 (2024-02-01 to 2024-02-29 fit dates).
- Retrospective that month: exposures off 0 / def 0, minutes 0.0, cumulative vs league 0.0 pts and vs replacement 0.0 pts (exactly zero: no possessions, no accrued value). Per-100 off -0.462 / def -0.038 / net -0.501 is the frozen prior carried through the month's combined centering (prior components -0.382/-0.051; residual components are only the common centering shifts), flagged `no_exposure_in_window_prior_carried_undefined` with widened uncertainties off 4.24 / def 2.93 pp100.
- Season-to-date just before the month (predictive-carried descriptive): off +0.793 / def +1.656 / net +2.448 pp100 on exposures 2846/2850, cumulative vs league +69.74 pts through 2024-01-31 — this rating persists through the absence for forecasting, while descriptive value for the month is undefined/zero.
- Full season: off +0.997 / def +2.028 / net +3.025 pp100, cumulative vs league +103.97 pts, team(s) 1610612752;1610612761 (segment-attributed across teams if a player changed teams in the window).
- Handling in both modes: season-to-date as of pre-absence origins carries the player's earlier-season evidence unchanged by the absence itself (later STD refits move only via other possessions and centering); the completed-month retrospective fit assigns no period estimate and accrues nothing. Predictive use of a carried rating during an absence is a forecasting choice outside this module — no minutes or availability claim is made.


## Repair (PR #605 adversarial review): clock-enforced pregame barrier

Review found one medium blocker: `prior_sensitivity(mode=MODE_STD)` accepted
any row mask and origin (including `None`) and passed it straight to the fit
builder, so a completed-period mask could be labelled
`season_to_date_as_of` with post-origin possessions and then pass
`ensure_pregame_eligible` on type alone (reproduced: origin 2023-11-14,
full-period mask, window end 2023-12-26, net off by 2.29 pp100 from the
correct season-to-date value).

Fix (barrier now clock-enforced in the type, not just the mode label):

1. `DescriptiveValue.__post_init__` requires `origin_date is not None` and
   `window_end_date_inclusive < origin_date` (or `None` for an empty
   window); otherwise construction raises `ValueError`. Scoped to
   season-to-date records only — `RetrospectiveValue` (no origin by
   design) is unaffected.
2. `prior_sensitivity` in STD mode requires `origin_date` (else
   `ValueError`), derives the fit mask internally exactly as
   `descriptive_season_to_date` does (regular + current season +
   `known_day < origin`), rejects any supplied `row_mask` extending beyond
   that mask, rejects a `window_end_requested` on/after the origin, and
   requires regular-season rows in both modes (`_require_regular`).
3. Regression test `test_season_to_date_clock_enforced_in_type_and_sensitivity`
   covers the sensitivity misuse (extending mask and missing origin both
   raise), direct construction with `window_end >= origin` / `origin=None`
   (both raise; strictly-before passes), the correct-mask STD sensitivity
   equalling the direct STD fit, and retrospective records remaining
   unaffected.

The CLI calls `prior_sensitivity` only in retrospective mode, so real
evidence numbers must not move — and they did not: rerunning the CLI to a
fresh `/tmp` path reproduced the values CSV byte-for-byte
(SHA-256 `4e05da04600c7f88927f0464a7fb8d5719aec93fed4ee26af5dd44c4c74155b8`,
12,970 rows), and the evidence JSON is identical to the pre-repair run
except for `module_sha256` (new code) and runtime/memory telemetry. The
module SHA-256 quoted in the real-data section above is the pre-repair
run's; the values/results it describes are unchanged.

## Limitations

- Attribution is model-dependent: prior-centered RAPM allocates joint lineup
  outcomes under ridge penalties; collinear always-together players cannot
  be fully separated (intervals widen, point estimates still split credit).
- Per-100 levels are centered by the fit window's exposures, so levels are
  relative to that window's league average; the replacement-baseline
  cumulative is the level-free cross-check.
- The season-to-date prior is frozen at season start here (no daily skill
  refresh inside the season) — disclosed, and different from #548's daily
  prior refresh.
- Minutes are box-appearance totals in the window, not possession-aligned
  stint durations.
- Regular season only; the panel carries no context columns, so the held-out
  anchor replication is intercept-only (disclosed in the evidence).

## Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src PATH="$ROOT/.venv/bin:$PATH" OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
python -m pytest tests/test_m12_descriptive.py -q
EV=$(mktemp -d /private/tmp/bil551.XXXXXX)
python -m bil.models.m12_descriptive \
  --data-root "$ROOT/data" \
  --split-root "$ROOT/data/processed/stint-split-v1-reviewed" \
  --output "$EV/evidence.json" \
  --values-output "$EV/values.csv"   # both must not exist; outside the repo
```
