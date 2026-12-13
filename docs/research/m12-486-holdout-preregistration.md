# #486 holdout preregistration (frozen before holdout evaluation)

Status: frozen 2026-12-13, before any holdout-fold training or evaluation for
this study. No holdout result has been computed under this protocol. Two
things must be stated plainly:

- The 2019–2022 folds are **already exposed** (retrospective screen).
- The holdout below is labelled **feature-unexposed / study-exposed**: the
  processed 2023 and 2024 matchup frames exist on disk and split-half
  stability diagnostics for those seasons were published with the committed
  validator JSON, but no correction arm has been trained or scored on
  2023–24 or 2024–25. Treating those seasons as a clean holdout is a
  **lead-chosen documented assumption made reversible by this note**; a
  maintainer may reclassify it, in which case any holdout number reported
  later is descriptive only.

## Holdout cohort

- Seasons (start-year labels): **2023** (`2023.parquet`, 2023–24) and **2024**
  (`2024.parquet`, 2024–25) from `data/processed/matchups-v2-remediation`,
  built by `bil.features.defensive_tracking_v2` at cutoff 2026-07-01.
- Evaluation folds are chronological: fold 2023 trains only on seasons
  closing before its opening day; fold 2024 likewise, and may use fold-2023
  opening panels only through the frozen expanding-season rule below.
- Nothing in this protocol may be revised after the anchor extension lands
  without a dated amendment that preserves this version.

## Candidate arms (frozen)

| Arm | Features |
| --- | --- |
| `shooting_conversion` | `two_fg_pct`, `three_fg_pct` |
| `playmaking` | `assist_rate`, `potential_assist_rate`, `fta_rate`, `foul_rate`, `tov_rate` |
| `full` | Union of every arm defined in `bil.models.matchup_v2.ARMS` before the residual arms are added (difficulty, roles/help, shot volume, shooting conversion, luck-adjusted shot quality, playmaking; de-duplicated, in definition order) |

`potential_assist_rate` stays in `playmaking` even though
`matchup_potential_assists` is constant zero in all nine pinned source files
(see the #486 section of `m12-data-remediation.md`); dropping it would
redefine the arm. No other arms are candidates; the residual, difficulty,
roles/help, and shot-volume arms are diagnostics only.

## Frozen feature and tuning rules

- As-of features: `bil.features.defensive_tracking_v2.as_of_features` with the
  default 365-day trailing window, strictly-before request dates only, league
  conversion means ending the day before the request, `league_pseudo=50`
  attempts, and residual pseudo-count 50. No feature may be added, dropped,
  rescaled, or window-changed for the holdout.
- Court head (`bil.models.matchup_v2.correction_model`): pseudo-exposure in
  {500, 1500, 2500} and ridge alpha in {30, 100, 300}, selected by the minimum
  player-grouped 4-fold weighted squared error inside the outer training
  sample only; ties resolve to the smallest pseudo, then smallest alpha
  (the tuple ordering in the code). The exposure gate is `n / (n + pseudo)`;
  zero exposure returns the exact box prior.
- Opening-day head (`bil.models.matchup_v2.opening_correction`): expanding-
  season validation over completed prior opening panels; box-only wins unless
  a tuned head strictly beats the box-only validation error; requires at
  least two prior panels, otherwise box-only. Tie-breaking is exactly as
  coded (largest pseudo/alpha on an exact error tie). Training K0 targets are
  rebuilt per season with that season's closing penalties, never the
  final-origin evaluation penalties.
- Reported slices are frozen: court regular/playoff MSE deltas with
  game-clustered 95% intervals; opening K0 RMSE deltas overall and in the
  `<15 mpg`, `15–25 mpg`, `≥25 mpg` slices with player-clustered 95%
  intervals, for both the court-tuned and chronological heads.

## Decision rule (frozen)

An arm is supported on the holdout only if **all** holdout gates pass:

1. regular-season court MSE delta 95% interval entirely below zero;
2. playoff court MSE delta 95% interval entirely below zero;
3. chronological-head overall K0 RMSE delta 95% interval entirely below zero;
4. chronological-head `<15 mpg` K0 RMSE delta upper bound **≤ +0.05**.

Anything else is reported as not supported, with every slice shown regardless
of outcome. The court-tuned head is reported for comparability but cannot by
itself support promotion (its 2019–2022 shooting-conversion K0 upper bound
breached the guardrail).

## Anchor extension: exact prerequisites (currently blocking)

The #221/#249 box anchor (`issue-249-shrinkage-v2`, index SHA-256
`a67239dae866a1b4f969a6b9cf0e0b7a5553fb9094a26c7e6826c15148438ba8`) covers
folds 2019–2022 only. `bil.models.matchup_v2_anchor` derives the frozen fold
specs (`registered_anchor_spec`) and re-verifies archive hashes
(`verify_anchor_archive`); both reproduce the 2019–2022 index exactly.
`anchor_extension_blockers` for holdout seasons currently reports:

- 2023: season outside `AUTHORIZED_SEASONS` (ends 2022); no #28 calendar
  entry for 2023; no registered contiguous evaluation fold for 2023. (A
  frozen origin closing 2022 exists, so the training side is the smaller
  gap.)
- 2024: additionally, no calendar entry for training season 2023 and no
  frozen #28 origin closing 2023.

Before any holdout replay, upstream must therefore land, in order: (1) #28
targets extended through 2024–25 (authorized seasons, calendar, evaluation
labels incl. K0 targets, target pins, frozen origins closing 2023/2024);
(2) the #249 tracking/SPM reference folds recomputed with that frozen recipe
for 2023/2024, reproducing the 2019–2022 anchor hashes unchanged; (3) only
then this preregistered replay, run once.

## Out of scope

Prospective `COMMIT_DATED`/`CAPTURED` builder visibility (blocked on #483
receipts), anthropometric centering (#487 returned null; box-prior centering
alone satisfies the issue's "and/or"), and deleting
`matchups-v2-reviewed` (needs maintainer approval).
