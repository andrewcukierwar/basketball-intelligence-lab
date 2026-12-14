# Regularized ensembles and recent team form beyond projected roster strength (#639)

**December 13, 2026 · Original design · retrospective replay (development evidence) · no prospective claim**

Module: `src/bil/evaluation/m12_ensemble_teamform.py` (`bil.evaluation.m12_ensemble_teamform`, version
`m12-ensemble-teamform-issue-639-v1`). Tests: `tests/test_m12_ensemble_teamform.py` (26 synthetic tests).
Evidence: `/private/tmp/bil639-repair2/ensemble-teamform-evidence.json` (SHA-256 `8544fb99…845c4`,
10,000 week draws, wall 28.9 s, peak RSS ≈ 1.32 GiB; exclusive-create, outside repo; input/module
SHA-256 pins inside). Frozen modules (#536, #570, #637 panels) imported, never modified. Base
includes merged #636/#652; `m12_panels.py` is byte-identical to the #637 base (0-line diff).
Repair round for PR #653 (N1–N5) at the end; headline verdict unchanged.

**Headline verdict (negative, stop rule applies): no primary candidate passes the margin gate.**
Eligible stacks sit 0.013–0.016 RMSE *below* `b2b_control` pooled with week CIs spanning zero and
no Holm rejection; the shrunk team residual state *hurts* at the predeclared α=0.08 (+0.31 vs b2b
pooled — less harmful than every team-ID/global-shuffle placebo draw, still harmful vs zero
correction; see placebo distributions); raw `team_daily` addition is far worse (+0.87, strawman
comparator, below); ridge/spline/boosted corrections of the stack's out-of-fold errors are worse
than the stack and than both controls. Retain the simpler dated comparator **`b2b_control`**.
Diagnostic stacks on dev-tuned parents look better (−0.08 to −0.14 pooled vs b2b) but are
labelled diagnostic-only and cannot advance (see below).

## STEP-0 reproduction (verified before building)

| Target | Source | Reproduced here (fresh run) |
|---|---|---|
| #637 pooled controls/parents | committed #651 evidence `/tmp/bil637-repair/panel-evidence.json` | exact: max \|diff\| over all 12 arms × {pooled, 2021, 2022} = **0.0** (tolerance 1e-4, fail-closed in-runner). Pooled: prior_only_team 13.62244126305484, b2b_control 13.564513568802507, pipm_classic 14.578031776611137, bpm_bpm2 13.83043847067441 |
| #637 fold controls | same | 2021: prior 14.242309, b2b 14.182600 · 2022: prior 12.972989, b2b 12.916885 (exact) |
| #536 fixture Gold regular | `m11-final-benchmark.json` + fixture pins | 2,455 games, 418,479 poss., margin MSE 194.1689624726805 (216 checks) |
| #536 fixture Silver regular | same | 1,225 games, 210,318 poss., MSE 207.76355697521564 |
| #570 Gold headlines | `m12-direct-margin-issue-570.md` | fixture ten-arm RMSE 13.934452 (publ. 13.934), team_daily 14.091313 (publ. 14.091); within 1e-3 |
| #607 LF MSE | `m12-possession-grading-issue-607.md` | fixture full-pool 14251.658 vs published common-pool 14251.63, tolerance 0.05 enforced |
| #637 prior config / pace | #651 repair | pre-2021 grid **120d/ridge 4** (13.5039); earlier-only pace **101.09201543484714** re-derived in-run |

## Design (prerequisite discipline)

- **Folds/clocks.** Reuses #637 `build_panel` by import: same dated `prior_only_team` +
  `b2b_control` (incl. the basic back-to-back column) in both folds, #39 projected minutes
  (projected view only), earlier-only pace 101.092. Weekly checkpoint fits (stacks,
  corrections, recalibration) use only matured games with `known_ord < checkpoint` for each
  Monday week; the team residual state instead updates daily, after each game day, using
  strictly-earlier days only (the #637 causality convention). Both are fail-closed
  on/after 2023-07-01. Labels join only as matured pool members / at scoring, never for
  their own game (mutation-tested).
- **Eligibility.** Only #637-eligible parents `pipm_classic`/`bpm_bpm2`
  (`pre_dev_constants`) enter primary contrasts/Holm. DARKO+EPM v2 and the other eight arms
  are dev-tuned/unverified (#651 audit) → every stack using them is `diagnostic_only`,
  reported unadjusted, never promoted. Candidate hyperparameters are fixed constants in the
  module (declared before the run; no in-run dev-fold search): stack min-train 120,
  correction min-train 300, ridge-to-equal penalties 10 (scale→1) / 100 (deviation→equal),
  simplex grid 0.01 (K=2) / projected gradient (K>2), team state α=0.08, per-game decay 0.99,
  season churn shrink 0.5, clip ±15; corrections: ridge λ=50, spline λ=50/200, depth-2
  boosting 60 trees × lr 0.06, min-leaf 25, 16 bins, correction clip ±10.
- **Stacks.** Weekly-expanding refits on matured OOF parent predictions. Weeks before 120
  matured games fall back to `b2b_control` (labelled, paired in scoring): 146 games, all in
  early 2021-22 (no pre-2021 parent panel exists — the #637 fallback, stated not hidden).
  Variants: OLS; equal-calibrated (intercept + common scale on the parent mean); ridge toward
  the equal-calibrated blend (`a + b·mean + Σwⱼ(xⱼ−mean)`, penalised toward b=1, w=0);
  simplex (w≥0, Σw=1, free intercept + common scale s).
- **Team form.** One shrunk state per team, init 0 at the first dev origin. Same-day games are
  all predicted from the pre-day state, then each matured game updates its two teams exactly
  once (decay 0.99, LMS step α·(residual − (s_h−s_a))); residuals are vs the named base
  (b2b control, or the ridge stack = projected roster strength). Season boundary applies the
  declared roster-churn shrink ×0.5 once (1 reset, 2022-10-18). Comparators: raw
  `team_daily` (x_prior, coefficient 1) added to the ridge stack — a predeclared strawman
  that double-counts the team prior already inside the calibrated scale, labelled
  non-decision-relevant and never a candidate (evidence `raw_teamdaily_comparator_note`).
  Placebos (repair N2): deranged team-ID placebo (states updated under a derangement of team
  identities — no team self-mapped — applied under true identities; a consistent relabelling
  would be isomorphic and is not used); within-team order recency placebo (residuals permuted
  within each team's own sequence: identity and per-team multisets preserved, timing destroyed);
  and global residual shuffle null (residuals shuffled across all games — a pure-noise null,
  explicitly *not* recency-only). Each placebo is run as a 6-seed distribution (535, 1001–1005).
- **Corrections.** Zero / ridge / additive splines (linear + hinge at train-pool tertiles) /
  depth-two boosted trees on *identical* features: b2b diff, home, neutral, rest diff
  (strictly-earlier schedule, cap 14d), support (log1p min prior games, diff), early-season
  churn proxy (<5 season games), eligible-parent disagreement, base-vs-b2b disagreement,
  |base|. Boosting is a deterministic numpy implementation (binned splits, no sklearn).
  Pools are matured-only; 352 games (7 checkpoints) fall back to zero correction.
- **Probabilities.** Logit recalibration `win ~ a + b·margin` fit weekly on matured pools,
  independently of the margin head; margins are byte-identical to base (audited). A
  calibration-only gain cannot pass the margin gate (stop rule) — in the event it does not
  even gain: recalibrated b2b log loss 0.6399 vs raw expanding-sigma 0.6383.
- **Stats.** Every eligible key paired incl. fallbacks (coverage 2460/2460 all scored arms);
  10,000 Mon–Sun ET week resamples (seed 535) primary + whole-game sensitivity; Holm (α=0.05)
  over the declared primary family: 10 candidates × 2 controls = 20 tests per scope
  (2021 / 2022 / pooled families). Diagnostic + placebo contrasts unadjusted and labelled.
  Playoffs are never in the dev panels (separate in the fixture stress block only).

## Development scores (paired incl. fallbacks)

| Arm | 2021–22 | 2022–23 | Pooled | Tier |
|---|---:|---:|---:|---|
| prior_only_team | 14.2423 | 12.9730 | 13.6224 | control |
| b2b_control | 14.1826 | 12.9169 | 13.5645 | control |
| stack_simplex_elig | 14.1528 | 12.9162 | 13.5486 | eligible |
| stack_ridge_elig | 14.1562 | 12.9188 | 13.5516 | eligible |
| stack_ols_elig | 14.1562 | 12.9189 | 13.5517 | eligible |
| stack_equalcal_elig | 14.2222 | 12.9832 | 13.6168 | eligible |
| teamform_state_on_b2b | 14.4012 | 13.3327 | 13.8773 | eligible |
| teamform_state_on_ridge_stack | 14.5161 | 13.4362 | 13.9866 | eligible |
| raw_teamdaily_on_ridge_stack | 15.0234 | 13.8232 | 14.4358 | eligible |
| corr_ridge_on_ridge_stack | 14.2328 | 12.9023 | 13.5838 | eligible |
| corr_spline_on_ridge_stack | 14.2575 | 12.9161 | 13.6034 | eligible |
| corr_boosted_on_ridge_stack | 14.2454 | 12.9362 | 13.6065 | eligible |
| darko_epm_*_diag (best: simplex) | 14.0532 | 12.8180 | 13.4498 | diagnostic |
| stack_*_all10_diag (best: equalcal/simplex) | 13.9987 | 12.8092 | 13.4225 | diagnostic |

## Headline contrasts (pooled, candidate − control; negative favours candidate)

| Candidate | vs b2b Δ [95% week CI], Holm p | vs prior Δ [95% week CI], Holm p |
|---|---|---|
| stack_simplex_elig | −0.0159 [−0.106, +0.073], 1.0 | −0.0738 [−0.166, +0.017], 1.0 |
| stack_ridge_elig | −0.0129 [−0.104, +0.077], 1.0 | −0.0708 [−0.163, +0.020], 1.0 |
| stack_ols_elig | −0.0128 [−0.104, +0.078], 1.0 | −0.0708 [−0.163, +0.021], 1.0 |
| stack_equalcal_elig | +0.0523 [−0.048, +0.152], 1.0 | −0.0057 [−0.107, +0.096], 1.0 |
| teamform_state_on_b2b | **+0.3127 [+0.154, +0.468]**, holm-rejected harm | +0.2548 [+0.092, +0.416] |
| teamform_state_on_ridge_stack | **+0.4221 [+0.240, +0.601]**, holm-rejected harm | +0.3642 [+0.183, +0.543] |
| raw_teamdaily_on_ridge_stack | **+0.8713 [+0.581, +1.161]**, holm-rejected harm | +0.8134 [+0.528, +1.104] |
| corr_ridge_on_ridge_stack | +0.0193 [−0.095, +0.134], 1.0 | −0.0386 [−0.170, +0.094], 1.0 |
| corr_spline_on_ridge_stack | +0.0389 [−0.071, +0.151], 1.0 | −0.0191 [−0.146, +0.108], 1.0 |
| corr_boosted_on_ridge_stack | +0.0420 [−0.065, +0.149], 1.0 | −0.0159 [−0.133, +0.105], 1.0 |

Game-cluster sensitivity agrees in sign throughout (evidence JSON). Fold signs: eligible
stacks are negative vs b2b in 2021 (−0.026/−0.030) but ≈0 in 2022 (−0.001…+0.002) — the
"both seasons" gate fails on the point estimate as well as the pooled CI/Holm. Corrections
help trivially in 2022 vs b2b (−0.015/−0.001/+0.019) and hurt in 2021 (+0.050/+0.075/+0.063).
Holm rejections in the primary family are only the *harms* (raw team_daily and team-form
states). Placebo distributions (repair N2; 6 seeds each incl. 535, point Δ vs b2b pooled —
diagnostic, unadjusted): deranged team-ID draws **+0.463…+0.760** (median +0.584, 0 self-mapped
teams in every draw); global residual-shuffle null draws **+0.336…+0.564** (median +0.438);
within-team order (recency) draws **+0.195…+0.396** (median +0.279). The true state (+0.313) is
the *least* harmful of its team-ID/global comparison sets (rank 1 of 7 in each, beating all 12
draws) yet still harmful vs the zero correction; against within-team recency draws — which
preserve each team's residual level and destroy only timing — 5 of 6 draws are *less* harmful
than the true state, so timing/recency adds nothing beyond team level. Seed-535 paired week
contrasts (secondary): team-ID +0.612 [+0.465,+0.758], within-team recency +0.201 [+0.040,+0.357],
global shuffle +0.351 [+0.186,+0.514]. **Recent team error after the dated controls does not
persist usefully at any tested update size** (α grid below); at the predeclared α=0.08 the state
mostly injects variance, and random corrections are generally worse still.

## Coefficient / collinearity / cold-start audits

- Eligible stacks converge to almost the same solution: median coefs (bpm, pipm) OLS
  (0.713, −0.023), ridge (0.711, −0.021), simplex (0.694, 0.000), common scale ≈0.69;
  coefficient SD across 47 fitted checkpoints ≤0.032 (stable); centred condition number
  median 3.32 (eligible pair is well conditioned). Equal-calibrated forces (0.304, 0.304),
  scale 0.608, and is worse — the data want bpm alone, shrunk.
- Leave-one-arm-out (ridge): dropping pipm *improves* pooled RMSE by 0.0035 (it adds
  nothing); dropping bpm worsens by +0.2512. All-10 diagnostic ridge: condition number 43.0,
  scale 1.13, every dropped arm changes pooled RMSE by ≤0.015 — the ten-arm blend is
  redundant on these folds (consistent with #570's zero direct weight).
- Cold-player fallback shares of the raw parents are negligible (≤0.0018; pipm/bpm ≈1.4e-6),
  so cold-start handling does not drive any result here. Centering: parent means are reported
  per checkpoint (first vs last fit in evidence); OLS/simplex use raw parents with a free
  intercept, ridge-to-equal penalises deviations from the pool mean blend.

## Secondary metrics and safety (pooled)

Win probabilities (expanding earlier-only sigma map): b2b log loss 0.6383 / Brier 0.2236 /
prob bias +0.0026 / ECE 0.0169 / 80% interval coverage 0.828; ridge stack 0.6409 / 0.2247 /
−0.0089 / 0.0213 / 0.829; team-form-on-b2b 0.6532 / 0.2296 / −0.0029 / 0.0520 / 0.815;
boosted correction 0.6408 / 0.2248 / −0.0040 / 0.0323 / 0.828. Margin biases: controls ≈−0.25,
stacks ≈+0.16 (all < 1 pt). Coverage: 100% paired (≥95% gate) for every scored arm; fallbacks
labelled (stacks 146, corrections 352 games). Safety slices vs b2b (pooled): worst supported
slice harm — ridge stack +1.6% (rest-diff ≥3, n=50), boosted +1.7% (early-season, n=157),
corr-ridge +2.3% and corr-spline +2.7% (both only on the n=50 rest slice, flagged >2%),
team-form +5.0%/+6.4%, raw +15.2% (strawman comparator, non-decision-relevant). Neutral-site
slice is unsupported (n=2 pooled; predeclared threshold 30) and reported as such. Cost: full
run 28.9 s / 1.32 GiB peak on this machine.

**Feasible-window verdict.** The analytic roadmap illustration, correctly wired in repair
(N3: control_a = `b2b_control` RMSE 13.5645 with candidate-vs-b2b paired SD 67.65;
control_b = `prior_only_team` RMSE 13.6224 with candidate-vs-prior SD 63.64; inter-control
gap 0.0579), puts the reduction needed for 80% joint passage vs the stronger control at
**0.200 pts over two seasons** (binding scale, §evidence `analytic_feasible_window…`;
unchanged to 1e-3 by the rewiring). The best eligible point estimate is −0.016. Effects of
the observed size are a shortfall at any horizon on this variance (same conclusion as #637);
a prospective trial at these effect sizes is a no-go. This is a planning statement, not a
claim about other effects.

## Exposed post-selection stress (separate; no tuning)

Actual frozen #536 ensemble (`ensemble_all_projected`, frozen OLS), regular season:
2023–24 (Gold season 1) 1,230 games RMSE **14.0051**; 2024–25 (Gold season 2) 1,225 games
RMSE **13.8632**; pooled Gold 2023–25 2,455 games MSE 194.169 (RMSE 13.934); Silver 2025–26
1,225 games MSE 207.764 (RMSE 14.4140). Playoffs kept separate — Gold playoffs 166 games
MSE 266.492, Silver playoffs 85 games MSE 279.671. These inspected seasons are stress checks
only; no candidate was selected on them (diagnostic stacks above are dev-fold numbers, not
stress numbers).

## Limitations

- No pre-2021 OOF parent panel exists, so early-2021 stack/correction forecasts fall back to
  labelled comparators (146 / 352 games). The fallback is the specified #637 behaviour, not a
  silent substitution; a cleaner two-fold stack needs rebuilt pre-2021 vintages (roadmap B/D).
- Only two eligible parents exist; the eligible stack is effectively calibrated bpm. The
  diagnostic DARKO+EPM/all-10 gains (−0.08…−0.14) are exactly the sizes dev-fold tuning
  would manufacture and are given no evidentiary weight beyond mechanism checks.
- Roster churn is proxied (season shrink ×0.5; <5-game early-season flag); no verified
  roster-turnover series was available. Support features are team game-count proxies, not
  per-player cold shares (parent cold shares audited separately, ≈0).
- One team-state configuration (α=0.08 etc.) was predeclared as primary and was not tuned on
  the dev folds. A post-review diagnostic α grid (repair N1, labelled diagnostic in evidence,
  primary unchanged) gives pooled Δ vs b2b: α=0.005 → −0.020, 0.01 → −0.025, 0.02 → −0.009,
  0.04 → +0.070, 0.08 → +0.313. So the α=0.08 harm is a property of update size, and the
  substantive finding is that *any* persistence is ≤≈0.025 pts at the best α — far below the
  ≈0.136 gate floor (1% of control RMSE) and the ≈0.20 required reduction above.
- Transfer: the team term is a game-level forecast correction only. Nothing here writes or
  exports neutral player ratings, and the quantified team-form effect on games is harmful
  under both bases, so there is nothing to transfer.

## Repair round — PR #653 review (N1–N5, verdict unchanged)

Independent review reproduced "retain b2b_control" (reviewer's rerun identical modulo telemetry;
extra diagnostics: eligible+b2b weekly stack −0.052…−0.055, hindsight blend 0.065, lag-1
autocorr 0.011 — all far below the ≈0.136 gate floor). No blockers. Dispositions:

- **N1 α framing — fixed.** α-sensitivity grid reproduced in evidence
  (`alpha_sensitivity_diagnostic`, true state on b2b): 0.005 → −0.020, 0.01 → −0.025,
  0.02 → −0.009, 0.04 → +0.070, 0.08 → +0.313 pooled Δ vs b2b. The inaccurate
  α sentence from the first version is removed everywhere; reframed as above
  (harm at α=0.08 is an update-size property; persistence ≤≈0.025 at best α).
- **N2 placebos — fixed.** 6-seed distributions per placebo type in evidence
  (`placebo_distributions`, incl. true-state rank); proper within-team order recency placebo
  added; the old cross-game shuffle is relabelled `global_residual_shuffle_null`; team-ID
  permutations are now derangements (0 self-mapped in every draw, reported per draw);
  the first version's placebo-parity claims are replaced with the distribution-accurate
  reading in the contrasts section. Seed-535 paired CIs remain as secondary contrasts.
  Numbers that moved: seed-535 team-ID placebo +0.359 → +0.612 (derangement);
  seed-535 recency arm +0.351 → +0.201 (now within-team; the +0.351 series is preserved
  unchanged under the global-shuffle name).
- **N3 power wiring — fixed.** `candidate_power_analytic` wires control_a=`b2b_control`
  (RMSE 13.5645, SD of candidate−b2b sqerr diffs 67.65) and control_b=`prior_only_team`
  (RMSE 13.6224, SD of candidate−prior sqerr diffs 63.64) genuinely; evidence labels now say
  so. Binding requirement recomputes to **0.20008** (was 0.19999; <0.001 moved). A
  perturbation test pins the roles (prior perturbation moves only sd_b; candidate
  perturbation moves both SDs, neither control RMSE).
- **N4 eligibility — hardened.** `assert_panel_eligibility` runs fail-closed at runner start:
  every primary parent must carry the `pre_dev_constants` audit and panel `eligible` status
  in both folds, and every primary candidate's parents must be eligible-or-control
  (`PRIMARY_PARENTS`). Weekly-expanding fits have no single `CandidateArm` ancestor date, so
  the equivalence is asserted rather than contorted into `CandidateArm`; records now derive
  `tuning_audit`/`parents`/`parent_audits` from the audit table instead of hard-coded strings.
  **Provenance (only what is true):** all constants were declared in the module draft before
  the first run; a 500-draw smoke run then caught the placebo-isomorphism bug, was discarded,
  and was repaired (placebo plumbing only — no constant changed in response to fold outcomes)
  before the sealed run; the N1 α grid is a labelled post-review diagnostic and the primary
  α=0.08 is unchanged. No tuning on dev-fold outcomes was performed at any point.
- **N5 wording — fixed.** (a) Week-checkpoint vs daily team-state clocks distinguished above.
  (b) Raw `team_daily` comparator labelled strawman/predeclared/non-decision-relevant in doc
  and evidence. (c) Handoff status updated (PR #653 repair round). (d) Per-season Gold stress
  RMSEs reported (14.0051 / 13.8632; pooled 13.934).
- **B0 CI layout failure — fixed.** CI failed only
  `test_main_rejects_output_inside_repo`: in the pip-installed layout the test's
  `__file__`-derived "repo" mismatched `main()`'s detection, the guard never fired, and
  `run_evidence` raised `FileNotFoundError` on the tmp data root first (classic
  layout-masking). `main()` now validates the output location *before* any input loading,
  rejecting outputs inside three resolved trees: the cwd tree, the `bil` package's parent
  tree (from `bil.__file__`; `src/` in a checkout, site-packages installed), and the
  historical checkout root. The test derives its inside path from a monkeypatched cwd
  (fake repo dir), uses a nonexistent data root (so a missing guard would surface as
  FileNotFound, not SystemExit), and also checks the package-tree refusal from an unrelated
  cwd. Verified in both layouts: checkout (1 passed) and installed-layout simulation
  (`src/bil` copied to a target dir, `bil.__file__` under that target, single test run from
  an unrelated cwd with `PYTHONPATH=<target>`: 1 passed). Other `__file__` uses in this
  module are layout-robust: the module SHA pins resolve the sibling `m12_panels.py` in the
  same package directory in both layouts; the panels-imported benchmark/reproduction helpers
  fail soft (`available: False`) when repo-relative docs are absent installed.

Primary panel numbers are unchanged in the repair rerun (STEP-0 max diff still 0.0;
every primary RMSE identical to the pre-repair evidence except the two seed-535 placebo arms
named in N2). Diffs are limited to the N1–N5 fields above.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.evaluation.m12_ensemble_teamform \
  --data-root "$ROOT/data" \
  --fixture /private/tmp/bil570/reference-v1 \
  --output /private/tmp/bil639-repair2/ensemble-teamform-evidence.json
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_ensemble_teamform.py -q
```

Output refuses overwrite (exclusive-create), stays outside the repo; data tree read-only.
STEP-0 inside the runner fails closed if fresh #637 panel RMSEs drift >1e-4 from the committed
#651 numbers.
