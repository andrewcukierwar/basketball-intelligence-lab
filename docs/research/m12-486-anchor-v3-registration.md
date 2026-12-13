# #486 anchor extension v3 registration (issue #630)

Status: registered 2026-12-13 under `docs/research/m12-486-holdout-preregistration.md`
(frozen before any holdout correction was trained or scored). This note
registers `issue-249-shrinkage-v3-holdout`, a NEW versioned anchor. The frozen
#249 archive (`issue-249-shrinkage-v2`, index SHA-256
`a67239dae866a1b4f969a6b9cf0e0b7a5553fb9094a26c7e6826c15148438ba8`) is untouched.

## STEP-0 anchor recipe trace

The #249 builder is `bil.models.tracking_shrinkage_run.fit_tracking_trial`
(auxiliary entry in `docs/agent-runs/2026-11-30-tracking-shrinkage-results.md`).
Per fold `y` (2019-2022) it:

1. takes the #28 frozen origin `contiguous@<cutoff>` closing `y-1`
   (training seasons 2018..y-1, K365 labels from `targets.csv`),
2. builds the training panel with `_training` (box `feature_matrix` plus
   raw/shrunk/recency/regular tracking rates via `estimate_tracking_rates`,
   pseudo-exposure `[500, 500, 50]`, half-lives `[730, 365, 365]` days),
3. fits with `fit_tracking_models` — the box candidate is refit with
   `fit_candidate(CANDIDATES["full"])` and must match the stored #30 fit
   (`check_reference`), and the raw-tracking defense must match the stored
   #38 fit — then matched variants (`box_matched`, `unshrunk`, `shrunk`,
   `recency`) on the complete-feature cohort, plus the regular-only
   sensitivity (`fit_prior` on `DEFENSE + TRACK`, weight `n/(n+1000)`),
4. fits team context on season `y-1` rows, snapshots opening priors for
   players with prior-season history, and forecasts every held-out
   possession (`_snapshot`, `_held_out`), re-verifying the two pinned #38
   court anchors (box and original tracking) to `1e-9`.

STEP-0 proof (before any extension code): running the unmodified
`fit_tracking_trial` to a fresh directory reproduced every 2019-2022 fold
input hash, row manifest, context slopes and row counts of the frozen v2
index exactly (48.2 s; only the index-level `seconds`/protocol fields
differ, as expected).

## Extension recipe (identical procedure, new seasons)

`bil.models.matchup_v2_anchor_ext.build_anchor_v3` reuses the traced helpers
(`_training`, `_snapshot`, `_held_out`, `fit_tracking_models` for 2019-2022,
`model_record`, `_forecast_keys`) unchanged. Successor loaders cover only
what the frozen pins stop short of:

- Seasons 2018-2024 (`EXTENDED_SEASONS`), folds 2019-2024. Fold 2023 trains
  on the frozen origin closing 2022 (`contiguous@2023-06-13`); fold 2024
  trains on the new origin closing 2023.
- Calendar: first/last expected game date per season from
  `game_reconciliation.parquet` (the `season_calendar_and_strata` query).
  Derived 2018-2022 spans are asserted equal to the frozen #28 calendar.
  2023: `2023-10-24`..`2024-06-17`; 2024: `2024-10-22`..`2025-06-22`.
- Origin rule (exact, from `rapm.targets.origin_schedule`): cutoff is the
  day after the closing season's last calendar date — playoffs included,
  because the calendar last date is the last expected game, not the last
  regular-season game. Closing 2023 ⇒ `contiguous@2024-06-18`; the outer
  evaluation origin closing 2024 ⇒ `contiguous@2025-06-23`.
- Extended #28-style labels (`build_extended_targets`): canonical rows via
  `SEASON_PINS` (identical pins to `TARGET_PINS` for 2018-2022); penalties
  selected by the frozen search (`select_penalties`: shared grid, then
  defense, then offense, game-grouped 5-fold CV) on the extended rows —
  K365 at the origin closing 2023, season-only K0 at the outer origin
  closing 2024 for evaluation labels. Nothing is carried over from the
  frozen penalties and nothing is tuned on holdout correction results.
- Box logs 2023/2024: snapshots `data/raw/2023-24/issue-52-v1`
  (snapshot SHA-256 `acf17139…`) and `data/raw/2024-25/issue-52-v1`
  (`e34398e7…`), loaded with an extended data-end gate (2025-07-01)
  mirroring `targets.DATA_END`; pin shape identical to `checked_logs`.
- Tracking 2023/2024: `defensive-tracking-refresh-2026-11-29/
  game_matchups_{2024,2025}.parquet` (SHA-256 `e83b1d20…`, `a3b4c3c1…` —
  the same digests recorded as `source_sha256` in the
  `matchups-v2-remediation` manifest), linked with the unchanged
  `link_tracking` procedure.
- Deviations, recorded plainly: (i) for folds 2023/2024 the #30/#38
  reference comparisons and the pinned-anchor reproduction check are
  unavailable because no such archives exist for the new seasons — the
  fits themselves are the identical calls, and
  `anchor_max_abs_prediction_gap` is recorded as `null` with
  `reference_reproduction: unavailable_no_issue_38_archive_for_extended_season`;
  (ii) no primary-K365 label set is computed at the outer origin closing
  2024 because no fold trains on it (only its K0 evaluation labels are
  used); (iii) the v3 index protocol field pins the holdout
  preregistration instead of the #249 shrinkage protocol.

## Registration (hashes)

Built by `build_anchor_v3` (plus `build_extended_targets`) in a single run:
targets 461.2 s, anchor fits 69.5 s (all six folds), machine-local.

- v3 index SHA-256: `5c9a30333332506801793dbea6a8b3f263e510b09314019c3fefc1a026f01f52`
  (`data/processed/tracking_spm/issue-249-shrinkage-v3-holdout/index.json`, gitignored artifact).
- Fold 2023 inputs: court `600cceb2…`, dated-support `ab5e161f…`,
  fits `32ed7765…`, opening `477774f6…`, training `3a01fdda…`
  (full digests in the v3 index; rows 223264, cutoff `2023-06-13`, opening `2023-10-24`).
- Fold 2024 inputs: court `fdf932cb…`, dated-support `22fd19d1…`,
  fits `fa3dae20…`, opening `ff0cf029…`, training `90b0e489…`
  (rows 221940, cutoff `2024-06-18`, opening `2024-10-22`).
- Extended origin closing 2023 (`contiguous@2024-06-18`): penalties
  offense/defense `2000/4000` (CV-selected, 13 evaluations), input digest
  `df1b70da2c60c864608e069c84becba57f04b9d76840c87c48e6ff4b0a61d103`,
  rows 1289416, seasons 2018-2023.
- Outer evaluation origin closing 2024 (`contiguous@2025-06-23`, K0):
  penalties `2000/4000` (CV-selected, 14 evaluations), input digest
  `5535a8911b22e531d1fd2a1361658837e8a86b000eb4502d6e1947e7d92eab3a`,
  rows 1511356, seasons 2018-2024.
- Extended label CSVs in the v3 directory: `ext_training_labels.csv`
  SHA-256 `fd0900b3d0e4d17630b924dcce1477d5b2d43148a12d0ff3cd688e2dd54bd193`;
  `ext_evaluation_labels.csv` SHA-256
  `7312541c1b16e12bbd4e4f4b2bcb726528ec1def758abbf8956ed14a93d16876`.
  Label digests per season are recorded in `ext_targets.json` / the index.
- Source receipts: 2023 box snapshot `acf17139…` (1312 games), tracking
  `e83b1d20…` (26329 regular + 1681 playoff linked defender-games);
  2024 box snapshot `e34398e7…` (1314 games), tracking `a3b4c3c1…`
  (26269 + 1801).

Reproduction check: `verify_reproduction(v3_index, v2_index)` is all-true
for 2019-2022 (byte-identical fold inputs), and the data-present test in
`tests/test_matchup_v2_anchor_ext.py` asserts the same.

`anchor_extension_blockers` resolution: with the extended registration
(authorized seasons 2018-2024, extended calendar, frozen origins closing
2022 and 2023, folds 2023/2024) the blocker list is empty for both holdout
seasons; on the frozen inputs it still reports every missing piece (tested).
