# Chronological comparison panels and two-control power (#637)

**December 12, 2026 · Original design · retrospective replay (development evidence) · no prospective claim**

Module: `src/bil/evaluation/m12_panels.py` (`bil.evaluation.m12_panels`, version
`m12-panels-issue-637-v1`). Tests: `tests/test_m12_panels.py` (36 synthetic tests).
Evidence: `/tmp/bil637-repair/panel-evidence.json` (SHA-256 `de9d00e5…020733d`,
wall 34.2 s, peak RSS ≈ 2.50 GiB; refuses overwrite, outside repo). Frozen modules
(#536, #570, #537) imported, never modified. **Repair (#651)**: ancestry audit,
earlier-only pace, pre-2021 control selection, binding-control power scale —
headline control numbers move ≤0.001 (near-tie explained below); #536
reproduction targets are unchanged and exact.

## STEP-0 reproduction map (verified before building)

| Target | Source | Reproduced here |
|---|---|---|
| #536 Gold regular | `m11-final-benchmark.json` counts + pinned MSE 194.16896247; fixture `verify_fixture` | 2,455 games, 418,479 possessions, ensemble MSE 194.1689624726805 (216 checks, max gap 3.6e-12) |
| #536 Silver regular | same | 1,225 games, 210,318 possessions, MSE 207.76355697521564 |
| #536 playoffs (kept separate) | supplement pins | Gold playoffs 166 games MSE 266.492; Silver playoffs 85 games MSE 279.671 |
| #570 Gold pooled headlines | `m12-direct-margin-issue-570.md` | fixture-derived ten-arm RMSE 13.9345 (published 13.934), team_daily 14.0913 (published 14.091); direct−ten week Δ +0.159 [0.087, 0.230] as published constant |
| #607 Gold common | `m12-possession-grading-issue-607.md` | fixture full-pool ten-arm level-free MSE 14251.658 vs #607 common-pool 14251.63; tolerance 0.05 stated and enforced (fail-closed); ΔLF +7.51 [5.14, 9.81] as published constant |
| #572 planning anchor | `m12-preregistration-issue-572.md` | adopted paired squared-error SD 55.90, control RMSE 13.934 — labelled planning input |

## Reconciliation (recomputed in-run, asserted equal to disclosed lists)

**Ten unorientable games.** Loader regular 2023–25 (3,690) minus #536 fixture
regular keys (3,680), recomputed in `run_evidence` from the loader and asserted
equal to the disclosed list: `0022400147` (2024-11-02), `0022401229` (2024-12-14),
`0022401230` (2024-12-14), `0022400621` (2025-01-23), `0022400633` (2025-01-25),
`0022500147` (2025-11-01), `0022501229` (2025-12-13), `0022501230` (2025-12-13),
`0022500578` (2026-01-15), `0022500602` (2026-01-18) — all with loader home/away
`None`. Reason: `home_away_none_in_loader`.

**Two possession target disagreements.** Recomputed in-run from panel-vs-fixture
`y` on common keys (asserted equal): game `0022300918` seq 56 (panel 0.0 vs
fixture 200.0 pp100, gold_2023_24) and `0022400883` seq 188 (0.0 vs 300.0,
gold_2024_25). Reason: `panel_vs_fixture_y_disagreement_excluded_by_607`.

**Missing/fallback rows.** Ledger pairs every expected key × arm. Real run:
2,460 expected dev keys; controls scored 2,460/2,460 with zero weekly-fit
fallbacks (fallback path exercised synthetically).

## Ancestry audit (PR #651 B1) — producer tuning windows per arm

Snapshot-dated ≠ clean ancestry: most arms selected hyperparameters on the
scored 2021–23 folds. Audit (file:line in this checkout):

| Arm | Tuning/fit window evidence | Tier here |
|---|---|---|
| epm_v2 | `epm/v2_select.py:303` selection over `DEV_SEASONS` (`epm/v2_inputs.py:40` = (2021,2022)) | diagnostic_only (dev_tuned) |
| ei_daily | M9.6 rating-cache archive shared with darko_dpm (`lebron/validation.py:101-102`); no separately traced pre-dev selection | diagnostic_only (tuning_unverified) |
| darko_dpm | `darko/validation.py:441-461` temporal+penalty grid selected on 2021/2022 blocks | diagnostic_only (dev_tuned) |
| lebron | `lebron/validation.py:94` CALIBRATION_SEASONS=(2021,2022); ll.105-106 in-sample λ/half-life selection | diagnostic_only (dev_tuned) |
| openrapm | `openrapm/development.py:28` DEVELOPMENT_SEASONS includes 2021,2022 | diagnostic_only (tuning_unverified) |
| pipm_classic | `pipm-freeze-v1.json` selected_parameters: none (S5 constants) | **eligible** (pre_dev_constants) |
| bpm_bpm2 | `bpm-freeze-v3.json` selected_parameters: none; S8 constants fit 1996–2016 | **eligible** (pre_dev_constants) |
| xpm | `xpm/rapm.py:444-453` `select_hyperparameters` over DEV_SEASONS (`:69`), call site `:688` | diagnostic_only (dev_tuned) |
| current_pulse | `pulse/season.py:14-16` REML on three seasons before each rated season; drift-arm selection not fully traced | diagnostic_only (tuning_unverified) |
| arc | `arc-loki-freeze-v2.json` dev_selection manifest; `m11-final-comparative-study.md:693` outcome-informed | diagnostic_only (dev_tuned) |

Consequences in code: `CandidateArm.snapshot_verified` boolean is **removed**;
callers must supply real per-origin `SnapshotRecord`s (model_id, config_hash,
as_of_date, season) extracted from adapter snapshots — checked fail-closed
(season match, as_of ≤ origin, hash shape, single identity per arm). Snapshot
arms with dev-tuned/unverified tuning get reason `snapshot_dated_tuning_unverified`
/ `snapshot_dated_dev_tuned_diagnostic` (no ancestor-date claim), status
`diagnostic_only`, and are **excluded from eligibility contrasts and every Holm
family** (reported separately, labelled unadjusted). This reverses the first
version's `eligible` marking for xpm/epm_v2/lebron/darko_dpm/ei_daily/openrapm/
current_pulse/arc.

**Pace.** Parent raws are scaled by an earlier-only pace = mean team-game
`poss` on pre-2021 seasons (2018–2020, same column/definition as #39):
**101.092**. The frozen 99.928… is a 2021–23 in-fold mean (`xpm/forecast.py:34`
documents exactly that) and appears only as a labelled sensitivity (parent
RMSEs move ≤0.03; table in evidence `pace.parent_rmse_primary_vs_frozen_sensitivity`).

## Panel design

**Folds/clocks.** Expanding folds 2021–22, 2022–23 (1,230 each, 25 weeks each);
forecasts use strictly-earlier games; weekly pools require `known_ord <
checkpoint`; everything <2023-07-01 enforced. Labels separate (expand later
origins only; own-label and membership mutation tested). Forecast rows carry
no outcome/lineup/minute/scoring fields.

**prior_only_team.** `x_prior` = ridge team-rating diff (`ridge_team_ratings`
semantics; #536 `team_daily` raw form). Config is **selected on pre-2021
seasons only** by the #39 grid (`select_prior_config`, targets 2018–2020):
chosen **120d / ridge 4** (grid RMSE 13.5039 vs 60/4 13.5049 — a near-tie;
the frozen #536 60/4 was dev-selected and is not reused). The first version's
120/4 was in fact not a priori; the repair makes the same choice legitimately
out-of-fold. Prediction mirrors #570's game-trained form; weekly refits,
slope ridge 10, min-30 fallback labelled.

**b2b_control.** Identical + `b2b_home − b2b_away`, penalty 100 (#561 unit).

**Neutral/disrupted.** Home column is 0 at neutral sites in **both** the prior
ridge training rows and weekly calibration (repair N3; earlier version masked
only calibration — 94 neutral history games fed the home term). Disrupted
(2019–20 restart ≥2020-07-30, all 2020–21) separate coefficient (penalty 100);
sensitivity excludes all 1,168 distinct disrupted labeled history games from
fit pools (pooled prior 13.673 / b2b 13.610 vs primary 13.622 / 13.565 —
ordering unchanged). Neutral counts: 88 restart games in 2019 + 3 in 2018
(94 history total incl. seasons before 2019), 2 eval games in 2022, 0 in 2021.

**Feature pins.** Ledger manifest `a60ea834…511b48b` verified; #537
`assert_forecast_fields` guard; canonical source rights/time-basis/fallbacks
recorded. Historical clocks are retrospective date proxies.

## Development scores (paired incl. fallbacks; parents are uncalibrated raws)

| Arm | Pooled | 2021–22 | 2022–23 | Tier |
|---|---:|---:|---:|---|
| prior_only_team | 13.622 | 14.242 | 12.973 | control |
| b2b_control | 13.565 | 14.183 | 12.917 | control |
| pipm_classic (raw) | 14.578 | 15.279 | 13.842 | eligible |
| bpm_bpm2 (raw) | 13.830 | 14.308 | 13.335 | eligible |
| epm_v2 (raw) | 13.581 | 14.085 | 13.058 | diagnostic |
| ei_daily (raw) | 13.601 | 14.128 | 13.053 | diagnostic |
| darko_dpm (raw) | 13.639 | 14.149 | 13.110 | diagnostic |
| lebron (raw) | 13.715 | 14.153 | 13.264 | diagnostic |
| openrapm (raw) | 13.609 | 14.172 | 13.022 | diagnostic |
| xpm (raw) | 13.592 | 14.057 | 13.110 | diagnostic |
| current_pulse (raw) | 13.717 | 14.239 | 13.175 | diagnostic |
| arc (raw) | 13.819 | 14.207 | 13.419 | diagnostic |

Eligible contrasts only enter Holm. **Holm scope declared**: three families
(fold 2021, fold 2022, pooled), 5 tests each (b2b−prior; bpm_bpm2 and
pipm_classic vs both controls). Rejections: pooled — b2b−prior (p_holm 0.003),
bpm−b2b (0.016), bpm−prior (0.047), both pipm losses; 2021 — b2b−prior,
pipm−b2b; 2022 — bpm both, pipm both. Diagnostic contrasts are reported
unadjusted beside them; under the pre-repair unfiltered 21-test family,
arc−b2b in 2022 had p_holm 0.016 — that classification was the B1 bug, and
arc is now diagnostic-only (its 2022 diagnostic contrast is +0.502
[+0.199, +0.807], i.e. raw arc loses to b2b there). Key contrast:
b2b−prior pooled −0.058 [−0.096, −0.021]; folds −0.060 / −0.056.

**Old → new control numbers (549130a → repair)**: pooled prior 13.6220→13.6224,
b2b 13.5641→13.5645 (config re-selection landed on the same 120/4 by a 0.001
pre-2021 margin; neutral masking in the prior ridge is the residual mover).
Parent numbers move only via pace rescaling (≤0.03 RMSE; see evidence).

## Power analysis (joint rule vs both controls, binding scale)

Rule (#572/roadmap): vs each control, reduction ≥ max(0.05, 1% RMSE), week-CI
upper <0, ≥95% coverage, ≥20 weeks, slice harm ≤2%. **Effects are stated vs
the stronger (binding) control in both sims** — fixture base = ten-arm
(stronger by 0.157), dev base = b2b_control (stronger by 0.058). Challenger =
real proxy series error-scaled to the effect (fixture `darko_dpm`; dev raw
`epm_v2`), empirical Monday-week resampling, 1,500 reps/cell, seed 535.

**Analytic (both series, gap accounted).** Required reduction vs ten-arm
(90% per-control ⇒ ≥80% joint union bound): **0.191 pts (2 seasons) / 0.213
(1 season)**. Required vs team_daily alone is 0.206/0.233, which expressed on
the ten-arm scale is 0.206−0.157=0.049 / 0.233−0.157=0.076 — never binding.
Binding = max ⇒ 0.191 / 0.213 vs the stronger control. (The first version's
0.206/0.233 headline wrongly compared per-control requirements across scales.)

**Empirical fixture sim (vs ten-arm).** 0.00→≈0; 0.05→≤0.04; 0.10→0.21@20wk
declining (below the ≈0.139 point gate: infeasible at any horizon); **0.20 →
0.84@20wk, 0.90@26wk, 0.97@52wk**; 0.30 → ≥0.99@20wk.

**Empirical dev sim (vs b2b, stronger).** 0.20 → 0.43@20wk, 0.52@26wk,
**0.798@52wk (just short of 80%)**; **0.30 → 0.72@20wk, 0.83@26wk, 0.98@52wk**.

**Sweeps (N1).** Coverage: joint = 0 at 0.90 coverage (gate), unchanged at
0.95/0.99/1.00. Harm threshold 0.00–0.05: joint unchanged in both sims (scaled
proxy improves on the slice vs base everywhere here; the harm gate never binds
in these configurations — reported, not hidden).

**Feasible-window verdict (unified scale).** Effects ≤0.10 pts vs the stronger
control are a shortfall at any horizon. On fixture-scale variance, ≈0.20 pts
is feasible within one season (≥84% at 20 weeks); on dev-fold variance, 0.20
pts just misses 80% even at two seasons (79.8%) and ≈0.30 pts is feasible
from 26 weeks. Insufficient power is a no-go for a trial, not for a labelled
offline screen.

## Limitations

- Diagnostic parent arms are dev-tuned or tuning-unverified (audit above);
  their raw scores cannot support dev-fold superiority claims. Only
  pipm_classic/bpm_bpm2 are eligible parents, and both are uncalibrated raws.
- The full #536 reference is post-selection stress only.
- Power challengers are scaled-proxy planning hypotheticals; sim CI gate is a
  labelled cluster-robust normal approximation; harm slice never binds here.
- Historical clocks are retrospective date proxies; Gold/Silver are exposed.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.evaluation.m12_panels \
  --data-root "$ROOT/data" \
  --fixture /private/tmp/bil570/reference-v1 \
  --output /tmp/bil637-repair/panel-evidence.json
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_panels.py -q
```

Output refuses overwrite, stays outside the repo; data tree read-only.
Diff vs the 549130a evidence is limited to eligibility/statuses, pace-scaled
parent numbers, control-config numbers (≤0.001), Holm scope and power
verdicts; #536 counts/MSEs are byte-identical.
