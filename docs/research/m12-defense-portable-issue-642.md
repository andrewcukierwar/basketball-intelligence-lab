# Portable defensive impact separate from team scheme (#642)

**December 14, 2026 · Earlier-only dev-fold replay (2021-22 / 2022-23) · retrospective development evidence · no portable claim**

Module: `src/bil/evaluation/m12_defense_portable.py`
(version `m12-defense-portable-issue-642-v1`). Tests:
`tests/test_m12_defense_portable.py` (16 synthetic tests). Sealed evidence
(outside the repo, exclusive-create; post-repair rerun, see Repair note):
`/private/tmp/bil642/run-repair-final2/evidence.json`, SHA-256
`affbaa5d2b113c18bd9293364021ed2258e6dd6c339ee25f011c6eac6985f210`,
runtime ~48 s, peak RSS 2.05 GiB (2 threads). Module SHA-256 recorded in
the evidence matches the module at generation time
(`a037e365…c66`); sole delta since = one docstring line correction
("declared after pilot, before sealed run"), no code/number change
(verify via `git diff` on the module). (Superseded runs: pre-repair `/private/tmp/bil642/run-final2/evidence.json`
SHA `d62edc16…34`; first repair rerun `/private/tmp/bil642/run-repair-final/evidence.json`
SHA `4d4a7601…6c`, numbers identical — superseded only for module-byte formatting.)

**Verdict: no portable defense claim.** The opportunity correction does not
beat the corrected BIL defense in either anchor (pooled vs-BIL ΔMSE ≈ +0.12
in both), is indistinguishable from its within-stratum shuffle placebo,
is point-wise explained by the team-only arm into DARKO, fails the K0
overall gate by a wide margin (informative 2022, supported-only, vs the
box prior: ΔRMSE +0.194, upper bound +0.276), and shows
no post-trade transfer benefit. Retain the box-prior/BIL defense. The
team-only arm also does not establish a supported team signal here
(calibrated CIs span zero in both anchors; its K0 delta is also positive),
so nothing is routed anywhere as supported.

## STEP 0 (before building)

* Issue #642, the roadmap decision rules, #549, #641 and #637 eligibility
  were read first. #549 was rerun end-to-end (cached #548 ratings) at
  `/private/tmp/bil642-step0/evidence549.json` (SHA-256 `2fef593d…581fd`,
  11.0 s). Against the sealed #549 evidence (`31819df7…598a2`) there are
  **zero numeric differences >1e-6** excluding runtime/peak/module-sha
  telemetry, and the base-arm sanity gaps are exactly 0.0 (the #549 code
  asserts ≤1e-4). Pooled level-free (#549 published → reproduced):
  DARKO+BIL +1.62 [+0.79,+2.47] → **+1.6182 [+0.789,+2.471]**;
  EPM+BIL +2.50 [+1.74,+3.28] → **+2.4984 [+1.739,+3.281]**;
  DARKO+xPM −2.24 → −2.2364, DARKO+ARC −2.22 → −2.2189,
  EPM+xPM −1.36 → −1.3572, EPM+ARC −1.08 → −1.0758 (n=619,239 / 619,186).
  #549 lost both matched BIL swaps; that is the baseline to beat.
* #637 eligibility: publisher parents on these folds are dev-tuned /
  `diagnostic_only`; the frozen #607 context head (fit through
  2023-04-09) is inadmissible at dev origins, so dev scoring is
  context-free matched as in #548/#641 and any context-matched dev
  comparison is diagnostic only. The **#223 rolling offset is NOT built**
  and is absent from the #641 export; nothing here assumes it.
* #641 input pinned: dated export `impact-ftaware-export-2026-12-13.csv`,
  221,450 rows, SHA-256 `7568ae85…3657` (verified at load; rows/net/
  `residual_fit_through < origin` fail-closed). #641 retained v1 training
  weights (FT-aware delta nil, ~0.02 MSE); the export arm itself is
  FT-aware-trained, so the consumed BIL defense differs from a v1-trained
  rating only at that nil magnitude. #641-owned files were imported/
  consumed only, never edited (verified by diff against origin/main).

## Design (declared in the module after pilot, before the sealed run)

* **Channels.** Trailing-365-day strictly-earlier defender-game rates,
  hierarchically pooled (player shrunk toward team-season, team toward
  league; exposure gates; team-level opponent adjustment for rim channels
  from shooting-team shot-chart rates): rim frequency faced, rim
  conversion faced conditional on attempts (shot charts, lineup-decoded:
  each of the five on-court defenders is credited with the shot faced —
  no matched-defender rim split exists in the pinned builds), forced
  turnovers and fouls committed (matchup build), defensive rebound
  chances (box DREB/36). Supported steals (≥360 trailing minutes; cold
  players zeroed, uncertainty withheld) are a separate ablation arm.
  Free-throw means stay on offense and never enter the defense
  correction. Lagged #486 two-point frequency/conversion enter **last**
  as a separate arm (dated coverage: zero deviation where no trailing
  denominator exists).
* **Beta.** Possession-level ridge on BIL-basis residuals over strictly
  earlier weeks (expanding pool, weekly refits, unpenalised intercept,
  frozen relative α=0.01, zero fallback until ≥8 pool weeks and ≥5,000
  pool possessions — all fits <2023-07-01, fail-closed). Player-deviation
  and team-deviation blocks are fit separately (portable vs team-only
  arms). Prior-panel standalone player-level fits against K0 levels are
  recorded as diagnostic only: adding a standalone level predictor to
  the box rating would double-count the box prior (verified in pilot:
  that variant worsened K0 by +0.06 and was removed from the arms).
* **Swaps.** DARKO then EPM v2 offense + common prior-season intercept
  fixed; defense swapped only: base / ARC / xPM / corrected BIL /
  portable / portable+steals / team-only / portable+#486 / shuffle
  placebo (defender corrections permuted within team × MPG-band ×
  exposure-tercile, seed per week). Donors recentered on expanding
  strictly-earlier defender appearances (snapshot-mean fallback in week
  1 only). Weekly team assignments use the team known at origin (latest
  export origin strictly before the Monday, else last strictly-earlier
  channel team — no later same-week export days). Primary metric
  declared after pilot, before the sealed run: **calibrated future
  possession MSE** (per-arm intercept from strictly earlier weeks; a
  pilot-informed choice of this study — the level-free view is the
  #549 deciding convention, not the calibrated view), with raw level
  MSE (common prior-season intercept) and level-free var-MSE reported.
  Raw level never decides alone: in pilot smokes it was dominated by
  snapshot-universe centering (BIL-into-DARKO level +9.0 while
  level-free −0.4). Holm family: portable-vs-base calibrated p over
  {DARKO,EPM}×{2021,2022,pooled} (6 tests), explicitly excluding pilot
  variants and all secondary arms/slices/variants (nothing rejects;
  smallest raw p = 0.055). A general claim requires paired benefit in
  **both** anchors (calibrated + level-free pooled CIs <0, Holm
  reject), shuffle and team-only falsification passed, trade-transfer
  evidence, and the K0 gates.
* **K0.** Opening-day defense RMSE vs the **box anchor = box prior**
  (`prior_def_per100` at opening; corrected BIL `def_per100` is a
  supplementary anchor, relabelled everywhere), disjoint season-only
  zero-prior target (#641 `k0_targets_dual`, v1 weights, ≥250 def
  possessions), player-cluster bootstrap (10,000, seed 535; all-folds
  pooling clusters by player across folds), precision (SE/support)
  reported before gates: overall 95% upper bound <0 **and**
  below-15-MPG upper bound ≤+0.05 (MPG grouping is retrospective
  realized eval-season MPG, not forecast-time). Primary K0 panel =
  **supported-only** (opening row exists with
  `fallback_status == supported`); full panel incl. fallback players
  (missing-row players get the declared fallback 0 for anchors and
  candidate, counted; no silent fills) is retained separately.
  The 2021 fold is **inconclusive** for the portable gate (opening
  beta = 0 fallback, no earlier BIL-basis pool) and is excluded from
  pooled K0 gates; all-folds pooled K0 figures are labelled
  diluted-by-inconclusive-fold.
* **Gold/Silver stress** is the #549 BIL replay imported unchanged
  (2023–25, frozen #607 head): pooled level-free DARKO+BIL +1.6182,
  EPM+BIL +2.4984, xPM/ARC negative in both anchors — identical to
  STEP 0. Excluded from the verdict and Holm family. The portable /
  correction arms were **never stress-run** (no candidate survived the
  dev verdict to stress); no stress claim is made for them.

Protocol deviations from the pilot stage (disclosed): two 500-draw pilot
smokes on the same dev folds preceded the sealed run and motivated (a)
the ≥8-pool-week beta guard (a 1-week pool produced an l2≈1.6 beta that
degraded 2021-22 by ~+3.5 MSE) and (b) the calibrated primary above.
The sealed run is therefore retrospective dev evidence on
previously-inspected folds, not an untouched confirmatory test.

## Results

Dev panel: 418,731 regular possessions (2021: 208,789; 2022: 209,942),
25 Monday weeks per fold, BIL present for all five defenders on 100% of
possessions (export universe ∪ appearing). **Supported-only** (all five
defenders `fallback_status == supported`): 204,505 (2021) / 207,118
(2022) possessions; **full panel** incl. fallbacks: all 418,731 paired
keys. Slot-status counts per fold are in the evidence `coverage` block
(2021: supported 1,038,721, cold_no_prior_appearance 1,917,
no_residual_exposure 3,307 defender-slots). Supported-only and full
results are retained separately throughout; they do not coincide.

### Primary: calibrated possession MSE (candidate − base anchor)

**Pooled** (week-cluster 95% CI; Holm over the declared 6-test family):

| Arm | DARKO anchor | EPM v2 anchor |
| --- | ---: | ---: |
| BIL (corrected) | −0.405 [−1.30, +0.50] | +0.608 [−0.11, +1.33] |
| **Portable (primary)** | **−0.269 [−1.16, +0.62]**, p=0.280, Holm 1.0 | **+0.728 [−0.06, +1.52]**, p=0.965, Holm 1.0 |
| Portable + steals | −0.291 [−1.23, +0.66] | +0.692 [−0.11, +1.51] |
| Team-only | −0.384 [−1.49, +0.75] | +0.596 [−0.28, +1.47] |
| Portable + lagged #486 two-point | −0.769 [−1.83, +0.31] | +0.252 [−0.68, +1.20] |
| ARC defense | +0.938 [−0.38, +2.29] | +2.278 [+1.12, +3.44] |
| xPM defense | −0.584 [−1.90, +0.78] | +0.404 [−0.89, +1.74] |

Calibrated level-free disclosure (required reading with the table):
the portable arm's **calibrated** level-free delta is **+0.460
[−0.44,+1.37] into DARKO** and +0.466 [−0.29,+1.23] into EPM — so the
small negative calibrated DARKO point estimate (−0.269) is entirely a
mean-error (level) effect with no player-varying signal. The #549
deciding view (level-free) is positive in both anchors.

Per fold, portable calibrated: 2021 DARKO +0.438 [−0.79,+1.66],
2021 EPM +1.415 [+0.34,+2.52]; 2022 DARKO −0.978 [−2.13,+0.21],
2022 EPM +0.039 [−0.96,+1.15]. No fold/anchor cell is significantly
negative; Holm rejects nothing. The requirement of a paired benefit in
**both** anchors fails on point estimates alone (EPM pooled is positive).

**Level view (reported, never deciding):** pooled portable level ΔMSE
DARKO +9.110 [+7.34,+10.89] (level-free −0.271 [−1.37,+0.83]),
EPM +2.399 [+1.29,+3.53] (level-free +0.679 [−0.15,+1.50]); game-cluster
sensitivity agrees (DARKO +9.110 [+7.71,+10.48]). The level gap vs the
level-free view is the centering-convention artifact noted above;
BIL itself shows the same pattern (DARKO level +8.984, level-free −0.405).

**Incremental contrasts (pooled, level):** portable − BIL = +0.126
[−0.18,+0.46] (DARKO) and +0.114 [−0.18,+0.44] (EPM) — the opportunity
correction adds nothing over corrected BIL in either anchor.
Portable − shuffle = −0.050 [−0.29,+0.19] / −0.070 [−0.32,+0.18]:
indistinguishable from the within-stratum placebo (point level-free
shuffle rule passes only marginally: portable var −0.269 vs shuffle
−0.175 DARKO; +0.682 vs +0.774 EPM). Portable − team-only = −0.068 /
+0.038 (CIs span zero); team-only level-free into DARKO (−0.382) is
point-wise better than portable (−0.269), so the team-only falsification
triggers. Steal ablation is nil (−0.291 vs −0.269; +0.692 vs +0.728).
The lagged #486 arm has the best DARKO point estimate (−0.769 calibrated)
but spans zero, is positive into EPM, and is a secondary unadjusted arm
tested last by design — no claim.

### K0 opening (defense RMSE vs the box prior; player-clustered)

Primary anchor is the **box prior** (`prior_def_per100`); corrected BIL
(`def_per100`) is supplementary. Primary panel is **supported-only**;
2021 is inconclusive (beta=0 fallback) and excluded from gates.
Precision first — informative 2022-23, supported-only (n=395; opening
status counts: supported 395, cold_no_prior_appearance 1, missing_row
64 declared-fallback-0): portable ΔRMSE **+0.194 [+0.111,+0.276]**,
SE 0.042 — the overall gate (upper bound <0) fails decisively.
Below 15 MPG (retrospective realized MPG grouping): n=96 supported
players (<100 → support inadequate on precision grounds alone) with
Δ +0.192 [+0.084,+0.305], SE 0.057 — the ≤+0.05 gate also fails on the
bound itself. The full-panel informative figure (n=460) is likewise
positive: overall +0.172 [+0.098,+0.244], below-15 +0.155
[+0.065,+0.250] (n=128) — also fails ≤+0.05. (The pre-repair
"+0.0450 passes alone" pooled figure mixed 120 identically-zero
2021 rows against a mislabelled BIL anchor and is withdrawn.)
Supplementary vs-BIL (supported, 2022): portable +0.089
[+0.063,+0.115]; corrected BIL itself vs the box prior is +0.105
[+0.033,+0.176] (box prior RMSE 0.939 vs BIL 1.044, supported panel) —
the residual component does not help the opening target either.
2021 fold (inconclusive, supported n=404): portable ≡ corrected BIL
by construction (beta=0), Δ vs box prior +0.085 (the BIL-vs-prior gap);
all-folds pooled supported (player-clustered across folds, 476
clusters): +0.140 [+0.091,+0.187] — labelled diluted-by-inconclusive-fold.
Within-team ordering (supported panel, 2022): box prior 0.129, BIL
0.269, portable 0.258 — the correction also degrades within-team
ranking vs BIL. K0 alone can reward shrinkage; here it actively
rejects the correction under either anchor.

### Falsification slices (pooled portable − BIL, level ΔMSE)

* Shuffle placebo: see above — no separable signal (CIs include 0).
* Team-only explains the DARKO point gain; no team signal is itself
  supported (both calibrated CIs span 0; team-only K0 positive).
* Post-trade (any defender changed team within trailing 365 d;
  n=311,862): portable − BIL +0.137 (DARKO) / +0.126 (EPM) — worse,
  so transfer evidence fails.
* Scheme-changed teams (top-tercile team-deviation shift proxy;
  n=141,594): +0.264 / +0.278 — worse.
* Opening first-4-weeks (n=72,128): −0.201 / −0.060 point estimates
  (level-free +0.209 / +0.260 — sign disagreement, no claim). Note the
  ≥8-pool-week beta guard: in 2021 all correction arms are exactly BIL
  for the first 8 of 25 weeks, so the 2021 opening slice
  portable-vs-BIL delta is identically 0.0 by construction.
* Cold slice (per-possession: any of the 5 defenders not supported):
  2021 n=4,284, 2022 n=2,824 (pre-repair per-day flag incorrectly
  counted 89,160 / 68,086 — fixed and recomputed). Low-exposure and
  cold slices per fold are in the evidence; supported-only (above)
  and full panels are reported separately throughout.

Beta stability is poor across folds (e.g. rim-frequency coefficient
−0.02…−0.11 in 2021-22 weekly fits vs +0.072 at the 2022-23 opening;
turnover −0.26 at the 2022 opening vs ≈0 through most of 2021-22),
consistent with a weak/non-portable channel signal rather than a
stable player trait.

## Limitations

* Retrospective date proxies throughout; dev folds were previously
  inspected (and pilot smokes informed two protocol guards, disclosed
  above). Nothing here is prospective evidence.
* Rim attribution credits all five on-court defenders with each shot
  faced; no matched-defender rim split exists in the pinned builds.
  Opponent adjustment is team-level for rim channels only.
* DREB/steal rates are trailing-365 box per-36 rates, not the #641
  past-only skill-provider features at every origin.
* 2021-22 K0 portable evidence is inconclusive by construction
  (beta=0 fallback: candidate ≡ corrected BIL at the 2021 opening);
  pooled K0 gates therefore use the informative 2022 fold only, with
  all-folds figures labelled diluted-by-inconclusive-fold.
* Traded/scheme slices use declared proxies (see evidence).
* Context-matched dev comparisons are diagnostic only (#607 head
  inadmissible at dev origins; #223 offset absent, not fabricated).
* Gold/Silver stress is development-exposed and excluded from verdicts.

## Repair note (PR #657 review, B1/B2 + non-blocking)

**B1 (K0 anchor).** The pre-repair K0 anchor was the corrected BIL
opening rating (`def_per100`), mislabelled "box anchor". Fixed:
`prior_def_per100` is now required at export load; the primary K0
anchor is the box prior, vs-BIL is supplementary and relabelled; the
2021 fold is marked inconclusive and excluded from pooled K0 gates
(2022 informative only); "passes alone" wording withdrawn (2022
below-15 supported UB +0.305 with n=96 inadequate; full-panel
informative UB +0.250 also fails ≤+0.05). New primary K0 numbers are
in the K0 section above (informative supported Δ +0.194
[+0.111,+0.276], SE 0.042, n=395).

**B2 (supported/full splits).** Possession supported-only is now
all-five-defenders `fallback_status == supported` (204,505 / 207,118
possessions per fold; full panel retained incl. fallbacks with
slot-status counts). The pre-repair claim "supported-only coincides
with the full panel" was false and is removed. K0 supported-only
excludes cohort players without a supported opening row (2021:
supported 404, cold 4, missing_row 77; 2022: 395 / 1 / 64); the full
panel keeps them with the declared fallback 0 explicitly counted (no
silent fills, no correction added for missing-row players).

**Non-blocking dispositions.** Cold slice fixed to per-possession
(2021 possessions 89,160 → 4,284; 2022 68,086 → 2,824).
"Predeclared" → "declared after pilot, before sealed run" everywhere;
calibrated-view attribution corrected (#549 decided level-free).
Calibrated level-free DARKO +0.460 [−0.44,+1.37] disclosed with the
headline table. ≥8-week guard disclosed (2021 opening slice
portable-vs-BIL identically 0). Pooled K0 clusters by player across
folds (476 clusters all-folds supported; numbers labelled diluted).
Realized-MPG grouping labelled retrospective. Weekly team assignments
fixed to known-at-origin (latest export origin strictly before the
Monday); possession point estimates moved ≤0.007 for non-shuffle arms
(exception: portable-vs-team-only level-free +0.0064 DARKO / +0.0070 EPM)
and +0.06/+0.07 MSE for the shuffle arm (strata permutation changed).
Holm scope explicitly excludes pilot variants and secondary arms.
Stress stated as #549 BIL replay only (portable arms never stress-run).

**Moved numbers (pre-repair sealed → this rerun).** STEP-0/stress:
identical exact. Possession level/calibrated point estimates:
unchanged ≤0.007 (exception: portable-vs-team-only level-free +0.0064
DARKO / +0.0070 EPM) except shuffle arm (+0.063 DARKO / +0.073 EPM level
ΔMSE; var +0.077/+0.080). Cold slice n and supported-only n as above.
K0: recomputed under the box-prior anchor (see K0 section); verdict
unchanged (no claim) under every view.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
# STEP-0 #549 replay (expects the cached #548 ratings CSV):
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.models.m12_defense_swaps \
  --data "$ROOT/data" \
  --bil-ratings /private/var/folders/3v/1hxvmw1s3_sdqzk17lv2bmgc0000gn/T/opencode/m12548/ratings.csv \
  --output /private/tmp/bil642-step0/evidence549.json
# Sealed #642 run (output must not exist; outside the repo):
PYTHONPATH=src OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 \
"$ROOT/.venv/bin/python" -m bil.evaluation.m12_defense_portable \
  --data-root "$ROOT/data" \
  --export /private/tmp/bil641/run3/impact-ftaware-export-2026-12-13.csv \
  --ftaware-root /private/tmp/bil641/stint-split-v1.1-ftaware \
  --stress-bil-ratings /private/var/folders/3v/1hxvmw1s3_sdqzk17lv2bmgc0000gn/T/opencode/m12548/ratings.csv \
  --output /private/tmp/bil642/run-repair-final2/evidence.json
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_defense_portable.py -q
```

Evidence SHA-256 `affbaa5d…210` (above), 10,000 week draws seed 535
(game sensitivity pooled), module SHA recorded in the JSON. No new
#486 holdout designation, enrollment, deployment, scraping, or frozen
artifact change was made.
