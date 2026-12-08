# M11 comparative benchmark protocol

This protocol covers #346, #376 and #347. The four-model harness uses BIL's
incumbent `ei_daily`, internal `darko_dpm` (M9.6 v2), LEBRON v2 `classic_A`,
and OpenRAPM v3 `openrapm`. It also scores `team_daily` and `hca`. M11 v1
adds PIPM and BPM 2.0 in #348. M11 final adds xPM, PULSE and ARC/LOKI in #349.

## Rating contract and clocks

Each canonical player row has `player_id` (NBA ID), `as_of_date` (NBA game
date), `season` (starting year), `o_impact`, `d_impact`, `total_impact`,
optional nullable `uncertainty_std`, `model_id`, `config_hash` and
`clock_type`. Rates are points per 100 possessions and positive defense
means points prevented. Total is offense plus defense. The interchange
Parquet includes `fit_through`, the latest eligible input date. An adapter
returns one complete, unique, pregame player roster for each requested date
and season. All fit inputs, carryovers and availability information must
precede the game date. Descriptive and terminal ratings have separate
clocks and are ineligible for game or possession predictions. A missing
daily snapshot is a cohort error. The same rule applies when a model lacks
a comparable scale, sign or pregame clock. Record its exclusion before
scoring the matched run.

On matched possessions, subtract each role's mean across the complete eligible
snapshot player universe from that role's ratings. Missing players get zero
centered impact in both views. Publish the missing player-slot counts by role
and the missing-rookie coverage. Native diagnostic predictions preserve
the model's own level, context, and cold priors. Game predictions weight
native totals and use the frozen model's game replacement value. When a
team has no historical projection, use an empty rotation with zero team
signal and count all its minutes as uncovered. Rookies are players with
no positive-minute NBA appearance in the pinned history before July 1
of that season. Established-player oracle weights are renormalized to
240 minutes per team.

LEBRON's player-game and box-prior exports use observed same-day appearances.
The benchmark uses the frozen rater with a one-calendar-day lag, including
its opening-day prior and lineup-fit membership. Its separate same-day
native diagnostic reproduces the v2 release. EI and DARKO use daily exports
from the M9.6 replay. For the Cup semifinal possessions on 2024-12-14 and
2025-12-13, those two adapters use their prior daily cutoff, as M9.6 did.
OpenRAPM loads the pinned daily Parquet and checks both its fit and carryover
clocks. The scorer never fits or modifies a model.

## Cohorts and exposure

| Cohort | Source and role | Exposure |
| --- | --- | --- |
| 2021–22 and 2022–23 regular season | Corrected #305/#310 development folds. Train origins 2021-07-21 and 2022-06-17. Evaluation target origins 2022-06-17 and 2023-06-13. All calibration games and shared-context observations precede 2023-07-01. | Development |
| 2023–24 and 2024–25 regular season | M9.6 Gold pins and exact archived eligibility keys | Previously inspected |
| 2025–26 regular season | #166 Silver pin and exact archived M9.6 eligibility keys | Development-exposed |
| Playoffs | Separate possession and game tables holding all player ratings at the last regular-season game date's pregame checkpoint | Previously inspected or development-exposed, according to parent season |
| 2026–27 Silver preliminary | Separate versioned table, pending a cohort pin | Preliminary |
| Future untouched seasons | Separate registered, access-controlled table following the freeze | Untouched until inspected |

Every scoring view uses unique possession keys `(game_id, possession_seq)`
and unique game keys `game_id`. Register each eligible intersection before
scoring and check equality of keys and outcomes across all arms. Publish
eligibility and fallback coverage. Model-specific missing predictions
are errors after registration. Re-register and disclose any model exclusions
before restarting. The possession and game tables have their own cohorts
because the row-quality and home/away eligibility checks differ.

## Possession scoring

The outcome is unadjusted actual points allocated to the pinned eligible
possession, multiplied by 100. Use the existing `home_score_time` columns
in their registered order. Their values come from audited prior events,
with own-possession points excluded from the pre-possession score. The
elapsed clock is bounded below by the start of the possession's period on period
transitions. Use the existing signed, neutral-site-aware `offense_home`
and the pre-possession `end_of_period` flag.

- **Context-matched** (primary). Predict the common historical scoring
  level plus centered on-court `ΣO − ΣD` and the same frozen context offset
  for every arm.
- **Context-free**. Predict the same level plus centered `ΣO − ΣD`.
- **Native diagnostic**. Report the model's native level and available
  context on the identical keys, with its MSE delta against the shared
  view. Treat that delta as a change in the full prediction head, since
  levels, centering and cold priors can also differ. The context-only
  contrast swaps just the context offset while holding the common level
  and centered ratings fixed.

The shared level and eight coefficients are from unit-weight OLS on the
2021–23 regular development possessions, published in
`m11-context-freeze.json`. HCA has zero possession rating signal. For
`team_daily`, divide its pregame team-strength margin by two, convert it
to points per 100 with the frozen pace, and give the signal the offense
team's sign. Use zero team signal at neutral sites and where no matched
home/away game exists. Team and HCA arms receive the same context head.

For both matched views report possession-weighted MSE and paired
model-minus-reference differences against `ei_daily`, `darko_dpm`,
`team_daily` and `hca`. Use the existing seeded 95% percentile bootstrap,
sampling complete games with replacement and recomputing the weighted
difference. Report offense-only and defense-only diagnostics by zeroing the other
rating component under the shared context. Apply the paired estimand to rookies, established-only lineups,
home and away offensive possessions, low-minute players (prior-season
mean below 15 minutes), and traded players after their first appearance
with a different team that season. Playoff tables follow the same rules
with the common held rating checkpoint. Their projected minutes still use
only earlier games, with both postseason game views applying the frozen
regular-season heads.

### Amendment: level bias and the calibrated view (#403, 2026-12-08)

This amendment adds to the protocol and changes no existing view (ADR-0058, Option A).
- **The bias.** Unweighted snapshot centering subtracts each role's mean over every player in the snapshot. That includes inactive and replacement-prior players. When a model's offense and defense means differ, every matched prediction is shifted by −5(mean O − mean D). The shift is a constant bias, and it grows in starter-heavy playoffs.
- **Unchanged views.** `context_matched` and `context_free` stay exactly as registered, for parity with #347 and the completed validations.

The amendment adds the following, before the #348 freeze:

- **Decomposition.** Every possession score reports, per arm:
  - `mean_error`: the mean of y − prediction;
  - `bias_sq` = mean_error²;
  - `var_mse` = MSE − bias_sq.

  `var_mse` is a diagnostic only. It removes the oracle mean of the outer cohort and is not a forecast. Sign convention: `mean_error` is y − prediction, the opposite of the `bias` in #403 and in the `bpm-validation.md` addendum. BPM's +5.35 there appears here as −5.35.
- **`context_calibrated` view (regular season and playoffs).** It is `context_matched` plus one intercept α per arm. α is the arm's mean residual, under the frozen shared level and context, over the shared head's own fit set: the 2021–23 regular development possessions before 2023-07-01. Properties:
  - α uses no outcome on or after 2023-07-01.
  - It is zero for an arm with no signal (`hca`). The scorer checks this to confirm that the development rows equal the context freeze.
  - Playoffs use the regular-season α, as the frozen game heads do.
  - The manifest records α and the development possession count.
- **Verdicts.** `context_matched` stays the registered primary possession view, including for #348 unless the maintainer amends it. `context_calibrated` and the decomposition are secondary diagnostics, with the same paired intervals and segments.
- **Known limitation (Experimental, seen on real data).**
  - α removes each arm's *development-era* centering offset. If the snapshot universe changes between 2021–23 and the outer seasons, for example through carry players or a growing universe, the residual −5Δ(mean O − mean D) passes straight into the calibrated level.
  - In the four-model harness check, calibrated mean errors landed on both sides of the shared league drift (`hca` +1.77 in Gold), from +0.38 (OpenRAPM) to +2.17 (EI). That reordered the Gold regular-season MSE ranking: EI goes from best to worst, and EI − DARKO goes from −8.2 matched to +6.33 [4.71, 7.91] calibrated. About 4.1 of that 6.33 is leftover bias². On `var_mse`, EI − DARKO is +2.26.
  - So `context_calibrated` is not a level-neutral comparison.
- **Outcome exposure.** The rule was committed at `c04a797` before any run. Four-model results for every view were then seen on Gold (previously inspected) and Silver (development-exposed) before the #348 freeze. Commit `ff83aae` reverted `c04a797`'s calibrated-primary rule after the Gold and Silver results were seen, on a structural review finding, and restored the original #346 primary. That reversion is outcome-informed. Any later change of #348's primary possession view is also outcome-informed, and only a prospective 2026–27 slice would be clean for it. Options raised for the maintainer:
  - keep `context_matched` primary and report `var_mse` beside it;
  - an uncentered view plus a per-arm development intercept, which cancels the composition term exactly;
  - make the calibrated view co-primary.

## Team-game scoring and player diagnostics

The actual-minutes view is an oracle diagnostic for player-impact quality.
Report full-roster and established-only arms. The projected-minutes view
uses the same #39 historical minutes projection for every arm. It uses
earlier games only, prunes players whose last observed earlier team differs,
and falls back to prior-season history at the team's opener. Use the frozen
#39 pace. Fit OLS margin heads and Gaussian residual scales separately per
arm and view on the same walk-forward pre-2023 game keys and minutes rules.
DARKO uses corrected fold-specific Box DPM and Kalman parents in development,
including the pandemic-shifted cutoffs. EI uses its corresponding
dated SPM parent in each development season. Leave actual analysis minutes
outside the pregame projection and apply the fixed heads to the outer games.
Report margin RMSE, win log loss, Brier, and logistic calibration slope and
intercept, with paired game- and week-clustered 95% intervals for RMSE and
log loss.

Report pairwise O/D/total correlations, mean differences and RMSE on identical
player intersections. Use the last registered regular-season pregame snapshot
for year-to-year stability. Compare it to the following season's independent
single-season zero-prior RAPM, restricted to players with at least 250
possessions per role, for next-season prediction. Do not feed diagnostic
labels back into snapshot selection or scoring.

## Freeze and replay

Commit this protocol and the context freeze before outer scoring. Bind
model inputs to their original freeze or archived replay, plus a rating-artifact
digest. Keep the exact row pins, package and configuration hashes, source
commit, cohort exposure, calibration coefficients, runtime and peak resident
memory in the manifest. Separate portable result tables from telemetry
that naturally varies between runs. Run replay stages serially on the
16-GB host. The initial harness writes JSON, CSV and Parquet locally.

Run from the repository root with the project RAPM and pilot dependencies
installed. Substitute the local paths for the frozen data and output directories.

```sh
python -m bil.evaluation.m11_replay --data data --output /tmp/m11-cache
python -m bil.evaluation.m11_replay --data data --output /tmp/m11-cache --stage development
python -m bil.evaluation.m11_replay --data data --output /tmp/m11-cache --stage lebron
python -m bil.evaluation.m11_run --data data score --cache /tmp/m11-cache \
  --baseline data/processed/openrapm/v3-run/baseline.npz --output /tmp/m11-score
```

The scorer checks native EI and DARKO possession predictions and projected
DARKO margins against the archived M9.6 capture. Native paired MSE and
daily margin RMSE must match #305/#310 within `1e-6` before M11.3. The
M9.6 parity head and the shared-context views have distinct estimands.
Native LEBRON and OpenRAPM possession MSE also reproduce their frozen
release receipts. For canonical PIPM, BPM, or frontier data, pass
`--adapter MODEL PARQUET CONFIG_HASH` for each separately frozen model.
