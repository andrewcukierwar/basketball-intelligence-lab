# #486 defense engine completion note

Retrospective, already-exposed 2019–2022 cohort unless stated otherwise.
Evidence JSON for the placebo study was written outside the repo
(`/tmp/486-placebo.json`, `/tmp/486-placebo-seed2.json`); the numbers below are
the record. The frozen `defensive_tracking.py` (v1) was not modified.

## Leakage / placebo verdict

The shooting-conversion court gain looked surprising next to the near-zero
split-half stability of raw defended 2P%/3P%. The audit found **no code
leakage**, and the gain is concentrated in 2P conversion:

- Control (retrain + rescore, subset of arms) reproduces the committed
  shooting-conversion numbers exactly: regular court MSE
  −0.000384 [−0.000439, −0.000329], playoffs −0.000356 [−0.000577, −0.000142].
- Ablations: `two_only` regular −0.000359 [−0.000405, −0.000313], playoffs
  −0.000246 [−0.000432, −0.000056]; `three_only` regular −0.000017
  [−0.000044, +0.000009] (crosses zero), playoffs −0.000147
  [−0.000282, −0.000016]. League pseudo-counts 0/10/200 give regular
  −0.000336/−0.000347/−0.000450, all below zero — the 50-attempt shrinkage is
  not the driver.
- Player-destroying placebos (features permuted within season, then training
  and scoring rerun, seed 20261213) kill the gain: shuffled across
  player-dates, regular +0.000012 [+0.000006, +0.000018]; shuffled within
  date (date league totals preserved), regular +0.000026
  [+0.000020, +0.000031]; playoff intervals cross zero and chronological K0
  intervals cross zero in both. A second seed (+999) gives regular
  +0.000010/+0.000023. Playoff placebo point estimates stay within about
  0.00003 of zero (≤9% of the original −0.000356).
- Shuffling dates **within** each player-season preserves per-player season
  totals and the gain persists (−0.000479 regular). That placebo moves
  later-season counts into earlier windows, so it is not a leakage test for a
  player-trait feature; it only shows the exact day alignment is not needed.
- Direct code tests pin the as-of contract: same-day and future games are
  excluded from both player history and league means, the league window ends
  the day before the request, and the 365-day cap excludes day −366 for both.

Precise statement: the predictive association is tied to correctly assigned,
strictly prior defender history and is mostly 2P conversion; there is no
evidence it is manufactured by the aggregation, the league-mean denominator,
the exposure gate, or the training pipeline. Why a pooled 365-day shrunk rate
predicts while half-season raw rates look unstable is not established —
plausible contributors are the larger pooled denominators and persistent
team/scheme/schedule effects proxied by defended 2P%. This remains a
retrospective screen on exposed folds, not promotion evidence.

## API move and identity proof

- `bil.features.defensive_tracking_v2.as_of_features(...)` is the typed public
  API: strictly-prior trailing-window rates per request row, with
  `partial_possessions`, `status`
  (`missing`/`invalid`/`zero_exposure`/`observed`), and `evidence_tier`
  (from the latest in-window game when the frame carries one). Parameters
  `league_pseudo`, `residual_pseudo`, `window_days` default to the original
  50/50/365 behaviour. `latest(frame, requests)` remains as a legacy
  (rates, exposure) wrapper.
- `bil.models.matchup_v2` holds `ARMS`, `fit_correction`, `correction_model`,
  and the opening-day head `opening_correction`.
- `bil.models.matchup_v2_validate.run(...)` holds the full validator
  (court + K0 + stability) with optional `arms`, `tracking_override`,
  `league_pseudo`, and `seasons` parameters used by the placebo study;
  defaults are the original behaviour. `scripts/matchup_v2_validate.py` is
  now a thin CLI wrapper that re-exports the src API.
- `bil.models.matchup_v2_anchor` derives frozen #249 anchor specs, verifies
  archive hashes, and enumerates extension blockers.
- Identity proof: the refactored validator output is **byte-identical** to
  the pre-refactor output and to the committed
  `matchup-chronological-k0.json` (SHA-256
  `1680129367013e21bfbd0db0ad7e749412afe183f3ac3ce31dc734f1377608b1`).

Choice recorded: the script was replaced by a thin CLI wrapper over src
rather than kept as a second copy of the logic.

## Preregistration and remaining blockers

`m12-486-holdout-preregistration.md` freezes the candidate arms
(`shooting_conversion`, `playmaking`, `full`), the as-of/tuning rules, and a
four-gate decision rule for the 2023–24/2024–25 holdout before any holdout
evaluation. The holdout replay (stretch item) was **not** run: the anchor
cannot be extended in bounded scope. `registered_anchor_spec` +
`verify_anchor_archive` reproduce all 2019–2022 anchor hashes (tested;
real-data test skips without the pinned archive), and
`anchor_extension_blockers` shows exactly what is missing — #28 authorized
seasons/calendar/evaluation labels end at 2022, there is no registered fold
for 2023/2024, and no frozen origin closing 2023 for the 2024 fold.

Other remaining blockers, unchanged: prospective `COMMIT_DATED`/`CAPTURED`
visibility needs #483 capture receipts (the retrospective builder refuses
those tiers); anthropometric centering is moot after the #487 null (issue
allowed box-centering "and/or"); `matchups-v2-reviewed` deletion needs
maintainer approval and was not touched. `matchup_potential_assists` is
constant zero in all nine pinned source files, so `playmaking`'s
`potential_assist_rate` contributes zero — disclosed in
`m12-data-remediation.md` §486 and frozen as-is in the preregistration.
