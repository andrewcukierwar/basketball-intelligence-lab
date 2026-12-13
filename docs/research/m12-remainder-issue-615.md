# #615 — #571 remainder: ablations, per-output locks, uncertainty-vs-fixed, deadline rehearsal, intervals

Parent #48; follow-up to #571 (PR #614). Implementation:
`src/bil/evaluation/m12_remainder.py` (`m12-remainder-issue-615-v1`),
tests `tests/test_m12_remainder.py`. Evidence class: retrospective replay
only (development evidence; Gold 2023–25 previously inspected, Silver
2025–26 development-exposed). No prospective claim is made anywhere here.

**Headline.** On the #571 300-game common set all four #568 uncertainty
cells coincide exactly (margin RMSE 15.764, win log loss 0.6768): with no
player effects joined on the real slice, sampled skill is an identity and
sampled rotations enter only through centred personnel deltas that are
identically zero, so rotation-uncertainty OFF equals the full stack
(ΔRMSE 0.000 [0.000, 0.000]). Scheduling context and style interactions
are recorded n/a with code reasons (neither is in any frozen arm's
forecast path). No output locks: total points fails coverage first
(300/1,225 = 24.5%; relative RMSE improvement 0.002%), and every player
line fails coverage on an approximate 3.27% game-level bound (relative MAE
reductions −0.59% / +0.03% / −2.59% / −0.24% for points / rebounds /
assists / turnovers). The deadline rehearsal admits 15/15 concurrent-tip
games with zero misses under the sequential model (batch 6.9 s vs the
240 s contract budget). Frozen-sigma Gaussian intervals for the ten-arm
and direct arms are near-nominal and sharper than simulation draw
intervals (e.g. 80% widths 34.9 / 35.8 vs 42.8 points). Evidence:
`/private/tmp/bil615-v3/evidence.json`, SHA-256 `f297e470…b6d1`
(37,884 bytes; runner runtime 484.9 s wall: sim load 219.9 s, cells
170.2 s, locks block 86.6 s, direct 5.0 s, rehearsal 3.1 s; peak RSS
≈1.12 GiB process-cumulative). The v3 rerun (PR #622 repair) differs
from the original v2 evidence only in the B1/B2 gate-order and
cold-daily fields, the N3 coverage-bound label/key rename, the N5
safety-slice week-count fields, plus runtime measurements — every scored number,
verdict and reason on real outputs is unchanged (programmatic diff).

## STEP 0 — API map and feasibility per sub-item

| Sub-item | Exact API | Feasible bounded design | Runtime driver |
|---|---|---|---|
| (a) rotation OFF | #568 `SimulationConfig(rotation_mode="expected")`, `simulate_games`; #571 `paired_week_bootstrap` | Expected-rotation cell scored on the 300-game set vs full sampled/sampled cell and vs ten-arm | Shares loader/cells with (c): 219.9 s load (v3) + expected-cell draws (see (c)) |
| (a) scheduling OFF | #570 `GameExample`, `fit_game_trained`, `predict_margin` | **n/a**: `rest_diff`/`travel_diff` always None from `build_examples` and never read by fit/predict (verified below) | none |
| (a) style OFF | #566 `predict_opportunities` | **n/a on the common set**: no frozen-stack module imports #566 (source scan); zeroing tested inside #566's own path | none |
| (b) total lock | #568 cell `total_mean`; #556 `deterministic_game`; #571 safety flags | Paired week bootstrap on total RMSE; coverage vs 1,225-game schedule | from (c) forecasts |
| (b) player locks | #569 `_load_real_slates`, `simulate_player_games`, `score_calibration` | Bounded rerun of the #569 production labelling (40 priors slates × 1,000 draws, seed 569); safety subset from eval-season #570 flags | ~87 s |
| (c) 4-cell | #568 flags `skill_mode × rotation_mode`, NB3 separate skill stream | Two distinct cells run on 300 games; sampled-skill cells collapsed by proved identity (no joined effects), distinctness proven synthetically | 170.2 s for both distinct cells (v3 cells block) |
| (d) rehearsal | #540 `m12_rehearsal.slate/controls_for/candidate`, `m12_delivery.make_bundle/read_delivery`, witness `initialize/submit`; #567 `sample_rotations` | One 15-game concurrent-tip slate through real machinery + sequential deadline accounting vs contract budgets | ~3 s machinery + sampler timing |
| (e) intervals | #571/#570 frozen sigmas (`ten_arm_sigma`, weekly `game_trained_sigma` checkpoints); #568 draw quantiles | Gaussian coverage/width/PIT at 50/80/95 from frozen sigmas (not refit); sim draw intervals as contrast | negligible |

Genuinely infeasible at bounded fidelity, recorded excluded rather than
fabricated: (i) a scheduling ablation scored arm — there is no scheduling
feature in any arm to remove (the fields exist on `GameExample` but are
never populated and never read; inventing a rest/travel term would be a
new model, not an ablation); (ii) a style-interaction ablation on
margin/total/player forecasts — #566 is not coupled into any of those
forecast paths, so its term is zero in every common-set arm already;
(iii) sampled-skill distinctness on the real slice — impossible without
joined #548 effects, which the #568 loader does not join (labelled
inheritance, unchanged here).

Two inertness facts drive (a)/(c) and are proven, not assumed:

- *Skill collapse.* `simulate_games` samples skills from a separate
  stream; with empty effect mappings `_sample_effects` consumes nothing
  and returns the empty mapping, so sampled-skill cells are bit-identical
  to fixed-skill cells at the same seed. The runner verifies every loaded
  game has empty effects before collapsing, and labels it.
- *Rotation inertness without effects.* Rotation draws enter #568 only
  via `personnel_deltas(home_effects, draw_minutes, expected_minutes)`;
  with no effects the deltas are 0 under both rotation modes, and skill
  sampling is in any case inert under the expected rotation (draw =
  expected minutes ⇒ centred delta 0 even with effects — synthetic test).

## Frozen definitions (predeclared in code constants)

- Common set: the #571 300-game evenly spaced stride over the 1,225
  eligible oriented Gold 2024-25 games, walk-forward #555 events, 1,000
  draws/game, seed 568 — rebuilt through the same #570 `score_fold` +
  #568 loader path as #571 (reproduces #571's simulated RMSE 15.764 and
  ten-arm 14.118 exactly; see (c)).
- Cells: `skill_{fixed,sampled}_rotation_{expected,sampled}` with
  per-game CRN seeds spawned once from seed 568 (shared pace/uniform main
  stream; NB3 separate skill stream). Full stack = sampled/sampled;
  rotation OFF = sampled/expected (collapses to fixed/expected here).
- Lock rule (contract other-outputs, line 47, in contract decision
  order, line 49): sample/coverage adequacy first — coverage ≥95% of the
  expected schedule, ≥20 nonempty weeks overall *and* in the safety
  slice, positive control loss (inconclusive if failed); then the
  practical/safety thresholds — ≥1% relative reduction and safety-slice
  relative increase ≤2% (composite #570 exposure/trades/rookies slice,
  n=274 on the common set) — a miss *retains the control*; only then the
  paired week-CI upper < 0 superiority interval (including zero =
  inconclusive). First failing gate in that order is the recorded
  reason, with verdicts split accordingly
  (`no_lock_insufficient_evidence` vs `no_lock_retains_control`).
  Independent reproduction stays `pending_external_reproduction`;
  `adoption_claim` is False even on synthetic all-pass fixtures. The
  player-line safety slice is a *game-level* flag (eval-season #570
  example flags by game) applied to the player rows of flagged games;
  its week count is the distinct Monday weeks among those rows.
- Intervals: ten-arm single frozen σ = 13.595 (RMS of the 12 frozen #536
  head sigmas in the frozen fixture manifest, via #570); direct arm
  per-game weekly checkpoint σ from #570 (matured-pool residual RMSE
  frozen at each weekly fit, range/value in (e)) — known at origin, not
  refit on the eval fold. Sim intervals are draw quantiles of the full
  cell. Levels 50/80/95; PIT is the Gaussian CDF value (frozen-σ) with
  KS vs uniform.
- Deadline budgets (contract Compute paragraph): 120 s cold daily
  update, 240 s early-origin-to-sealed batch, 300 s origin (T−30) to
  freeze (T−25) window, 4 GiB peak aggregate RSS.

## (a) One-at-a-time ablations

| Arm | ΔRMSE vs full [week 95%] | ΔRMSE vs ten-arm [week 95%] | Status |
|---|---|---|---|
| rotation OFF (`skill_sampled_rotation_expected`) | **0.000 [0.000, 0.000]** | +1.647 [+1.052, +2.224] | scored; identity to full (no joined effects) |
| scheduling OFF | — | — | **n/a_not_in_forecast_path** (0/3,680 examples carry rest/travel; fit/predict never read them) |
| style OFF | — | — | **n/a_not_coupled** (source scan: no frozen-stack module mentions #566) |

Rotation OFF margin RMSE = full = 15.764, Δlog loss vs full 0.000. This is
not evidence that rotation uncertainty is worthless in general: it is the
exact consequence of the #568 real-slice design joining no player
effects, so rotation draws cannot move any game forecast. The ablation
therefore measures the *current stack's* rotation leg, which is inert
for point forecasts (it still costs sampler time: expected cell
0.142 s/game vs sampled 0.423 s/game). Scheduling/style rows record the
code-level reasons above; the zeroed-arm identity is unit-tested
(`fit_game_trained` identical with/without rest/travel;
`beta * 0` reproduces the #566 main-effects control exactly).

## (b) Per-output locks

Verdict per output uses the frozen lock rule; **no output locks**.

Total points (candidate = simulated `total_mean`, control = #556
deterministic total; ten-arm implied total n/a, margin-only fixture):

| Metric | Simulated | #556 det. | Δ (week 95%) |
|---|---|---|---|
| Total RMSE | 18.476 | 18.476 | −0.000 [−0.087, +0.084] |
| Total MAE | 14.688 | 14.715 | — |

Lock gates: coverage 24.49% **fail** (first), relative improvement
+0.002% fail (<1%), week CI upper +0.084 fail (≥0), safety-slice relative
increase +0.17% pass (n=274), weeks 25 pass (safety-slice weeks 25 pass),
control loss positive pass.
Verdict `no_lock_insufficient_evidence`, reason `insufficient_coverage`.

Player lines (candidate = #569 minutes-matched unconditional sim means,
control = #558/#559 deterministic cores; 40 slates, 1,270 scored
player-rows per stat, 25 weeks; coverage shown is the approximate
game-level bound 40/1,225 = 3.27% — player rows per game vary, so this
is an approximate bound on player-row coverage, not the exact fraction
(the exact denominator needs the #557 slate census); even read as an
upper-bound-style estimate it sits far below 95%, so the coverage
conclusion is unaffected. The safety-slice week gate (≥20 nonempty
weeks within the slice) is evaluated for every output (total: 25 safety
weeks; player lines: 22 safety weeks — both pass); it does not change
any real-output verdict because coverage already fails first.

| Stat | MAE sim | MAE det | Relative red. | Week ΔMAE CI upper | Safety Δ | Verdict |
|---|---|---|---|---|---|---|
| points | 4.849 | 4.821 | −0.59% | +0.063 | +0.65% (n=1,090) | no lock (coverage) |
| rebounds | 1.904 | 1.905 | +0.03% | +0.012 | +0.17% (n=1,090) | no lock (coverage) |
| assists | 1.370 | 1.336 | −2.59% | +0.048 | +2.32% (n=1,090) | no lock (coverage; also safety) |
| turnovers | 0.754 | 0.752 | −0.24% | +0.007 | −0.16% (n=1,090) | no lock (coverage) |

These MAE values reproduce #569's published calibration aggregates
exactly (same labelling: priors slates, 1,000 draws, seed 569),
which cross-checks the rerun. Every player stat also fails the relative
gate (only rebounds is positive, at +0.03% ≪ 1%) and the week-CI gate,
independently of coverage. The game-margin lock itself was decided in
#571 (`null_insufficient_evidence`, ten-arm retained) and is not
re-decided here.

## (c) Uncertainty propagation vs fixed rates on the common set

All four cells on the 300-game set (1,000 draws/game, 0 failed draws in
each distinct cell; analytic MCSE(win prob) mean 0.0155 in every cell):

| Cell | Margin RMSE | Win log loss | vs full ΔRMSE [week 95%] | vs ten-arm ΔRMSE [week 95%] | s/game |
|---|---|---|---|---|---|
| fixed / expected | 15.764 | 0.6768 | 0.000 [0, 0] | +1.647 [+1.052, +2.224] | 0.142 |
| fixed / sampled | 15.764 | 0.6768 | 0.000 [0, 0] | +1.647 [+1.052, +2.224] | 0.423 |
| sampled / expected | 15.764 | 0.6768 | 0.000 [0, 0] | +1.647 [+1.052, +2.224] | 0.142 (collapsed identity) |
| sampled / sampled (full) | 15.764 | 0.6768 | — | +1.647 [+1.052, +2.224] | 0.423 (collapsed identity) |

Total RMSE is likewise identical across cells (18.476). Two structural
reasons, both proven in STEP 0: sampled skill collapses without joined
effects, and rotation uncertainty is inert without effects for *every*
skill mode. The comparison therefore answers the frozen question for
the current stack — uncertainty propagation currently changes no scored
game forecast on the real slice — while the synthetic fixture (joined
effects, sampled rotations) proves the sampled-skill leg does move
forecasts once effects exist. The sampled-rotation sampler's cost
(0.423 − 0.142 ≈ 0.28 s/game) is currently spent for zero point-forecast
effect on this slice. Reproduces #571's simulated arm exactly
(RMSE 15.764; vs ten-arm +1.647 [+1.052, +2.224]; log loss 0.6768).

## (d) Live-deadline rehearsal

Labelled rehearsal (machinery proof; runtime-relative tips, actual tip
simulated at tip+7 min — no live claim). One #540 slate of 15
concurrent-tip games (contract worst case) through
`controls_for → make_bundle → witness submit → read_delivery`.

| Quantity | Measured | Budget / window | Verdict |
|---|---|---|---|
| Machinery admitted | 15/15 (`{'admitted': 15}`) | — | 0 missed |
| Per-game machinery chain (controls+bundle+seal) | mean 0.041 s, max 0.081 s | — | — |
| #567 sampler, 1,000 draws both teams (one real game) | 0.272 s | — | — |
| Simulator per game (sampled cell, from (c)) | mean 0.423 s (first-15 mean ≈0.417 s) | origin→freeze 300 s | — |
| Sequential chain per game (machinery + sim) | mean 0.458 s, max 0.489 s | 240 s batch budget (300 s window diagnostic) | 0 missed (both counts) |
| Batch total, 15 concurrent games sealed sequentially | 6.86 s | 240 s origin-to-sealed batch budget | within batch budget |
| Cold-daily budget (120 s) | **not measured** (`cold_daily_budget: "not_measured"`) | 120 s fresh-process daily job | not assessed — see below |
| Peak RSS (process-cumulative, incl. loader + sims) | 1.12 GiB | 4 GiB | within |

Caveats (B2 repair): the 120 s cold-daily budget covers a fresh-process
daily job (load/resolve/fit/publish, `docs/refresh.md`) and is **not
measured** by this rehearsal — it is never inferred from the seal total.
The only cold cost measured in this run is the #568 walk-forward sim
loader (219.9 s for 300 games ≈ 0.73 s/game amortised), which exceeds
120 s on its own; that loader cost is *excluded* from the per-game chain
above and quantified separately in the evidence
(`input_construction_excluded`). The #540 controls in the chain are
synthetic 8-player fixtures (`m12_rehearsal.controls_for`), not real
ten-arm/#556 controls, so the batch comparison is a machinery-timing
proof, not a full-ensemble timing. Grader-side `Evidence` pins are
reconstructed with a second `controls_for` call per game (the #540
pattern), outside the measured chain; that is labelled in the evidence.
Failure handling exercised by construction: the machinery counts above
are the admission reader's own dispositions, and any non-`admitted`
reason would increment the missed count.

## (e) Interval sharpness and coverage

Frozen-σ Gaussian intervals (labelled frozen-σ, not refit) and sim draw
intervals on the 300-game set:

| Series | σ | Cov 50 / 80 / 95 | Width 50 / 80 / 95 | PIT mean / sd / KS |
|---|---|---|---|---|
| ten-arm | 13.595 frozen | 0.483 / 0.803 / 0.933 | 18.3 / 34.9 / 53.3 | 0.501 / 0.292 / 0.042 |
| direct (checkpoint σ) | 13.86–14.14 (mean 13.98) | 0.497 / 0.793 / 0.930 | 18.9 / 35.8 / 54.8 | 0.500 / 0.290 / 0.037 |
| simulated draws (full cell) | — (draw quantiles) | 0.580 / 0.840 / 0.953 | 22.6 / 42.8 / 65.6 | — |

PIT decile counts (expected 30.0 each): ten-arm
[34, 33, 26, 22, 28, 27, 41, 34, 30, 25]; direct
[36, 24, 34, 20, 27, 36, 35, 33, 29, 26]. Both frozen-σ PITs are close
to uniform (KS ≈ 0.04) with near-nominal coverage; the simulator's draw
intervals are ≈23% wider at 80% and over-cover at 50/80% (0.58/0.84),
consistent with #571's mildly-wide diagnosis. Part of the low-level
over-coverage is mechanical: inclusive draw quantiles on integer-valued
margins inflate coverage (a realised integer margin sitting exactly on
a quantile boundary counts as covered), worth roughly 2–3 points at the
50% level. #571's sim margin coverage on this slice
(0.580/0.840/0.953) is reproduced exactly.

## Exclusions and deviations

- Scheduling OFF and style OFF ablations: excluded on the common set
  with the code reasons in (a) — no arm consumes either addition, so
  OFF = ON by construction; inventing a term would not be an ablation.
- Distinct sampled-skill scoring on the real slice: collapsed by proved
  identity (no joined effects); distinctness evidence is synthetic
  (joined-effects fixture), labelled as such.
- Player-line exact coverage denominator: not computed (needs the #557
  slate census); the reported 3.27% is an approximate game-level bound
  (player rows per game vary) and sits far below the 95% gate either way.
- No frozen-rule overrides in the headline evidence (draws/games/
  bootstrap at frozen constants; player block at #569 production
  labelling). An initial v1 evidence run had a player safety-slice
  game-id normalisation bug (leading-zero NBA ids); it was fixed,
  unit-tested, and the headline run above is the corrected v3 repair rerun.

## Limitations

- Retrospective replay only; ten-arm comparator `retrospective_only`
  (#541). Nothing here is prospectively ready, and no lock in (b) is an
  adoption claim (reproduction pending).
- (a)/(c) inertness results are statements about the current stack
  (no joined #548 effects in #568's real loader), not about rotation or
  skill uncertainty in principle.
- (d) is a machinery rehearsal with runtime-relative tips and simulated
  actual-tip evidence; per-game times are local-machine measurements.
- Frozen-σ intervals inherit #570's checkpoint calibration; they are
  labelled frozen-σ diagnostics, not refit predictive intervals.

## Reproduce

```bash
PYTHONPATH=src /path/to/.venv/bin/python -m bil.evaluation.m12_remainder \
  --data-root "$ROOT/data" \
  --ratings-csv /private/var/folders/.../m12548/ratings.csv \
  --pace-csv /private/var/folders/.../m12pace553/predictions.csv \
  --reference-fixture /private/tmp/bil570/reference-v1 \
  --output /private/tmp/bil615-v3/evidence.json
PYTHONPATH=src /path/to/.venv/bin/python -m pytest tests/test_m12_remainder.py -q
```

Output refuses overwrite and must stay under a temp directory outside
the repo. `--substudies` runs subsets (e.g.
`--substudies rehearsal` skips the common-set loaders);
`--synthetic-only` runs the deterministic core smoke without data.
