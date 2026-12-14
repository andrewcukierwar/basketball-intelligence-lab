# FT-aware exposure in player impact (#641)

**December 14, 2026 · Exposure-isolation experiment on the time-corrected #548 update · retrospective development evidence · v1 artifacts preserved**

Module: `src/bil/models/m12_impact_ftaware.py`
(version `m12-impact-ftaware-issue-641-v1`), an additive path importing the
frozen #547/#548/#636 modules. No v1 file is modified. Tests:
`tests/test_m12_impact_ftaware.py` (20 synthetic tests). Sealed evidence and
the dated feature+rating export are written outside the repo by the CLI
(exclusive-create); their SHA-256 values are recorded below and in the
evidence JSON.

## Question and frozen design

Do corrected stopped-clock (FT-aware v1.1, #628) *training* exposures improve
estimates of player value on later possessions versus the original v1 clock
shares, holding the #636 past-only skill fit fixed?

(frozen before the scored run; see RESULTS for the numbers):

* **Training weights cross, scoring fixed.** Primary contrast: FT-aware
  training weights minus v1 training weights, both scored under the *fixed
  v1 scoring definition* (the exact #548 denominator). Any gain therefore
  cannot come from changing the denominator. The alternate scoring
  definition (FT-aware shares at predict time) is reported separately per
  arm and never decides. Unit exposure and actual points are conserved
  under both weightings (audited below).
* **New dev folds (earlier-only).** 2021-22: prior estimated on 2019-20
  labels alone, residuals start 2020-21. 2022-23: same one-season (2019-20)
  prior, expanding residuals from 2020-21. Skill features come from the
  #636 `PastOnlySkillProvider` (cadence `season_opening_july1`): at the
  2019 opening every channel uses the declared fixed initialization over
  eligible 2018-19 walk history. Prior-fit and residual-training possessions
  are disjoint by construction; checkpoints train only on strictly earlier
  possessions. Targets are #547 raw actual points; the solver is the fixed
  #547/#548 4000/8000 ridge with weekly expanding checkpoints.
* **Channel exclusions from evidence available at each fit.** Dev origins
  predate the 2023-07-01 cutoff at which the dev-derived ft_pct/stl_per_36
  holdbacks became known, so the dev primary priors include every side
  channel. The frozen exclusion is used only on post-cutoff stress folds,
  plus one labelled retrospective sensitivity arm on each dev fold.
* **Part 2 (secondary, one change at a time, FT-aware training):** expanded
  prior (2019+2020 labels, 2022 fold), disrupted-masked prior (possessions
  on/after the 2020-07-30 restart excluded from prior targets), fixed
  730-day residual window (#220 W2 form), and static season-opening cadence
  versus weekly. Cold fallbacks and fit seconds are tracked per arm.
* **Statistics.** Primary: actual-point possession MSE on identical later
  keys including fallbacks. Paired Monday-Sunday Eastern-week bootstrap,
  10,000 draws, seed 535, whole-game sensitivity; level-free and in-slice
  calibrated views reported. Holm over the declared primary family
  {2021-22, 2022-23, pooled dev}. Season-opening K0 uses a disjoint
  season-only zero-prior target (ridges 2000/4000, fixed v1 weights,
  >=250 possessions/side, equal-player centering, cold fallback 0 for
  future players). Gold/Silver folds and the ten-arm fixture grading are
  post-selection stress only, reported separately and unadjusted.

**Context-head limitation (explicit).** The frozen #607 shared context head
is fit through 2023-04-09, which *includes* both dev fold seasons; applying
it at 2021-22/2022-23 origins would violate the strictly-earlier rule. The
dev primary is therefore context-free but matched (both arms carry only the
scalar scoring intercept, exactly as in #548). Context-matched grading
(`matched_hca` base plus player signal, per #607) is reported only on the
post-selection Gold/Silver stress folds, where the head predates every
graded possession. **The #223 rolling offset is NOT built** — the possession
panel carries no score-state columns (margin/period state), so the #223
offset cannot be computed without fabricating inputs or rebuilding the
#223 panel (out of scope, lead-accepted). The #220 730-day baseline is
retained as the window730 arm; downstream must not assume a #223 offset is
present in these ratings. The home/context component is covered only by
the stress-fold context-matched view.

## STEP-0 reproduction (before building)

* **#548 v1 baselines (#636 evidence).** Gold 2023-24 combined MSE 14053.505
  (v1 fit) vs 14053.272 (past-only corrected), Δ −0.233; prior-only
  14071.245 vs 14069.378, Δ −1.866; on-court-only identical (14055.698).
  Gold 2024-25 Δ −0.159 combined / −0.731 prior; Silver 2025-26 Δ −0.177 /
  −0.596. Prior-training rows changed by the correction: 2019 season
  400/529, 2020 season 443/540; 2021/2022 zero rows. Our pipeline probe
  reproduced the 2019 count directly (529 examples, 400 with prior
  appearances > 0) before the scored run.
* **#628 FT-aware accounting.** Full archive: 1,651,950 of 5,705,050 segment
  weights changed (28.96%); 776,193 zero-weight v1 segments all positive
  under FT-aware; 43,353.37 possession units of mass on formerly zero-weight
  segments. The local FT-aware build used here reproduced the changed count
  exactly (1,651,950). The scored run re-audits conservation on the loaded
  2018-2025 subset (per-possession weight sums, points totals, mixed and
  zero-exposure segments); subset percentages use the subset denominator
  and are not conflated with the full-archive 28.96%.
* **In-run validation target.** The post-selection Gold 2023-24 v1-training
  stress arm uses the same machinery as the #636 corrected rerun (past-only
  provider, frozen post-cutoff exclusion) and must land within 0.05 MSE of
  the #636 corrected combined value 14053.272; failure downgrades the
  verdict to diagnostic only (recorded in the evidence `step0` block).

## RESULTS

Sealed run (post-repair rerun, see Repair note): 486.8 s, peak RSS
4.25 GiB (2 threads; telemetry labelled non-reproducible in the evidence).
Evidence SHA-256
`85dd10e494e9384206f0888d49f48acaa0276efb4da13a47e05f61a8b9261647`;
export SHA-256 `7568ae85a633a149564d4121a3b339d3c6fac821906e57c7aa0fe0930e443657`
(221,450 rows). The module SHA-256 recorded in the evidence matches the
committed module byte-for-byte.

**STEP-0 validation.** The Gold 2023-24 v1-training stress arm reproduces
the #636 corrected combined MSE through this module's independent
dual-panel machinery: ours 14053.272218781638 vs #636 corrected
14053.272218 (Δ vs #548 v1 −0.232738, exactly the #636 Δ). The frozen #607
context head (fit through 2023-04-09) is confirmed inadmissible at both dev
origins in-run.

### Primary: FT-aware vs v1 training weights (fixed v1 scoring)

| Fold | n | v1 MSE | FT-aware MSE | ΔMSE [week 95% CI] | Δ level-free | Holm p |
| --- | ---: | ---: | ---: | --- | ---: | ---: |
| dev 2021-22 | 239,501 | 14012.605 | 14012.584 | −0.021 [−0.07, +0.03] | −0.014 | 0.953 |
| dev 2022-23 | 240,280 | 13942.883 | 13942.868 | −0.015 [−0.06, +0.03] | −0.012 | 0.953 |
| pooled | 479,781 | — | — | −0.018 [−0.05, +0.02] | — | 0.953 |

Whole-game intervals agree (upper bounds +0.03/+0.04). Mean errors are
identical to three decimals (−0.51/−0.85 pp100 in 2021-22/2022-23, both
arms); calibrated in-slice MSEs differ by ≤0.02. The pooled interval rules
out improvements larger than ~0.05 MSE points — roughly three orders of
magnitude below the 1% contract threshold (~140 points). **The FT-aware
training-weight change moves estimates by ~0.02 MSE points, statistically
and practically indistinguishable from zero.**

Prior-only and on-court-only arms are likewise unchanged (2021-22:
prior 14020.51 FT vs 14020.50 v1; on-court 14017.78 vs 14017.79;
2022-23 prior-only 13950.11 vs 13950.12). Only 12.6–12.8% of eval
possessions are mixed-segment, and ridge shrinkage absorbs the small
share reallocation on the rest.

Alternate scoring definition (reported separately, never deciding): scoring
the FT-aware-trained arm with FT-aware shares instead of fixed v1 shares
changes MSE by +0.026 (2021-22) and +0.100 (2022-23). No gain is taken from
the denominator change, per the stop rule.

### Conservation and stopped-clock audits (loaded 2018–2025 subset)

| Quantity | Value |
| --- | ---: |
| Segments / possessions | 2,473,101 / 1,993,348 |
| Weight changed vs v1 | 731,704 (29.59% of subset; full-archive published 28.96%) |
| Zero-weight segments: v1 → FT-aware | 364,276 → 0 |
| Zero-exposure-ms segments (all now positive FT) | 380,188 (371,935 in mixed possessions) |
| FT mass on formerly zero-weight segments | 19,311.34 possession units |
| Max per-possession weight-sum error (v1 / FT) | 2.2e-16 / 4.4e-16 |
| Mixed possessions | 257,996 (12.94%) |

Unit exposure sums to exactly one per possession under both weightings;
actual points (`y`) are the same array for both arms (per-season control
totals in the evidence `panel_seasons` block). Safety slices (ΔMSE
FT−v1, diagnostic): mixed −0.40/−0.19, zero-exposure-segment −0.56/−0.28
(the slices where exposure actually changes lean favourable but are tiny),
cold −0.12/+0.04, traded −0.14/+0.09, season-opening first-4-weeks
+0.04/+0.06. No slice approaches the 2% relative-harm gate.

### Part 2 (secondary, unadjusted; FT training, vs corrected short prior)

| Arm | ΔMSE [week CI] |
| --- | --- |
| 2022 expanded prior (2019+2020 labels) | +3.579 [+1.78, +5.37] — worse; **two-change diagnostic**: expanding the prior forces the residual start 2020→2021 (disjointness), mixing expanded labels with one fewer residual season |
| 2022 masked prior (pre-restart possessions only) | +1.161 [−0.08, +2.43] — worse point estimate; **two-change diagnostic**: the restart mask also removes all of 2020-21 (seasons_present=[2019]) and the residual start moves to 2021 |
| 2021 masked-short prior | +0.349 [+0.17, +0.54] — worse; **the clean one-change masked comparison** (same short prior, same 2020 residual start) |
| 2021 window-730 residuals | 0.000 [0, 0] — identical (window never binds: residual start 2020-12 is inside 730 d of every checkpoint) |
| 2022 window-730 residuals | −0.249 [−0.72, +0.15] — neutral |
| Static cadence (2021 / 2022) | +4.065 [+1.81, +6.14] / +2.823 [+1.11, +4.55] — worse (weekly updating earns its keep) |
| Frozen-exclusion sensitivity (2021 / 2022, retrospective diagnostic) | +0.687 [+0.14, +1.24] / +0.771 [+0.31, +1.23] — worse; including ft_pct/stl_per_36 (past-only primary) is better on point estimates |

Expanding older history, masking disrupted possessions, and changing
cadence/window one at a time do not beat the corrected short prior. The
730-day window is neutral on 2022 and vacuous on 2021 given the 2020
residual start.

### K0 opening surrogate (disjoint season-only target, v1 weights)

Δ total RMSE (FT − v1): −0.0014 [−0.0034, +0.0005] (2021-22, n=485) and
−0.0011 [−0.0037, +0.0014] (2022-23, n=460) — nil. Future-player subgroup is
real after the B1 repair: 77 (2021-22) and 64 (2022-23) cohort players first
appeared after opening day, received the declared fallback 0 in both arms,
and have subgroup ΔRMSE −0.0004 / −0.0003 (control/candidate total RMSE
1.661/1.660 and 1.856/1.856). Broader first-appearance-after-opening counts
(distinct players appearing in the eval season, any support): 558 and
494 (of 605 and 539 who appeared in season at all); they enter the export
only from their first appearance day. An
earlier draft incorrectly reported this subgroup as empty — those players
had leaked into the opening roster via fitted-target membership (B1,
repaired; see Repair note). Cold-start possessions in the possession
scoring are 1.2–1.6%.

### Post-selection stress (exposed Gold/Silver; not in verdict)

FT−v1 ΔMSE: Gold 2023-24 +0.026, Gold 2024-25 +0.005, Silver 2025-26
−0.061 — nil, consistent with dev. Context-matched ten-arm grading on
shared regular keys (210,323 / 208,154 / 210,318 scored; 1/1/0 y-mismatches
excluded): BIL context-matched MSE 14165.2/14366.3/14291.0 vs ten-arm
14151.5/14352.8/14277.7 (Δ ≈ +13.3…+13.6, ten-arm ahead), the same ordering
as #607. The ten-arm side is dev-tuned diagnostic per #637 and these
contrasts are unadjusted stress only.

**Verdict: FT-aware training weights are not supported; retain v1 weights.**
Both dev point estimates are negative (favouring FT-aware) but trivially
small with intervals covering zero and Holm p ≈ 0.95. Per the stop rule the
simplest clean baseline (v1 weights, #636 past-only fit) is preserved for
#642/#643, which should consume the dated export below. A negative result
is the outcome; no scoring-definition gain is claimed.

## Repair note (PR #655 review)

**B1 (future-roster leak, fixed).** Opening-day needed players for
2021/2022 were collected from each eval season's own fitted targets, so 250
pure-future players (151 on 2021-10-19, 99 on 2022-10-18) received
cold-prior opening ratings and export rows, and the K0 future subgroup was
empty by construction. Fix: fitted-target opening extras now apply only on
non-eval days (2019/2020 prior openings unchanged); eval-day rosters are
strictly prior-evidence universe ∪ appearing that day; pure-future players
get **no rating/export row** and the declared fallback 0 in K0; an in-runner
assert fails closed if any emitted rating is neither universe nor appearing.
Exact moves (run1 → run2): export 221,700 → **221,450 rows (−250)**;
K0 ΔRMSE −0.00141 → −0.00144 (2021-22) and −0.00103 → −0.00111 (2022-23)
with real future subgroups (77/64 players, Δ −0.0004/−0.0003); stress
Gold 2024-25 Δ +0.00489 → +0.00491 and Silver −0.06060 → −0.06084 (prior
examples at 2021/2022 openings lose gap-returner membership; Gold 2023-24
unchanged to 1e-12). **Primary ΔMSEs are unchanged** (−0.0206200210,
−0.0150893245, pooled −0.0178501828; Holm 0.9527) and STEP-0 Gold23
14053.272218781638 is bit-identical — scoring only ever used appearing
players, as the reviewer verified. New SHAs: evidence
`85dd10e4…1647` (run3), export `7568ae85…3657` (byte-identical run2→run3).
Micro-repair B2: the broader first-appearance count initially included
sentinel (never-appeared) players — 1,232/1,234 reported vs true 558/494
(independently derived from export appearances: 605/539 appeared in season).
Predicate fixed to `(first_day < sentinel) & (first_day > opening_ord)` with
a regression test; run3 confirms 558/494 and every other number unchanged.

**N1.** Part-2 confounds now labelled: only masked-short (+0.349) is a clean
one-change comparison; masked-2022 and expanded are two-change diagnostics
(residual-start moves), in both this doc and the evidence `config` block.

**N2.** #223 rolling offset strengthened disclosure: NOT built (no
score-state columns; not fabricated); #220 730-day baseline retained;
downstream must not assume a #223 offset is present.

**N3.** `grade_stress_ten_arm` now calls `require_context_admissible`
fail-closed per stress fold; `DualPanel.panel()` strictly accepts only
`"v1"`/`"ftaware"` (unknown names raise).

**N4.** Reproduction recipe explains `--skip-direct-check` (bypasses only
the optional box-log direct check; reconciliation rests on builder
EXCEPT-ALL proofs, hash pins, and in-run conservation asserts).

Regression tests: synthetic walk (mid-season first-appearance player gets
no opening-day roster entry), K0 fallback-0 subgroup, unknown-weight
rejection, B2 sentinel count — 20 tests total, plus the in-runner export assert.

## Fold buildability

Both dev folds were built (2021-22 and 2022-23, priors on 2019-20 labels
alone, residuals from 2020-21, no overlapping label windows), so the
primary F comparison is informative, not diagnostic-only on buildability
grounds. Two availability disclosures:

* **Expanded 2018 history is unavailable.** Skill history starts in
  2018-19, so all 530 players with 2018 target exposure have zero strictly
  earlier appearances at the 2018 opening (0 eligible prior-training rows).
  The expanded-history arm therefore adds eligible seasons only where they
  exist (2020 labels on the 2022 fold, tested above and worse).
* **Whole-season disrupted exclusion leaves no training data.** Excluding
  disrupted seasons {2019, 2020} from the short prior (2019) or the
  expanded pool (2019, 2020) leaves an empty pool (recorded in the
  evidence). The masked arm instead excludes restart possessions within
  2019-20 at possession level.

Dependent-comparison caveat: because the frozen #607 context head is
inadmissible at dev origins, any #642/#643 comparison that needs a
context-matched dev rating is diagnostic only on these folds; the export
below is the context-free matched rating (same context treatment as #548
for both weightings).

## Limitations

* Retrospective proxies throughout (`observed_date` = played date in the
  pins); dev folds are earlier-only but Gold/Silver stress is
  development-exposed. Nothing here is prospective evidence.
* One-season prior is noisy by design (2019-20 labels alone); the expanded
  and masked arms are secondary and unadjusted. Only masked-short is a clean
  one-change comparison; masked-2022 and expanded are two-change diagnostics
  (residual-start moves confound them).
* **#223 rolling offset NOT built** (no score-state columns in the panel;
  not fabricated). #220 730-day baseline retained. Downstream must not
  assume a #223 offset is present.
* K0 is a noisy zero-prior surrogate fit on the eval season itself (disjoint
  from training labels, shared with the possession scoring outcome at player
  level); it can reward shrinkage and never decides alone.
* The ten-arm fixture side is dev-tuned/diagnostic per #637 eligibility;
  stress grading is labelled post-selection and unadjusted.
* Diagonal ridge posterior approximation inherited from #548 for rating
  uncertainties (comparative, not calibrated posteriors).

## Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
# FT-aware v1.1 archive (builder refuses overwrite; ~seconds):
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.data.stint_split_ftaware \
  --source "$ROOT/data/processed/stint-split-v1-reviewed" \
  --data "$ROOT/data" \
  --output /private/tmp/bil641/stint-split-v1.1-ftaware --skip-direct-check
# Why --skip-direct-check: it bypasses only the builder's optional direct
# +/-/minutes-from-split check against pinned box logs (a 19-season walk over
# raw snapshots; output here records it as skipped). Reconciliation validity
# does not depend on it: the builder proves the v1 columns identical
# row-for-row (EXCEPT ALL both ways, per season) and hash-pins every file,
# and this module re-asserts the changed-weight count, per-possession unit
# sums and points totals in-run (STEP-0 block) before any scoring.
# Sealed #641 run (output dir must not exist; outside repo):
PYTHONPATH=src OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 \
"$ROOT/.venv/bin/python" -m bil.models.m12_impact_ftaware \
  --data-root "$ROOT/data" \
  --split-root "$ROOT/data/processed/stint-split-v1-reviewed" \
  --ftaware-root /private/tmp/bil641/stint-split-v1.1-ftaware \
  --fixture /private/tmp/bil570/reference-v1 \
  --output-dir /private/tmp/bil641/run3
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_impact_ftaware.py -q
```

Evidence JSON and `impact-ftaware-export-2026-12-13.csv` are written into
the output directory with exclusive-create; the evidence pins the export
SHA-256, module SHA-256, split-manifest hashes and per-arm results.
