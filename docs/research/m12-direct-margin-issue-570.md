# Direct future-margin model from #548 ratings, isolated vs the ten-arm reference (#570)

**December 12, 2026 · Original design · retrospective replay (development evidence) · no prospective claim**

Module: `src/bil/models/m12_direct_margin.py` (`bil.models.m12_direct_margin`, version
`m12-direct-margin-issue-570-v1`). Tests: `tests/test_m12_direct_margin.py` (12 synthetic
tests). Frozen inputs reused, never modified: #548 dated ratings
(`bil.models.m12_impact`, cached ratings CSV SHA-256 `7cdfb3f4…`), #553 dated pace
forecast (cached predictions CSV), #536 ten-arm replay fixture
(`bil.evaluation.m12_reference`, regenerated with the official replay for this run;
ensemble margin MSEs reproduce the #536 pins with max gap 0.0), and the m11
frozen-sigma probability form (`bil.evaluation.m11.calibrate`).

**Evidence class.** Retrospective replay only. Gold 2023–25 was previously
inspected and Silver 2025–26 is development-exposed, so nothing here is a
prospective claim. The ten-arm comparator is the frozen #536 replay, which
#541 qualified `retrospective_only` for nine arms (`ei_daily`
`conditionally_ready`); the full ten-arm reference remains the hurdle, and
per the issue falsification rule a margin gain cannot establish superior
player attribution or justify tuning on the future decision window.

## Scheme

One example per regular-season game (3,680 built of 3,690 loader games in
2023–25; the 10 not in the #536 fixture are excluded by key alignment):

- **Features (known at origin, identical control for all direct arms).**
  Minutes-weighted #548 net-rating difference on projected minutes (same
  `project_minutes` rule as #536: team's last 10 strictly-earlier games,
  rescaled to 240), slot-sum scale `sum(minutes/48 · net)` home minus away —
  the same scaling as `m11.game_raw`. Pace enters asymmetrically: only the
  possession-form arms (`direct_possession`, possession-form control) use
  the #553 dated `pace_candidate` at origin (0 fallbacks needed); the
  game-trained arms use no pace (learned slope on slot diffs), and the
  ten-arm/`team_daily` arms use the frozen #536 constant pace absorbed in
  their heads. Game-trained vs ten-arm is therefore effectively
  pace-matched. Home is the
  constant home-minus-away indicator 1. **Rest/travel are not joined**: the
  game-context ledger was not consumed by this runner, so every direct arm
  uses home only (stated, not silent). #536's projected view also carries no
  rest term, so the comparison is matched on this axis.
- **As-of ratings.** #548 rating table at the game date under that season's
  own fold (`gold_2023_24` / `gold_2024_25` / `silver_2025_26`), strictly
  earlier origins. One game (2024-12-09) has no rating origin on its played
  date (its #548 `known_day` shifted); the most recent origin strictly
  before it is used — never a later one — counted once in the evidence
  (`stale_origin_fallback_strictly_earlier = 1`).
- **Labels and maturity.** Realized margin (cross-checked against the #536
  fixture margin for every aligned key). A game enters a fit only when
  `known_ord = day + 1` is strictly before the fit checkpoint.
- **Frozen weights, weekly cadence.** Checkpoints are the first game date of
  each Monday-week in the eval season (25 per fold, mirroring #548).
  (1) *Possession-trained*: no game-level refit —
  `margin = (pace/100) · netdiff_slots`. (2) *Game-trained*: ridge
  (λ = 10 on the slope, unpenalized intercept) of margin on `netdiff_slots`,
  fit on the expanding matured pool (pre-season games from earlier folds'
  rating vintages in identical pp100 units, fold label recorded per game,
  plus in-season matured games), refit weekly and frozen before that week's
  games. With < 30 matured games the game-trained arm falls back to the
  possession form at the pool-median pace, labelled `fallback` (only the
  opening weeks of Gold 2023–24: first checkpoint pool 0; by season end the
  pools are 1,173 / 2,387 / 3,611 games for the three folds).
- **Level reconciliation (single counting).** A #548 possession prediction
  is `I + Σoff − Σdef` per 100, so in the home-minus-away margin `I` cancels
  exactly and #548 has no home coefficient: the possession arm's intercept
  is 0 *because of* that cancellation, not by omission of a level. Every
  direct prediction has the asserted form
  `a + b·netdiff_slots + home_coef·home` only (tested by construction). The
  game-trained intercept therefore *is* the learned home term: frozen
  values settle at a ≈ +1.9…+2.3 points with slope b ≈ 1.09…1.13 (slot
  units), vs the possession slope pace/100 ≈ 1.00. The possession arm's
  bias (−2.25 / −1.74 / −1.69 by fold) is approximately the missing home
  level (the learned intercept is +1.9…+2.3; the remainder is slope/scale).
- **Arms.** `direct_possession`, `direct_game_trained`,
  `ten_arm_reference` (#536 `ensemble_all_projected`), `team_daily`
  (#536 projected arm), and two minutes controls with identical projected
  minutes/home and the #548 prior-only diff in place of the full diff:
  `minutes_matched_control` (possession form, uncalibrated) and
  `minutes_matched_control_trained` (identical weekly ridge/checkpoints on
  the prior diff, fitted intercept/slope — the like-for-like calibrated
  control, added in the #603 repair). The residual-value verdict requires
  **both** like-for-like contrasts to agree in sign (possession vs
  possession-form control AND game-trained vs game-trained control); the
  mixed game-trained-vs-uncalibrated-control delta mixes calibration value
  into the residual estimate and is retired as a primary contrast.
  Identical game keys via `m12_reference.align_keys`, fail-closed (tested).
- **Win probabilities.** Frozen-sigma form `Φ(margin/σ)` clipped (m11 form):
  direct/control σ is the checkpoint's matured-pool residual RMSE, frozen
  at fit time (possession σ in evidence per checkpoint); ten-arm σ = RMS
  over all 12 frozen projected head sigmas in the #536 manifest (ten arms
  plus `team_daily` and `hca`) = 13.595 — **kept** for comparability with
  the pre-repair run. The ten-arm-only RMS is 13.502 (reported in the
  evidence, not used); switching to it would move pooled-Gold ten-arm log
  loss from 0.6016 to 0.6015 (Silver 0.5928 → 0.5927), i.e. no headline
  change. All sigmas are pre-2023 development quantities, never eval
  outcomes; `team_daily` uses its fixture frozen-head probabilities.
- **Scoring.** Per fold: margin RMSE/MAE/bias, win log loss, reliability
  bins (10 fixed bins, in evidence), margin calibration slope (in-slice
  diagnostic refit, never decides), and game-level paired bootstrap
  (10,000 draws, seed 535) for ΔRMSE (primary) and Δlog-loss on the four
  primary contrasts.

## Headline paired results (retrospective replay)

ΔRMSE is candidate − control (negative favours the candidate); intervals
are game-level paired bootstraps, 10,000 draws, seed 535.

| Fold (n games) | direct_game RMSE | direct_poss RMSE | ten-arm RMSE | team_daily RMSE | poss. control RMSE | trained control RMSE |
| --- | --- | --- | --- | --- | --- | --- |
| Gold 2023–24 (1230) | 14.192 | 14.336 | **14.005** | 14.155 | 15.416 | 14.954 |
| Gold 2024–25 (1225) | 13.992 | 14.097 | **13.863** | 14.027 | 15.515 | 14.931 |
| Silver 2025–26* (1225) | 14.617 | 14.744 | **14.414** | 14.544 | 16.170 | 15.508 |
| Gold pooled (2455) | 14.093 | 14.218 | **13.934** | 14.091 | 15.466 | 14.942 |

\* Silver is development-exposed and decides nothing (reported alongside).

| Contrast (ΔRMSE [95%]) | Gold 2023–24 | Gold 2024–25 | Silver* | Gold pooled |
| --- | --- | --- | --- | --- |
| game_trained − ten_arm | +0.187 [+0.071, +0.307] | +0.129 [+0.029, +0.232] | +0.203 [+0.092, +0.315] | +0.159 [+0.079, +0.238] |
| possession − ten_arm | +0.331 [+0.175, +0.491] | +0.234 [+0.079, +0.385] | +0.330 [+0.167, +0.490] | +0.283 [+0.173, +0.392] |
| possession − poss._control (like-for-like, uncalibrated pair) | −1.080 [−1.332, −0.827] | −1.417 [−1.721, −1.114] | −1.426 [−1.713, −1.135] | −1.248 [−1.445, −1.047] |
| game_trained − trained_control (like-for-like, calibrated pair) | −0.762 [−0.979, −0.544] | −0.938 [−1.203, −0.672] | −0.891 [−1.149, −0.638] | −0.849 [−1.023, −0.674] |

Win log loss tells the same story (Gold pooled: ten-arm 0.6016,
game-trained 0.6085, possession 0.6138, team_daily 0.6097, possession-form
control 0.6752, trained control 0.6522; Δlog-loss game-trained − ten-arm =
+0.0069). Game-level tuning buys only ≈0.10–0.15 RMSE over the possession
form (mostly the learned home term and slope ≈1.1). The on-court residual
beyond the #548 prior is worth **≈0.85 RMSE on the like-for-like calibrated
pair** (per-fold 0.76–0.94; pooled [−1.023, −0.674]) and **≈1.25 RMSE on
the like-for-like possession-form pair** (per-fold 1.08–1.43). The
pre-repair headline contrast (game-trained vs the *uncalibrated* control,
−1.37 pooled) mixed calibration value into the residual estimate and is
retired; the sign of the residual value survives on both like-for-like
pairs, the magnitude is form-dependent as stated. Pooled
Gold, `direct_game_trained` (14.093) is effectively tied with the simple
`team_daily` baseline (14.091) — the #548 ratings add nothing measurable
over rolling team form at game level once minutes are matched, even though
they clearly beat their own prior-only control.

**Verdicts (falsification).**

- *vs ten-arm*: game-training does **not** beat the frozen ten-arm
  reference in either Gold fold (ΔRMSE positive, intervals exclude 0
  pooled). **Retain the ten-arm reference**; do not promote the direct
  model on margin evidence. (Silver agrees in sign but is exposed.)
- *vs minutes controls (both like-for-like pairs must agree)*: the
  possession-form pair (−1.08 / −1.42 per Gold fold) and the calibrated
  pair (−0.76 / −0.94) are both negative with intervals wholly below zero
  in each Gold fold, so `residual_value_supported` holds under the
  both-contrasts rule (encoded in `verdicts_from_summaries`). The on-court
  residual in #548 carries real future-margin value beyond projected
  minutes/home (and pace where the form uses it). This is a statement
  about the residual as a whole, **not** evidence of superior player
  attribution, and it does not justify tuning on the future decision
  window.
- The possession arm's level-free game-key MSE (198.17 pooled Gold, below)
  shows most of its deficit vs game-trained is the missing home level, not
  rating quality; even level-free it remains behind the ten-arm (194.16).

Calibration: margin slopes (in-slice diagnostic) are 0.995–1.064 for
game-trained, 1.10–1.17 for possession, 1.05–1.10 for ten-arm, 3.3–5.0 for
the possession-form control (prior diffs are compressed by construction)
and 1.14–1.39 for the trained control. Worst
reliability-bin deviation (bins with n ≥ 50) is ≤0.13 for direct arms and
≤0.08 for ten-arm across folds; full bins are in the evidence JSON.

## Rating grading (secondary — cannot establish attribution superiority)

Game-key grading on the same margins (`arm_metrics` patterns; level-free =
MSE − bias², calibrated = in-slice diagnostic refit), Gold pooled:

| Arm | MSE | Level-free MSE | Calibrated MSE (diagnostic) |
| --- | --- | --- | --- |
| direct_possession | 202.14 | 198.17 | 197.62 |
| direct_game_trained | 198.61 | 198.49 | 198.49 |
| minutes_matched_control | 239.18 | 235.44 | 222.38 |
| minutes_matched_control_trained | 223.27 | 223.16 | 222.73 |
| team_daily | 198.57 | 198.54 | 198.27 |
| ten_arm_reference | 194.17 | 194.16 | 193.98 |

Possession-key grading is the verbatim #548 grading at common later
possessions (reused evidence, secondary; **gap disclosed**: this compares
#548's own parts on #548 keys — there is no ten-arm grading at shared
possession keys in this study, see Limitations): combined vs on-court-only vs
prior-only MSE is 14053.5 / 14055.7 / 14071.2 (Gold 2023–24, n=240,310),
14252.2 / 14254.4 / 14273.1 (Gold 2024–25, n=238,656), and
14155.0 / 14157.8 / 14175.1 (Silver, n=243,414). Read strictly as
secondary: the #548 rating predicts future actual points better than its
prior-only component, and its level-free game-margin version is close to
the game-trained arm — but none of this establishes that #548 attribution
is superior to any ten-arm member's, and the ten-arm margin MSE remains
the best game-level number above.

## Slices (Gold pooled unless noted; n per slice)

Definitions (all strictly-earlier box-history features): *exposure* =
max-team new-to-team projected-minutes share ≥ 0.20 (player did not appear
for the current team last season); *trades* = a rotation player (≥12
projected minutes) appeared for a different team this season, game on/after
that season's deadline (2024-02-08 / 2025-02-06 / 2026-02-05); *rookies* =
max-team debut-season projected-minutes share ≥ 0.15 (first NBA appearance
this season); *playoffs* separate below.

| Slice (Gold pooled n) | game_trained RMSE | ten-arm RMSE | Δ game−ten [95%] | Δ game−trained_ctrl [95%] | Δ poss−poss._ctrl [95%] |
| --- | --- | --- | --- | --- | --- |
| exposure_new_players (2199) | 14.101 | 13.942 | +0.159 [+0.073, +0.241] | −0.884 [−1.068, −0.705] | −1.276 [−1.489, −1.070] |
| trades_after_deadline (729) | 14.095 | 13.975 | +0.120 [−0.017, +0.251] | −1.032 [−1.360, −0.712] | −1.708 [−2.078, −1.337] |
| rookies_debut_heavy (806) | 13.852 | 13.694 | +0.158 [+0.021, +0.295] | −1.490 [−1.815, −1.167] | −2.214 [−2.582, −1.852] |

Per-fold slice n: exposure 1085 / 1114 / 1149, trades 346 / 383 / 328,
rookies 400 / 406 / 521 (2023–24 / 2024–25 / Silver). The traded slice is
the only pooled slice where the ten-arm advantage over game-training is
not significant (interval touches 0) — noted as a slice reading, not a
decision (Silver trades Δ is +0.365 [+0.184, +0.550], opposite direction
of any "trades favour the direct model" claim). The exposure slice covers
89% of Gold games at the 0.20 threshold, so it is close to the full-fold
reading; its per-fold Δ vs ten-arm (+0.203 / +0.116 / +0.216) matches the
headline. Rookie-heavy games show the largest like-for-like
residual-value gap (calibrated pair −1.49 pooled; possession pair −2.21),
consistent with on-court updates mattering most where debut-season players
take rotation minutes — still retrospective and still behind the ten-arm
there. (Pre-repair slice Δs vs the uncalibrated control were larger
because they mixed calibration value in; see the headline restatement.)

**Playoffs** (separate; direct arms unavailable — the cached #548 ratings
CSV contains regular-season origins only, so no direct playoff examples
exist): Gold playoffs n=166, ten-arm RMSE 16.325 / log loss 0.6399 vs
team_daily 16.066 / 0.6395; Silver playoffs n=85, ten-arm 16.723 / 0.6843
vs team_daily 15.816 / 0.6498. The frozen ten-arm is *worse* than the
simple team baseline in both playoff cohorts — consistent with #536's
inconclusive playoff ensembles — and no direct-model playoff claim is made.

## Limitations

- Retrospective replay throughout (Gold previously inspected, Silver
  development-exposed); #548/#553/#536 inputs are retrospective date
  proxies. No prospective readiness is claimed for any arm here (#541).
- Pre-season game-trained training rows use earlier folds' #548 rating
  vintages (the only cached definitions; identical pp100 slot units, fold
  recorded per game). A same-vintage pre-season fit would require
  re-running #548 pseudo-folds and was not done.
- Game-trained ridge λ = 10 and the 30-game fallback floor are frozen
  design choices, not tuned; σ for direct arms is the in-pool residual
  RMSE (no shrinkage), so win probabilities are only as calibrated as that
  pool. Ten-arm σ is an RMS of dev head sigmas — a stated approximation,
  since the fixture stores no ensemble probability.
- Rest/travel/back-to-back are excluded from all direct arms (ledger not
  joined); any schedule-density effect is absorbed into residuals and the
  intercept. Home is constant in home-minus-away form.
- One stale-origin fallback game; 10 loader games excluded by fixture-key
  alignment; exposure slice is broad (see above).
- Slice features are box-history proxies (new-to-team, debut-season,
  traded-in-season), not roster-transaction records.
- **Possession-key grading gap (disclosed):** the possession-level grading
  reused here is #548's own combined/prior-only/on-court-only grading on
  #548 possession keys. There is **no grading of the #548 rating against
  the ten-arm at shared possession keys** in this study (the #536 fixture
  stores no lineup keys to join), so no possession-level superiority claim
  vs the ten-arm is supported. The lead files a separate follow-up for a
  shared-possession-key grading.
- Pace is used only by the possession-form arms (see Scheme); schedule
  density (rest/travel/back-to-back) is excluded from every arm.

## Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src
# 1) frozen #536 fixture (official replay; ~1 min, refuses overwrite):
python -m bil.evaluation.m12_reference \
  --data "$ROOT/data" \
  --benchmark "$ROOT/data/processed/m11/issue-349-m11-final/m11" \
  --analysis "$ROOT/data/processed/m11/issue-349-m11-final/analysis.json" \
  --output /private/tmp/bil570/reference-v1
# 2) this study (ratings/pace CSVs are the cached #548/#553 run outputs):
python -m bil.models.m12_direct_margin \
  --data-root "$ROOT/data" \
  --ratings-csv /private/var/folders/3v/1hxvmw1s3_sdqzk17lv2bmgc0000gn/T/opencode/m12548/ratings.csv \
  --pace-csv /private/var/folders/3v/1hxvmw1s3_sdqzk17lv2bmgc0000gn/T/opencode/m12pace553/predictions.csv \
  --evidence-548 /private/var/folders/3v/1hxvmw1s3_sdqzk17lv2bmgc0000gn/T/opencode/m12548/evidence.json \
  --reference-fixture /private/tmp/bil570/reference-v1 \
  --output /private/tmp/bil570/evidence-repair.json
```

Reference run (post-repair): evidence JSON SHA-256 `6dc3c354…26926`
(runtime/memory telemetry inside is non-byte-reproducible), runner wall
time 7.7 s at
10,000 bootstrap draws after the fixture replay, peak RSS ≈ 0.74 GiB.
Both outputs refuse overwrite and must stay outside the repo; the data
tree and archived #349 files are read only. `--run-reference-replay`
regenerates the fixture with the official #536 replay instead of step 1.
