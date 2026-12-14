# #645 — Connect player talent to one score and player-event simulator

Module: `src/bil/models/m12_talent_simulator.py`
(`m12-talent-simulator-issue-645-v1`). Tests:
`tests/test_m12_talent_simulator_645.py` (26 synthetic tests).
Evidence class: retrospective replay, **bounded pilot diagnostic only**
(development folds 2021–22/2022–23, earlier-only). No prospective claim,
no advancement claim, and no claim on the old 40-/300-game slices is made
anywhere here. Frozen modules (#568, #569, #567, #556, #641 export, #644
machinery) are imported read-only; no #641- or #644-owned file was edited.

## Question

Does the expected lineup shift from the roster already embedded in team
rates improve game means? Does correlated player (talent) uncertainty
improve joint distributions after the mean is fixed? Earlier real-data
cells (#568/#569, summarised in `m12-remainder-issue-615.md`) joined no
player effects: personnel deltas were identically zero on the real slice,
sampled skill collapsed bit-identically to fixed skill, and rotation
uncertainty was inert for point forecasts. This issue joins dated talent
and today-expected minutes for the first time on the dev folds.

## STEP 0 — reproduction before building (exact tolerances)

Reproduced on the stated synthetic slices with the frozen modules, before
any new code was written (`/private/tmp/bil645/step0.py`):

| Check | Result (exact) |
|---|---|
| #568 neutral-lineup parity | `personnel_deltas(expected, expected) == (0.0, 0.0)` exactly; conversion shift `0.0` |
| #568 creator absence magnitude | player 1 (36.9007 expected min, off +8) → player 12 (off −1): Δ = `(36.9007/48)·(−9) = −6.918881118881` pp100 (test tolerance `abs=0.01` around −6.92; here exact to 1e-12) |
| #568 creator absence end-to-end | 2,500 paired draws, seed 42: home mean 113.525 → 107.501, margin mean −0.194 → −7.071, 0 failures |
| #568 sampled-skill @ expected rotation | all deltas exactly 0 (centring construction), 300 draws |
| #615 empty-effects collapse | fixed/sampled skill bit-identical with empty effects (300 draws) |
| #569 paired generation | bit-identical to #568 `simulate_games` counters/scores/OT/pace over 300 draws (10 OT draws), seed 569; `validate_player_draw` passes all 300 |
| #569/#615 real-slice baselines (published, reproduced by #615) | four cells coincide: margin RMSE 15.764, win log loss 0.6768, Δ vs ten-arm +1.647 [+1.052, +2.224]; player MAEs points 4.849/4.821, rebounds 1.904/1.905, assists 1.370/1.336, turnovers 0.754/0.752 (sim/det) — the no-joined-effects identity this issue removes |
| Targeted suites pre-build | `test_m12_simulation.py` + `test_m12_player_sim.py`: 36 passed |

## Design (frozen in code before the pilot run)

**Reference / today / draw, counted once.** Reference `R` = #567
deterministic control renormalised to 240 (the roster #568 centred on,
our declared dated proxy for the roster implicit in the team estimate).
Today `T` = frozen #39 `pure39` via #644 `project_pure39` (the #644
strongest control; feasibility-counted, fallback `T := R` labelled).
Draw `D` = a #567 sampled draw, or the integerised expected rotation.
With fixed effects `f` and sampled effects `s` (pp100, minutes/48):

```
expected shift  E = Σ (T−R)/48 · f
draw shift      W = Σ (D−T)/48 · f
talent shift    U = Σ (D−R)/48 · (s−f)     (0 when skills fixed)
E + W + U = Σ (D−R)/48 · s                  (exact, verified to 1e-9)
```

Own offence minus opposing defence enters only through #568
`adjusted_conversions`; there is no additive margin term. At
`D = T = R` all terms are exactly 0.0 in both skill modes; at the
expected rotation (`D = T`) the draw term is 0 and sampled skill enters
only through the `(T−R)` interaction — labelled, never a main effect.

**Sampler centring (repair B1, PR #658).** Sampled-rotation draws `D`
come from the #567 sampler on the panel `TeamGameInput`, centred on the
reference `R` (its deterministic control), **not** on today's `T`
(pure39). Hence `mean(W) ≈ R−T` cancels most of `E` in sampled cells
(sealed diagnostic: correlation(E, mean W) ≈ −0.98, `mean|E|` ≈ 0.48–0.56
pp100 vs `mean|E+W|` ≈ 0.12 pp100 — see RESULTS). Consequences, stated
everywhere below: (a) the rotation sampled−expected contrast removes
most of `E` too — it confounds mean removal with rotation noise and is
not an after-mean-fixed test; (b) the full−historic contrast additionally
adds the context ladder (home/league/recent) that the historic arm lacks,
so the 2022-fold Holm rejection (+1.100 energy) is **not** attributable
to talent/rotation uncertainty; (c) only the skill contrast (both arms
sampled rotation) holds the mean fixed, and even it is structurally
small (the talent term is weighted by `D−R`); (e) a genuine
after-mean-fixed rotation test needs T-centred draws or a
historic+context arm — recorded as follow-up, not built here.

**Context ladder (separate, centred, earlier-only).** On top of the #556
base (prior-season team shooting + rolling pace + trailing/prior events,
no home term): home-court pp100 (shrunk expanding home−away ppp diff),
league level pp100 (shrunk current-season-to-date vs prior-season league
ppp), recent team shooting pp100 (shrunk last-10 FG-points-per-FGA vs
prior-season team rate, × prior FGA/possession). Constants frozen in
module (`HOME_SHRINK_GAMES=100`, `LEAGUE_SHRINK_GAMES=50`,
`RECENT_FGA_SHRINK=500`, clips ±20/±20/±15). Zero increment is the exact
identity; the ladder is toggled one stage at a time and is unadjusted
secondary evidence.

**One event generator.** `simulate_talent_games` mirrors the #569 paired
loop importing its private trip/attribution helpers, adding a separate
skill stream (`SeedSequence(seed, spawn_key=(645,))`; fixed/empty arms
consume nothing). Fixed-skill draws are bit-identical to #569
`simulate_player_games` at the same seed (11 checks in the gate suite,
including OT draws). Every draw passes #568 `reconcile_draw` and #569
`validate_player_draw` (independent miss tally): makes/misses, FT trips,
turnovers, assists (eligible teammate, never self), offensive
continuations, team categories, OT, and player totals all reconcile per
draw. Illegal draws are counted by typed failure and excluded, never
rescaled; rotation-sampler failure falls back to the expected rotation
(counted); an all-failed game/arm falls back in the CLI to labelled
Poisson draws around the deterministic-full mean (counted, keys kept).

**Talent and minutes joins (dated, past-only).** Talent = the sealed
#641 export (221,450 rows, SHA-256 `7568ae85…3657`): latest origin
on/before the game date, `residual_fit_through < origin ≤ game date`
validated per used rating (fail-closed), future/not-yet-appearing
players get the declared fallback 0 (counted). The export arm is the
FT-aware-trained arm; #641 retained v1 weights with FT−v1 ΔMSE ≈ −0.02
(nil), so the arm choice is immaterial and labelled. Ratings are
context-free matched (no #607 head on dev folds — inadmissible there per
#641; **#223 rolling offset NOT built**). Attribution weights come from
the export `skill_*_per_36` columns (dated), not #558/#559 recent
profiles — game scores are unaffected by attribution weights; player
lines here are reconciliation checks. Minutes = #644 `pure39` (today)
and #644/#545 panel rotations (sampler/reference); pure39-only players
enter the expected shift but never a sampled draw (labelled).

**Arms (identical eligible games, paired seeds per game).**
Deterministic ladder L0–L4 (`det_base556` → +home → +league → +recent →
+expected personnel); independent Poisson around L0; historic #568
(empty-effects sampled-rotation cell); factorial
skills×rotations (`fact_fixed/sampled × expected/sampled`, context
increments held equal across cells); #556 rolling totals and direct
margin (`m12_team.expanding_direct_predictions`). Ten-arm is
**diagnostic_only** on dev folds per #637 (dev-tuned ancestry), excluded
from Holm and not scored; the frozen #536 fixture covers exposed
Gold/Silver stress only (not run). Scoring is regulation-scaled
(`48/(48+5·OT)` per draw and for actuals) so all arms share one target.

**Metrics (predeclared).** Joint energy score on regulation-scaled
(home, away) — `E‖X−y‖ − ½E‖X−X′‖`, exact pairwise — plus margin RMSE,
total MAE, win log loss, 50/80/95 coverage and 80% sharpness. Mean-only
arms use the frozen 13.595 sigma Gaussian (labelled; total coverage /
energy undefined there). Primary family: RMSE contrast
`det_plus_expected_personnel − det_base556` — the **full deterministic
ladder L4−L0** (home+league+recent+personnel; predeclared arm/contrast
names unchanged in module and sealed evidence) — and three
energy contrasts (skill at sampled rotation; rotation at fixed skill;
full − historic), Holm within each scope (2021, 2022, pooled), 10,000
Mon–Sun ET week resamples seed 535 + whole-game sensitivity.

**Gates and budget (stop rule).** `run_identity_gates` (11 synthetic
checks: neutral identity exact, substitution/scratch magnitudes,
decomposition sum to 1e-9, deterministic identity, #569 bit-identity,
per-draw reconciliation, CRN rotation pairing, directional scratch,
illegal-draw rejection) must pass, and the projected sim time at the
measured synthetic throughput must fit the mode cap (pilot 1200 s /
full 3600 s), before any scored run. Since the #658 repair the budget
gate is two-part: a time cap **and** a worst-case win-probability MCSE
gate `sqrt(0.25/draws) ≤ 0.02` (the #568 production bar; ≥625
draws/game) in both modes — a low-draw run can project under the time
cap while MC error swamps the estimand, so time alone is not credible.
Advancement (`build_verdict_645`) additionally requires *every*
decision-rule-2 condition: pooled week upper < 0, strictly negative
point ΔRMSE in both folds, Holm rejection, safety-slice harm ≤2%
(a missing safety slice cannot pass), ≥95% coverage, ≥20 weeks/fold.
The CLI refuses otherwise (gates/budget) and writes nothing. Week
bootstrap caveat: percentile intervals at 23 clusters/fold are
optimistic — read them as lower bounds on uncertainty.

## RESULTS (bounded pilot)

Sealed pilot (repair rerun, PR #658):
`/private/tmp/bil645/pilot-repair1/evidence.json`, SHA-256
`165b539eb2570190bf9eec0cf20c8e7b4ef78500229542439ad0035e93417962`
(99K), module SHA-256 `88c721aba9d23ab165d396e91c374a8fbfcecf53e2b013285d62be55c109d65d`.
Pre-repair pilot was `/private/tmp/bil645/pilot-final/evidence.json`
SHA-256 `b109db0ae963228ec9eb38da6fd971ce7b63b10328865f8b5cd1f07ba27f9c47`;
all scored numbers below are identical in the rerun except the new
evidence fields/labels itemised in the handoff (per-game E/W and
fallback records, explicit-zero totals, safety slice, dual-throughput
projection derivation).
48 games (24 strided per fold from 1,230 eligible/fold via the #568
loader), 1,000 draws/game/cell, 240,000 attempted sim draws, **0 failed
draws, 0 fallbacks** (every draw reconciled), 453.6 s total (sim
424.8 s; peak RSS 1,038 MiB, platform-corrected). Talent export SHA-256
`7568ae85a633a149564d4121a3b339d3c6fac821906e57c7aa0fe0930e443657`
(221,450 rows used). Sealed per-game records (`per_game`, 48 games) carry
fallback-0 counts (computed) and rating origins (home/away): totals are
**0 fallback-0 players home and away** (explicit zeros in
`panel.fallback0_players_*_total` and per-arm failure/fallback totals).

MC error (mean over games): win-prob MCSE 0.0155 (max 0.0158 < the 0.02
production bar) and margin-mean MCSE ≈0.53 points in every sim cell.
Throughput (both derivations stated, per repair): pre-run synthetic
measurement 566.7 draws/s → full-dev projection **21,703 s**; actual
pilot throughput 564.9 draws/s → **21,773 s** (2,460 games × 5 cells ×
1,000 draws). (The pre-repair pilot measured 543/s synthetic → 22,646 s,
and its actual 567.9/s → 21,658 s; either derivation exceeds the 3,600 s
full-run cap by ~6×, so **the CLI refuses a full run** at 1,000 draws —
and at any draw count, via the new MCSE gate below 625 draws.) Bounded
expansion plan: optimise or predeclare fewer cells/draws first; do not
launch the full schedule at current throughput.

B1 diagnostic (sealed, `panel.expected_draw_cancellation_diagnostic`,
fact_fixed_sampled decompositions, 48 games): home corr(E, mean W)
**−0.983**, mean|E| 0.476 → mean|E+W| 0.127 pp100; away corr **−0.992**,
0.559 → 0.126 pp100. Sampled draws centred on `R` cancel most of `E`,
as labelled in the contrasts table.

### Per-arm headlines (pooled, n=48 games, 46 weeks; regulation-scaled)

| Arm | Margin RMSE | Total MAE | Win log loss | Energy | Cov80 margin | Width80 margin |
|---|---:|---:|---:|---:|---:|---:|
| det_base556 | 15.337 | 14.349 | 0.662 | n/a (frozen σ) | 0.729 | 34.8 |
| det +home | 15.356 | 14.726 | 0.646 | n/a | 0.750 | 34.8 |
| det +home+league | 15.356 | 14.534 | 0.646 | n/a | 0.750 | 34.8 |
| det +recent shooting | 15.708 | 14.398 | 0.684 | n/a | 0.729 | 34.8 |
| det +expected personnel (full mean) | 15.561 | 14.422 | 0.672 | n/a | 0.729 | 34.8 |
| Poisson (det_base) | 15.308 | 14.331 | 0.665 | 10.486 | 0.813 | 38.6 |
| historic #568 (empty effects) | 15.342 | 14.147 | 0.664 | 10.503 | 0.833 | 42.6 |
| fact fixed/expected | 15.503 | 14.259 | 0.673 | 10.826 | 0.833 | 42.8 |
| fact fixed/sampled | 15.755 | 14.294 | 0.689 | 10.859 | 0.833 | 43.1 |
| fact sampled/expected | 15.575 | 14.328 | 0.682 | 10.868 | 0.854 | 42.6 |
| fact sampled/sampled (full) | 15.718 | 14.367 | 0.684 | 10.857 | 0.813 | 43.9 |
| #556 rolling | 15.456 | 14.223 | 0.698 | n/a | 0.729 | 34.8 |
| #556 direct | 15.367 | 14.072 | 0.670 | n/a | 0.750 | 34.8 |

Frozen-σ Gaussian arms: total coverage/energy undefined (labelled).
Sim arms over-cover at 80% (0.81–0.85) with ~23% wider intervals than
the frozen-σ arms — wider, not sharper.

### Primary contrasts (candidate − control; negative favours candidate)

| Contrast | 2021–22 Δ [week 95%] | 2022–23 Δ [week 95%] | Pooled Δ [week 95%] | Reading (B1) |
|---|---|---|---|---|
| Margin RMSE: full deterministic ladder L4−L0 (`det_plus_expected_personnel − det_base556`) | +0.278 [−1.040, +1.369] | +0.170 [−0.743, +1.271] | +0.224 [−0.567, +1.005] | **full ladder** (context + personnel; not personnel-only — see L4−L3 diagnostic below) |
| Energy: sampled skill − fixed skill (sampled rot) | +0.031 [−0.062, +0.128] | −0.036 [−0.113, +0.041] | −0.002 [−0.065, +0.062] | **only mean-fixed contrast** (structurally small: talent term weighted by D−R) |
| Energy: sampled rot − expected rot (fixed skill) | +0.005 [−0.217, +0.235] | +0.061 [−0.069, +0.195] | +0.033 [−0.094, +0.164] | **confounded**: sampled draws centre on R, removing most of E (mean+noise) |
| Energy: full − historic #568 | −0.393 [−1.457, +0.563] | +1.100 [+0.294, +1.969] | +0.354 [−0.340, +1.012] | **confounded**: also adds the context ladder historic lacks |

**Personnel-step diagnostic (unadjusted, micro-repair B2).** The
predeclared primary contrast above is the full ladder L4−L0, which
includes the whole context ladder. The personnel step alone is
L4−L3 (full deterministic minus det+recent), derived directly from the
sealed evidence arm RMSE fields (evidence SHA-256 `165b539e…`:
`scores.<scope>.arms.det_plus_expected_personnel.margin_rmse −
scores.<scope>.arms.det_plus_recent_shooting.margin_rmse`): **−0.023
(2021–22), −0.272 (2022–23), −0.147 pooled** — point estimate *better*
(both folds), opposite in sign to the full-ladder +0.224. Ladder
decomposition (same derivation): L2−L0 (home+league) +0.035/+0.002/+0.019,
L3−L2 (recent shooting) +0.265/+0.440/**+0.353**, L4−L3 (personnel)
−0.023/−0.272/−0.147; the +0.224 full-ladder delta is driven by the
recent-shooting step. This diagnostic is **unadjusted** (not
predeclared, no interval computed, n=48 pilot, underpowered) and no
personnel-shift benefit is claimed from it.

Whole-game sensitivities agree in sign/size (evidence). Holm (within
scope, family of 4): no pooled contrast rejects; in the 2022 fold scope
`full − historic` energy rejects two-sided (p_Holm=0.026) in the
**worsening** direction — per (b) above this is **not** attributable to
talent/rotation uncertainty (the recent-shooting ladder step alone moves
RMSE 15.356→15.708 pooled). Verdict: `inconclusive_pilot_no_advancement`
— pooled primary upper bound is not < 0, and pilot schedule coverage is
48/2,460 = 1.95% (< 95% gate by construction; weeks per fold are 23;
23-cluster percentile intervals are optimistic).

**Answer on this pilot (narrowed per B1/B2):** neither of the two
narrower questions establishes a personnel-shift benefit. The personnel-step diagnostic
(L4−L3, unadjusted) is −0.147 RMSE pooled (point estimate better in
both folds, intervals not computed, n=48 pilot, underpowered), while
the predeclared full-ladder contrast L4−L0 is +0.224 pooled — driven by
the recent-shooting step (+0.353), not the personnel step. The only
mean-fixed distribution contrast (sampled vs fixed skill at sampled
rotation) is −0.002 energy [−0.065, +0.062], i.e. nil and structurally
small. The rotation and full-vs-historic contrasts are confounded as
labelled above and cannot answer the after-mean-fixed question; that
test needs T-centred draws or a historic+context arm (follow-up). Per
the stop rule, deterministic means are retained; this pilot is
inconclusive for advancement (coverage gate, budget-blocked full run)
and must not be read as a full-schedule result in either direction.

## Perturbation table (synthetic, from the gate suite)

| Perturbation | Expected pp100 shift (exact) | Direction | End-to-end |
|---|---|---|---|
| Unchanged personnel (`D=T=R`), fixed & sampled | 0.0 exactly | identity | — |
| One-player substitution (creator→bench) | −6.918881118881 | home efficiency ↓ | conversion shift −0.0315 |
| Forced scratch (creator→0, bench absorbs) | −6.918881 (bench-proportional redistribution, same total at these effects) | home ↓ | home mean 113.04 → 107.61 (300 paired draws); creator exactly 0 points/minutes on every draw |
| Sampled skill @ `D=T=R` | talent term 0.0 exactly | identity | — |

## Limitations

- Pilot subset (24 strided games/fold): schedule coverage ≪95% by
  construction, so the decision-rule gates withhold advancement
  regardless of point estimates. This is a mechanics + first-signal
  pilot, not a full-schedule test.
- Event rates are #555 frozen priors mode via the #568 loader
  (labelled); walk-forward #555 loads were not run (budget).
- Reference rotation is a declared proxy (deterministic control), not a
  roster literally embedded in #556 rates — no such roster exists in
  #556; the decomposition is exact for the declared `R`.
- Expected-rotation cells use integerised today minutes (≤0.5 min/player
  rounding; realised minutes used in the decomposition).
- Context increments are frozen-formula diagnostics (unadjusted
  secondary), not tuned; home/league/recent arms must not be read as
  claimed improvements.
- Talent is context-free (#607 inadmissible on dev, #223 not built);
  FT-aware-vs-v1 arm retained from the #641 export only (Δ nil there).
- Sampler pool is the #544/#545 panel pool; pure39-only players never
  appear in sampled draws.
- **B1 sampler centring:** sampled draws centre on `R`, not `T`, so
  `mean(W) ≈ R−T` cancels most of `E`; the rotation and full−historic
  contrasts are confounded (mean + context ladder) and cannot answer the
  after-mean-fixed question. Only the skill contrast holds the mean
  fixed. A T-centred-draw or historic+context arm is the recorded
  follow-up (not built in this repair).
- Small-cluster caveat: 23 week clusters per fold make percentile
  bootstrap intervals optimistic.
- Peak-RSS units are platform-corrected MiB (darwin bytes, linux KiB).
- Safety-slice construction (sealed evidence `safety_slice`): the slice
  is *selected* on the personnel-step magnitude |L4−L3| (top half), but
  harm is *measured* as L4 vs L0 relative RMSE (0.0184 pooled-slice),
  which includes the context ladder — selection and harm contrasts
  differ by design of the sealed builder and are disclosed here (this
  note is doc-only; the sealed evidence is unchanged).
- Sealed-evidence naming predates the B2 relabel: the JSON at
  `165b539e…` (module `88c721ab…`, untouched by this micro-repair) still
  carries the predeclared contrast/arm names
  (`expected_personnel_det_minus_base`, `det_plus_expected_personnel`)
  and its limitations text from the PR #658 repair. This doc relabels
  that contrast as the full deterministic ladder L4−L0; evidence field
  names are unchanged and no rerun was needed for a naming correction.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.models.m12_talent_simulator \
  --data-root "$ROOT/data" \
  --talent-export /private/tmp/bil641/run3/impact-ftaware-export-2026-12-13.csv \
  --output /private/tmp/bil645/pilot-repair1/evidence.json \
  --mode pilot --games-per-fold 24 --draws-per-game 1000 --bootstrap-draws 10000
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_talent_simulator_645.py -q
```

Output refuses overwrite, is written exclusive-create, and must stay
outside the repository (layout-robust guard, #639/#644 pattern).
