# Chronological comparison panels and two-control power (#637)

**December 12, 2026 · Original design · retrospective replay (development evidence) · no prospective claim**

Module: `src/bil/evaluation/m12_panels.py` (`bil.evaluation.m12_panels`, version
`m12-panels-issue-637-v1`). Tests: `tests/test_m12_panels.py` (26 synthetic tests).
Evidence: `/tmp/bil637/panel-evidence.json` (SHA-256 `2065e5a7…915bcf`, wall 22.5 s,
peak RSS ≈ 998 MiB; output refuses overwrite and stays outside the repo).
Frozen modules (#536 reference, #570 direct margin, #537 manifest helpers) are
imported, never modified. No enrollment, deployment or change to a frozen study.

## STEP-0 reproduction map (verified before building)

| Target | Source | Reproduced here |
|---|---|---|
| #536 Gold regular | `m11-final-benchmark.json` counts + pinned MSE 194.16896247; fixture `verify_fixture` | 2,455 games, 418,479 possessions, ensemble MSE 194.1689624726805 (216 checks, max gap 3.6e-12) |
| #536 Silver regular | same | 1,225 games, 210,318 possessions, MSE 207.76355697521564 |
| #536 playoffs (kept separate) | supplement pins | Gold playoffs 166 games MSE 266.492; Silver playoffs 85 games MSE 279.671 |
| #570 Gold pooled headlines | `m12-direct-margin-issue-570.md` | fixture-derived ten-arm RMSE 13.9345 (published 13.934), team_daily 14.0913 (published 14.091); direct−ten week Δ +0.159 [0.087, 0.230] taken as published constant, not recomputed |
| #607 Gold common | `m12-possession-grading-issue-607.md` | fixture full-pool ten-arm level-free MSE 14251.658 (pin) vs #607 common-pool 14251.63; ΔLF +7.51 [5.14, 9.81] taken as published constant |
| #572 planning anchor | `m12-preregistration-issue-572.md` | adopted paired squared-error SD 55.90, control RMSE 13.934 — reused as labelled planning input |

## Reconciliation (explicit lists)

**Ten unorientable games.** Loader regular-season games 2023–25 total 3,690;
the #536 fixture holds 3,680 regular keys. The exact set difference, derived in
this issue by re-running the loader-vs-fixture diff, is ten games whose loader
home/away are both `None` (no orientation exists to score): `0022400147`
(2024-11-02), `0022401229` (2024-12-14), `0022401230` (2024-12-14),
`0022400621` (2025-01-23), `0022400633` (2025-01-25), `0022500147` (2025-11-01),
`0022501229` (2025-12-13), `0022501230` (2025-12-13), `0022500578` (2026-01-15),
`0022500602` (2026-01-18). They are excluded by key alignment in #570 and are
retained in this panel's expected-key ledger pattern with reason
`unorientable_or_unlabeled_in_loader` whenever they occur in a scored window.

**Two possession target disagreements.** #607 excluded exactly one
panel-vs-fixture `y` mismatch per Gold fold. Derived here by exact y diff on
common keys (210,324 and 208,155 common keys including the mismatch; 0 in
Silver): game `0022300918` seq 56 (panel y 0.0 vs fixture 200.0 pp100) and game
`0022400883` seq 188 (panel 0.0 vs fixture 300.0). Reason for both:
`panel_vs_fixture_y_disagreement_excluded_by_607`.

**Missing/fallback rows.** The dev panel ledger pairs every expected key with
every arm (status `scored` / `fallback` / `withheld` / `not_in_panel` + reason).
In the real run: 2,460 expected dev keys, every arm scored 2,460 with zero
withheld and zero weekly-fit fallbacks (the fallback path is exercised in
synthetic tests with an empty history pool). #570's one stale-origin fallback
game (2024-12-09) remains a #570 replay fact, not a dev-panel row.

## Panel design

**Folds and clocks.** Expanding chronological folds 2021–22 and 2022–23 (1,230
regular games each, 25 Monday weeks each). A game's forecast uses only games
played strictly before its date; weekly calibration pools require
`known_ord = day+1 < checkpoint` (first game date of the Monday week);
all tuning/calibration information is strictly before 2023-07-01 (enforced —
any eval game on/after the cutoff fails closed). Labels are a separate mapping:
earlier eval labels expand later origins only and never enter their own
forecast (mutation-tested). Forecast rows have no margin, lineup, realized-minute
or scoring fields.

**Control 1 — `prior_only_team` (fixed definition).** The #570
team_daily/prior-only form: feature `x_prior` = ridge team-rating difference
(designated home − away) with fixed half-life 120 d, ridge 4.0, 365 d window
(`ridge_team_ratings` semantics, home beta excluded; fixed a priori, not
selected on the folds). Prediction:
`home_coef·home_ind + disrupted_coef·disrupted_home + slope·x_prior`, weekly
refits, slope ridge 10.0, minimum 30 pool games, else a labelled fallback
(slope 1, home = non-neutral pool mean margin).

**Control 2 — `b2b_control` (basic back-to-back).** Identical design plus
`b2b_home − b2b_away` (flags from the strictly-earlier schedule via the pinned
#561 ledger), penalty 100 on that coefficient only.

**Neutral sites / disrupted seasons.** `home_ind = 0` at neutral sites (no home
term for the designated home team). 2019–20 restart games (on/after 2020-07-30)
and the full 2020–21 season carry a separate coefficient (penalty 100); the
sensitivity rebuild excludes all 1,168 distinct disrupted labeled history
games from every fit pool. Real-run neutral counts: 91 history games in 2019
(restart), 2 eval games in 2022, 0 in 2021. Sensitivity pooled RMSEs move from
prior 13.622 / b2b 13.564 to 13.672 / 13.610 — the disrupted handling does not
drive the control ordering.

**Parent arms.** The ten publisher arms enter as raw `game_raw` projections
through `checked_snapshot` (projected minutes, frozen pace) with **no** frozen
#349 head, intercept or ensemble weight — those were fit on both dev years and
must not touch dev panels. All ten arms produced snapshots for all 2,460 dev
games (mean cold-fallback share ≤0.002). Candidate arms from #639+ enter via
`CandidateArm`: withheld unless `ancestor_fit_through` is strictly before every
origin and before 2023-07-01, or snapshot-verified per origin.

**Eligibility matrix.** Origin × arm × ancestor, per fold: both controls and all
ten parent arms are `eligible` with 1,230/1,230 supported in each fold
(ancestor = expanding matured pool for controls; `checked_snapshot` at origin
for parents). The frozen #536 reference carries status `stress_only` and is
never a dev-panel arm. Unsupported synthetic cells (late ancestor fit,
unverifiable ancestry, missing predictions) are withheld per game, counted in
the ledger, and never backfilled — tested.

**Feature rights/clocks.** Neutral/b2b/designated-home flags come from the
pinned game-context ledger (manifest SHA-256
`a60ea834…511b48b`, verified against the #561 pin), guarded by #537's
`assert_forecast_fields`; #537 canonical source declarations (rights, time
basis, fallbacks) are recorded in the evidence `feature_pins`. Historical
clocks remain retrospective date proxies, labelled as such.

## Development scores (paired, fallbacks included)

| Arm (pooled 2,460) | RMSE | 2021–22 | 2022–23 |
|---|---:|---:|---:|
| prior_only_team | 13.622 | 14.242 | 12.972 |
| b2b_control | 13.564 | 14.183 | 12.916 |
| xpm (raw) | 13.594 | 14.061 | 13.109 |
| epm_v2 (raw) | 13.578 | 14.084 | 13.053 |
| ei_daily (raw) | 13.600 | 14.130 | 13.049 |
| darko_dpm (raw) | 13.635 | 14.147 | 13.103 |
| openrapm (raw) | 13.611 | 14.176 | 13.022 |
| pipm_classic (raw) | 14.550 | 15.244 | 13.820 |

Parent rows are **uncalibrated raws** (no earlier-only head is fit here; that is
#639's stack step), so read them as parent inputs, not as calibrated forecasts.
Key paired contrasts (candidate − control, Monday-week 95% CI, 10,000 draws,
seed 535):

- `b2b_control − prior_only_team`: 2021–22 −0.060 [−0.106, −0.015];
  2022–23 −0.056 [−0.118, +0.002]; pooled −0.058 [−0.096, −0.021], Holm-adjusted
  p = 0.019 over the 21-contrast family. Consistent in sign/size with #561's
  basic correction on Gold (−0.075).
- No raw parent arm separates from both controls in both folds (e.g. xpm
  −0.181 [−0.334, −0.025] vs prior-only in 2021–22 but +0.137 [−0.084, +0.335]
  in 2022–23). Holm rejects only the b2b-vs-prior contrast and the two
  pipm_classic losses pooled.

## Power analysis (joint rule vs both controls)

Rule simulated (#572/roadmap §4): vs **each** control, point reduction
≥ max(0.05 pts, 1% of control RMSE), week-CI upper < 0, ≥95% coverage, ≥20
weeks, safety-slice relative harm ≤2%. Sim draws labelled: empirical
Monday-week resampling (1,500 replicates/cell, seed 535) of paired triples;
the planning challenger scales a real proxy series' errors
(fixture: `projected_darko_dpm`; dev: raw `epm_v2`) to the target effect vs
the base control, preserving empirical paired-difference variance and
cross-control correlation. CI gate uses a cluster-robust normal approximation
(labelled). Slice = high ten-vs-team disagreement games (fixture) / neutral
games (dev: only 2 — the slice gate never binds in either sim).

**Analytic recomputation of the 0.19–0.21 illustration (both error series).**
Using sd(d)=55.90 vs ten-arm (#570 adopted) and sd(d)=70.91 from fixture
ten-vs-team paired diffs, RMSEs 13.934 / 14.091:

| n games | SE vs ten | SE vs team | 80% joint (union bound) |
|---:|---:|---:|---:|
| 1,230 (one season) | 0.0572 | 0.0717 | **0.233 pts** (team control binds) |
| 2,455 (two seasons) | 0.0405 | 0.0508 | **0.206 pts** |

The roadmap's 0.19–0.21 one-season illustration uses only the ten-arm series;
with both series the one-season requirement is ≈0.23 points.

**Empirical simulation (fixture Gold series, base = ten-arm).** Joint passage:
effect 0.00 → ≈0.00 at every horizon; 0.05 → ≤0.04; 0.10 → 0.21 at 20 weeks
declining with n (true effect below the 0.139 point gate — infeasible at any
horizon); **0.20 → 0.84 at 20 wk (≈982 games), 0.91 at 26 wk, 0.97 at 52 wk**;
0.30 → ≥0.99 at 20 wk.

**Empirical simulation (dev series, base = prior-only, other = b2b).** Harsher
(dev proxy diffs are noisier): 0.20 → 0.25 / 0.29 / 0.50 at 20/26/52 weeks
(never feasible in grid; achieved vs b2b only ≈0.14 — b2b is the stronger
control]); **0.30 → 0.57 / 0.68 / 0.92**, first ≥80% at 52 weeks (≈2,558 games).

**Feasible-window verdict.** Under the actual joint rule: effects ≤0.10 pts are
a **shortfall at any horizon** (point gate 1% ≈ 0.14 pts binds before
variance does). One-season feasibility requires ≳0.20 pts on fixture-scale
variance (≳0.23 by the analytic both-series bound); on dev-fold variance a
0.30-pt effect needs a full two-season window (52 weeks) and 0.20 pts is
infeasible within two seasons. Coverage <95% or <20 weeks gives joint passage
exactly 0 by rule. Insufficient power is a no-go for a trial, not for a labelled
offline research screen (issue stop rule).

## Limitations

- Dev-fold parents are raw snapshot predictions without frozen heads and are
  weaker than the frozen stack; publisher tuning ancestry beyond the loaders'
  verified `fit_through < snapshot` check is not exposed by the adapters, so
  parent eligibility is `snapshot-dated`, not a proof of clean stack ancestry.
- The full #536 reference appears only as post-selection stress (reproduction
  block); it is not evidence for any dev-fold comparison.
- Power challengers are planning hypotheticals (scaled proxy series), not
  candidate models; the CI gate inside the simulator is a cluster-robust normal
  approximation, and the safety slice never binds in these configurations.
- Historical feature clocks are retrospective date proxies (no witnessed
  release evidence); Gold/Silver seasons are exposed development evidence.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.evaluation.m12_panels \
  --data-root "$ROOT/data" \
  --fixture /private/tmp/bil570/reference-v1 \
  --output /tmp/bil637/panel-evidence.json
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_panels.py -q
```

Output refuses overwrite and must stay outside the repo; the data tree is read only.
