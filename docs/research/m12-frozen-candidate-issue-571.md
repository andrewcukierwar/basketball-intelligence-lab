# #571 — Frozen candidate: direct vs simulated forecasts on a common set

Parent #48. Implementation: `src/bil/models/m12_frozen_candidate.py`
(`m12-frozen-candidate-issue-571-v1`), tests `tests/test_m12_frozen_candidate.py`.
Evidence class: retrospective replay only (development evidence; Gold
2023–25 previously inspected, Silver 2025–26 development-exposed). No
prospective claim is made anywhere in this study.

**Headline (retrospective replay, common set n=300, 25 nonempty weeks).**
Ten-arm RMSE 14.118 / log loss 0.6132 remains best. `direct_game_trained`
14.272 (ΔRMSE vs ten-arm **+0.155**, week 95% CI [−0.035, +0.339]) and
`simulated` 15.764 (Δ **+1.647** [+1.052, +2.224]) fail the coverage gate
first (300/1,225 = 24.5% < 95%; recorded reason `insufficient_coverage`)
and independently fail the relative, interval and log-loss gates; no
candidate passes, so the selection is **`null_insufficient_evidence`**
with the ten-arm retained, and gate 4 is
`pending_external_reproduction` (no adoption claim). The
simulated-vs-direct matchup is ΔRMSE **+1.492** [+0.882, +2.076] against
the simulator. Evidence: `/private/tmp/bil571-repair/evidence.json`,
SHA-256 `3fd72e14…88` (72,856 bytes; runner runtime 352.9 s wall including
the 219.5 s walk-forward event load and 127.6 s of simulation draws; peak RSS
≈ 1.15 GiB process-cumulative). The repair rerun is programmatically
identical to the pre-repair evidence on every pre-existing arm/contrast
value (only the minutes-matched control arms, gate fields, decision
reason and timing fields were added).

## STEP 0 — API map and overlap

| System | API consumed | Games evaluated before #571 |
|---|---|---|
| Direct (#570) | `build_examples`, `score_fold`, `load_reference_preds`, `win_prob`, `paired_bootstrap`, `align_keys` | 3,680 regular-season games (Gold 2,455 + Silver 1,225); six arms |
| Simulation (#568) | `load_real_calibration_games`, `calibrate_games`, `simulate_games`, `summarize_result`, `verdict_from_calibration`, `deterministic_game` | 40-game stride slice of Gold 2024-25, 1,000 draws/game |
| Ten-arm reference (#536) | fixture via #570 `ReferencePred` (`ensemble_all_projected`, frozen heads) | 3,931 fixture games (regular + playoffs) |

Overlap: the #568 slice is a strict subset-shaped slice of one Gold fold,
so the common set had to be built by expanding the simulation slice
(frozen below) rather than by joining the two published evidence files.
`align_keys` is applied fail-closed on the intersection; games present in
only one system are counted in the evidence (`direct_only` / `sim_only`),
never silently dropped.

## Frozen selection rule (predeclared in code constants)

Primary metric: **margin RMSE** on the common set. A challenger
(`direct_game_trained` or `simulated`; `direct_possession`, `team_daily`
and the two minutes-matched controls are reported but never selectable)
replaces the ten-arm only if every computable contract gate below passes
vs the ten-arm, evaluated in contract decision order (coverage/sample
first — insufficient coverage or sample is inconclusive before any
superiority claim; then practical/safety thresholds; then the superiority
interval). The first failing gate in that order is recorded per candidate
as its `decision_reason`:

0. paired coverage ≥ 95% of the expected schedule
   (`MIN_COVERAGE_FRACTION`; runner denominator = 1,225 eval-season games);
1. relative RMSE improvement ≥ 1% **and** absolute reduction ≥ 0.05 pts;
2. paired Monday-week bootstrap 95% CI upper bound for ΔRMSE strictly
   below 0 (10,000 draws, seed 535; whole-game bootstrap as sensitivity);
3. ≥ 20 nonempty weeks (`MIN_NONEMPTY_WEEKS`);
4. win log-loss degradation vs ten-arm ≤ 0.001;
5. |mean margin bias| ≤ 1.0 pt; 6. |home-win probability bias| ≤ 0.02;
7. no >2% relative RMSE increase on the prespecified safety slice
   (composite of the #570 exposure/trades/rookies flags).

On this run gate 0 fails first (300/1,225 = 24.5%), so both candidates'
recorded reason is `insufficient_coverage` — the study is inconclusive
at the coverage step before any superiority gate is reached (the later
gates are still reported per arm). Independent reproduction (contract
gate 4) cannot be self-satisfied by this run; it is recorded as
`pending_external_reproduction` in the evidence and no adoption claim is
made. If no candidate passes, the selection is
`null_insufficient_evidence` and the ten-arm reference is retained. Among
passing candidates the lowest-RMSE one is selected (declared tie-break
order: `direct_game_trained`, then `simulated`). The
simulated-vs-direct matchup is reported paired but is not a gate. The
contract's separate matched-minutes-variant comparison for the
integrated-game decision (#572–574) is reported here only in the weaker
form of the two minutes-matched control arms (#548 prior-only direct
controls at identical projected minutes — not the M11 ten-arm rerun at
matched minutes); gating against that variant belongs to the
#572 registration.

## Common set and expansion (frozen)

The #568 slice was expanded from 40 to a frozen **300-game evenly spaced
stride** over the 1,225 eligible oriented Gold 2024-25 games (5 unoriented
scheduled games excluded by the loader), at the #568 production budget of
**1,000 draws/game** with walk-forward #555 events — the same provenance as
#568, not the priors fallback. Loader wall time (219 s of event loads) is
fixed regardless of slice size, so 300 games (127 s of draws) keeps the
run at ~6 minutes while giving 25 nonempty weeks; full-fold simulation
(1,225 games ≈ 515 s of draws on one fold, double for both Gold folds)
was not run and its absence is labelled, not hidden.

Coverage, stated exactly: common = **300/300** selected simulation games
(100%, zero sim-only games), **300/1,225 = 24.5%** of the direct 2024-25
fold, **300/2,455 = 12.2%** of Gold pooled. Gold 2023-24, Silver 2025-26
and playoffs have no simulated forecasts in this run (slice block records
n=0 with reasons). All 300 selected games have sampled #567 rotations and
an actual total; zero failed draws in 300,000.

## Headline paired results (common set, retrospective replay)

ΔRMSE is candidate − ten-arm (negative favours the candidate); intervals
are Monday-week cluster bootstraps, 10,000 draws, seed 535 (whole-game
sensitivity agrees in every sign; see evidence).

| Arm | Margin RMSE | MAE | Bias | Win log loss | Brier | Calib. slope* |
| --- | --- | --- | --- | --- | --- | --- |
| ten_arm_reference | **14.118** | 11.186 | +0.222 | **0.6132** | 0.2141 | 1.051 |
| direct_game_trained | 14.272 | 11.292 | +0.328 | 0.6242 | 0.2188 | 0.972 |
| direct_possession | 14.383 | 11.472 | −1.779 | 0.6306 | 0.2217 | 1.076 |
| team_daily | 14.343 | 11.271 | +0.530 | 0.6204 | 0.2164 | 1.090 |
| minutes_matched_control | 15.665 | 12.453 | −1.635 | 0.6776 | 0.2423 | 4.013 |
| minutes_matched_control_trained | 15.081 | 11.878 | +0.201 | 0.6522 | 0.2302 | 1.177 |
| simulated | 15.764 | 12.315 | −1.526 | 0.6768 | 0.2418 | 0.787 |

Slice difficulty disclosure: the ten-arm RMSE on this 300-game slice is
14.118 vs 13.863 on the full Gold 2024-25 fold (#570) — the stride slice
is ≈**+0.26 RMSE harder** than the fold it samples, so slice-vs-fold
level differences of that size are sampling, not model change. Paired
deltas on identical keys are unaffected.

\* In-slice diagnostic refit of actual on predicted; never decides.

| Contrast | ΔRMSE [week 95%] | Δlog-loss | Relative RMSE improvement | Role / verdict |
| --- | --- | --- | --- | --- |
| direct_game_trained − ten-arm | +0.155 [−0.035, +0.339] | +0.0110 | −1.09% | candidate; fails gates 0, 1, 2, 4 |
| direct_possession − ten-arm | +0.265 [−0.030, +0.562] | +0.0174 | −1.88% | reported only, never selectable |
| simulated − ten-arm | +1.647 [+1.052, +2.224] | +0.0636 | −11.67% | candidate; fails gates 0, 1, 2, 4, 5, 6, 7 |
| team_daily − ten-arm | +0.225 [−0.039, +0.526] | +0.0072 | −1.59% | baseline reference, never selectable |
| minutes_matched_control − ten-arm | +1.547 [+1.019, +2.077] | +0.0644 | −10.96% | matched-minutes control, never selectable |
| minutes_matched_control_trained − ten-arm | +0.963 [+0.598, +1.331] | +0.0390 | −6.82% | matched-minutes control, never selectable |
| simulated − direct_game_trained (matchup) | +1.492 [+0.882, +2.076] | +0.0526 | — | reported, not a gate |

On this 300-game slice the direct deficit vs the ten-arm (+0.155) is
imprecise (interval includes 0), whereas #570's full 2024-25 fold estimate
was +0.129 [+0.029, +0.232] — the slice result is consistent in sign and
the frozen gate fails on the negative relative improvement regardless.
The simulator trails both by a wide, interval-separated margin: its team
rates are prior-season (#554) aggregates with no #548 join and no home
term, and its margins are compressed (slope 0.79, bias −1.53), so its
draw-mean cannot compete with rating-based point forecasts. Its
distribution role is separate (below).

**Gate table (vs ten-arm; full per-gate values in the evidence for every
arm).** Both selectable candidates fail gate 0 (coverage 24.5% < 95%) —
recorded decision reason **`insufficient_coverage`** for each, per the
contract decision order (inconclusive at coverage before superiority) —
and independently fail gate 1 (relative improvement negative; absolute
reduction negative), gate 2 (week CI upper ≥ 0) and gate 4 (log-loss
degradation +0.0110 / +0.0636 > 0.001). Gate 3 passes (25 weeks).
`direct_game_trained` passes gates 5–7 (|bias| 0.328 ≤ 1.0; prob bias
+0.0007 ≤ 0.02; safety-slice relative increase +0.83% ≤ 2%, slice
n=274); `simulated` fails gates 5–7 (|bias| 1.526; prob bias −0.0451;
safety increase +12.37%). (The safety slice covers 274 of 300 rows
(91%) — it barely isolates a risk group — and its prespecified composite
was fixed in code constants during this repair, after the first run's
slice results were visible; it only makes selection stricter and cannot
flip the null.) → `passes_all_computable_gates = false` for
both candidates (controls likewise, reported with `selectable = false`).
Selection: `null_insufficient_evidence`; retained reference
`ten_arm_reference`; gate 4 (independent reproduction)
`pending_external_reproduction`. The minutes-matched controls are
reported with the same gate arithmetic but `selectable = false`.

## Totals and simulation calibration on the expanded slice

| Series | Total RMSE | Total MAE | Bias | n |
| --- | --- | --- | --- | --- |
| simulated (draw mean) | 18.476 | 14.688 | −0.095 | 300 |
| #556 deterministic (diagnostic) | 18.476 | 14.715 | −0.694 | 300 |
| ten-arm implied | n/a | n/a | n/a | 0 |

Ten-arm implied total is n/a for a stated reason: the #536 fixture stores
margin forecasts only, with no home/away score split to imply a total.
Simulated and deterministic totals agree to 0.001 RMSE (the draw mean
tracks the deterministic #556 line, as designed); neither is a candidate.

Inherited provisional verdict recomputed on 300 games:
`retain_simulation_for_distribution_use_PROVISIONAL` (all #568 bars clear;
analytic mean MCSE(win prob) 0.0155 ≤ 0.02 at 1,000 draws — disclosure:
the analytic sqrt(p(1−p)/n) quantity is ≤0.0158 at 1,000 draws by
construction, so this bar cannot fail at production draws and no Monte
Carlo sensitivity rerun was spent here). Coverage:
margin 50/80/95 = 0.580/0.840/0.953; total 0.570/0.830/0.970. Win log loss
0.6768 vs Poisson control 0.6777. Joint variance on this slice differs
from the #568 40-game diagnosis: mean sim corr(home, away) +0.182 vs
realised residual corr **+0.162** (the +0.451 figure was specific to the
40-game slice), while every realised residual variance is ≈0.84–0.87×
its sim counterpart (intervals mildly wide). The inherited B2 coupling
limitation is therefore reported as slice-dependent, not as a constant.

## Slices (common set; point ΔRMSE vs ten-arm only)

| Slice (n) | ten-arm RMSE | direct Δ | simulated Δ |
| --- | --- | --- | --- |
| Gold 2024-25 fold (300) | 14.118 | +0.155 | +1.647 |
| Gold 2023-24 / Silver 2025-26 (0) | — | n/a (no sim forecasts) | n/a |
| Playoffs (0) | — | n/a (no sim slice; direct has no playoff origins) | n/a |
| cold_share = 0 (300) / > 0 (0) | 14.118 / — | +0.155 / n/a | +1.647 / n/a |
| exposure_new_players (274) | 13.894 | +0.115 | +1.719 |
| trades_after_deadline (93) | 14.400 | +0.170 | +1.488 |
| rookies_debut_heavy (88) | 13.407 | +0.050 | +2.516 |

No slice rescues either candidate: the simulator's deficit is smallest
where the game is most predictable from team rates alone and largest in
rookie-heavy games, consistent with having no current-season personnel
line. Cold-share slicing is degenerate on this slice (all 300 games have
zero cold share — every projected-minutes player is rated), recorded in
the evidence rather than smoothed over.

## Per-arm input provenance

| Arm | Minutes | Pace | Home | Personnel |
|---|---|---|---|---|
| ten_arm_reference | #536 projected minutes | frozen constant in heads | frozen head intercept | frozen #536 ratings |
| direct_game_trained | same projected minutes | none (learned slope) | learned intercept | #548 at origin |
| direct_possession | same projected minutes | #553 dated candidate | none (cancels) | #548 at origin |
| simulated | #567 rotations centred on expected | own draws centred on #553 rolling_team | no additive term | none joined; centred deltas 0 (#568 v1 CLI) |
| team_daily | #536 projected minutes | frozen constant in head | frozen head | rolling team form |
| minutes_matched_control | same projected minutes | #553 dated candidate | none (cancels) | #548 prior-only leg (matched-minutes control) |
| minutes_matched_control_trained | same projected minutes | none (learned slope) | learned intercept | #548 prior-only leg (like-for-like trained control) |

Single counting: the simulated margin is exactly the mean of its own draws
and is never blended with a direct forecast (tested by construction: the
assembled simulated forecast equals the planted sim mean verbatim whatever
the direct inputs are).

## Acceptance-criteria coverage (issue #571)

| #571 criterion | Status here | Why / where |
|---|---|---|
| Compare ten-arm, direct, team-only and reconciled simulation on common dates | **Done** (300-game common set; `simulated` is the #568 reconciled simulator) | Tables above; align fail-closed |
| Repeat with matched upgraded minutes | **Done** | `minutes_matched_control` + `minutes_matched_control_trained` (#570 FoldScore arms, identical projected minutes) added to the comparison; contrasts vs ten-arm in evidence |
| Remove one supported addition at a time (rotation uncertainty, scheduling, style, optional tracking) | **Excluded** | Each ablation needs its own registered common-set run; scheduling/style/tracking inputs are not joined in any arm here. #568's synthetic 4-cell uncertainty comparison exists but is not a common-set ablation |
| Check duplicated player/home/pace effects | **Done for margin** | Single-counting asserted by construction/test (sim mean verbatim, never blended); per-arm provenance table above |
| Paired loss + reliability for margin/win/total | **Done** on common set | Week/game bootstraps, reliability bins, calibration slopes in evidence |
| Player lines / team components paired loss, reliability, sharpness/coverage | **Excluded** | No reconciled player-line outputs in this study's scope (#557/#569 separate); interval sharpness/coverage reported for the simulation slice only, direct/ten-arm intervals are frozen-σ points, not predictive intervals |
| Uncertainty propagation vs fixed rates | **Excluded** | No fixed-rate common-set run here; #568 synthetic cells are the existing evidence |
| Runtime / memory | **Done** | Repair-runner wall 352.9 s, draws 127.6 s, peak RSS 1,207,779,328 B ≈1.125 GiB (evidence) |
| Missed deadlines | **Excluded** | Retrospective replay has no live origin deadlines; belongs to a prospective/live rehearsal |
| Selection table + rejected variants | **Done** | Gate table per arm (candidates + controls/baselines, selectable flags) |
| One locked configuration per output | **Excluded** | Only the game-margin output is in scope and no configuration was selected (`null_insufficient_evidence`); per-output locks for totals/player lines are follow-up work. Ten-arm implied total is n/a (margin-only fixture) |
| Reproducible minimal fallback preserved | **Done** | Ten-arm reference retained; frozen #536 replay unchanged |
| Exercise labelled development | **Done** | `retrospective_replay_development` label in code/evidence/doc |

The lead files a follow-up issue for the excluded remainder (draft title
and scope in `docs/agent-runs/2026-12-12-issue-571.md`).

## Limitations

- Retrospective replay only; the ten-arm comparator is `retrospective_only`
  for nine arms per #541. Nothing here is prospectively ready.
- The simulation inherits the #568 B2 coupling diagnosis from its 40-game
  slice (sim +0.182 vs realised +0.451); on this expanded 300-game slice
  the realised residual correlation is +0.162, so the diagnosis is
  slice-dependent and all realised residual variances run ≈0.85× sim
  (see Totals section). The provisional verdict is inherited, not
  independently re-earned.
- The simulation slice covers Gold 2024-25 only; Gold 2023-24, Silver
  2025-26 and playoffs have no simulated forecasts in this run (labelled
  n/a in the slice block, with coverage percentages in the evidence).
- Personnel deltas are identically zero on the real simulation slice (no
  #548 join in the #568 CLI, inherited unchanged); the rotation/personnel
  mechanism is proven synthetically in #568/#571 tests.
- Ten-arm/log-loss probabilities use frozen sigmas from #570 unchanged.
  Inherited #568 sigma note: the #567 rotation panel's conditional sigma
  is pooled from 2024-25 train residuals (possible in-season leakage
  relative to early-season games); inherited unchanged and out of scope.
- Total points: the #536 fixture stores margins only (no home/away split),
  so the ten-arm implied total is n/a for that stated reason; simulated
  and #556 deterministic totals are scored.

## #572 handoff (what preregistration needs)

- One primary claim per registration (contract): integrated game decision
  (#572–574) primary loss is final margin RMSE with the 0.05-point floor,
  week intervals, ≥95% paired coverage, ≥20 nonempty weeks and the
  preregistered sample size — this study's common set is a development
  slice, not that trial.
- Freeze before enrollment: exact game IDs/origins, challenger identity
  (this study's selection outcome), comparator hashes, retraining cadence,
  fallback rules, independent scorer and stopping rule; reserve only games
  strictly after registration.
- Independent reproduction of any selected candidate is still pending
  (gate 4); a fresh window is required if the configuration changes.

## Reproduce

```bash
PYTHONPATH=src /path/to/.venv/bin/python -m bil.models.m12_frozen_candidate \
  --data-root "$ROOT/data" \
  --ratings-csv /private/var/folders/.../m12548/ratings.csv \
  --pace-csv /private/var/folders/.../m12pace553/predictions.csv \
  --reference-fixture /private/tmp/bil570/reference-v1 \
  --output /private/tmp/bil571-repair/evidence.json \
  --max-sim-games 300 --sim-draws 1000 --bootstrap-draws 10000
PYTHONPATH=src /path/to/.venv/bin/python -m pytest tests/test_m12_frozen_candidate.py -q
```

Output refuses overwrite and must stay under a temp directory outside the
repo. `--synthetic-only` runs the deterministic core smoke without data.
