# Portable defensive impact separate from team scheme (#642)

**December 14, 2026 · Earlier-only dev-fold replay (2021-22 / 2022-23) · retrospective development evidence · no portable claim**

Module: `src/bil/evaluation/m12_defense_portable.py`
(version `m12-defense-portable-issue-642-v1`). Tests:
`tests/test_m12_defense_portable.py` (13 synthetic tests). Sealed evidence
(outside the repo, exclusive-create):
`/private/tmp/bil642/run-final2/evidence.json`, SHA-256
`d62edc165a8737bf9101547746b9797c10755c10c234172d377c9d889f04fba4`,
runtime ~46 s, peak RSS 2.05 GiB (2 threads). Module SHA-256 recorded in
the evidence matches the committed module byte-for-byte
(`ea21081b…a5ea4`).

**Verdict: no portable defense claim.** The opportunity correction does not
beat the corrected BIL defense in either anchor (pooled vs-BIL ΔMSE ≈ +0.12
in both), is indistinguishable from its within-stratum shuffle placebo,
is point-wise explained by the team-only arm into DARKO, fails the K0
overall gate by a wide margin (+0.039 RMSE, upper bound +0.051), and shows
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

## Design (predeclared in the module before the sealed run)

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
  1 only). Primary metric predeclared: **calibrated future possession
  MSE** (per-arm intercept from strictly earlier weeks; the #549
  convention made dated), with raw level MSE (common prior-season
  intercept) and level-free var-MSE reported. Raw level never decides
  alone: in pilot smokes it was dominated by snapshot-universe
  centering (BIL-into-DARKO level +9.0 while level-free −0.4). Holm
  family: portable-vs-base calibrated p over {DARKO,EPM}×{2021,2022,
  pooled} (6 tests). A general claim requires paired benefit in **both**
  anchors (calibrated + level-free pooled CIs <0, Holm reject), shuffle
  and team-only falsification passed, trade-transfer evidence, and the
  K0 gates.
* **K0.** Opening-day defense RMSE vs the box anchor (export opening
  def), disjoint season-only zero-prior target (#641 `k0_targets_dual`,
  v1 weights, ≥250 def possessions), player-cluster bootstrap (10,000,
  seed 535), precision (SE/support) reported before gates: overall
  95% upper bound <0 **and** below-15-MPG upper bound ≤+0.05.
  Supported-only and full-fallback panels are retained separately
  (here the export covers every appearing defender, so supported-only
  coincides with the full panel — disclosed, n below).
* **Gold/Silver stress** is the #549 replay imported unchanged
  (2023–25, frozen #607 head): pooled level-free DARKO+BIL +1.6182,
  EPM+BIL +2.4984, xPM/ARC negative in both anchors — identical to
  STEP 0. Excluded from the verdict and Holm family.

Protocol deviations from the pilot stage (disclosed): two 500-draw pilot
smokes on the same dev folds preceded the sealed run and motivated (a)
the ≥8-pool-week beta guard (a 1-week pool produced an l2≈1.6 beta that
degraded 2021-22 by ~+3.5 MSE) and (b) the calibrated primary above.
The sealed run is therefore retrospective dev evidence on
previously-inspected folds, not an untouched confirmatory test.

## Results

Dev panel: 418,731 regular possessions (2021: 208,789; 2022: 209,942),
25 Monday weeks per fold, BIL present for all five defenders on 100% of
possessions (export universe ∪ appearing), so supported-only = full
panel identically. Paired keys include fallbacks throughout.

### Primary: calibrated possession MSE (candidate − base anchor)

**Pooled** (week-cluster 95% CI; Holm over the declared 6-test family):

| Arm | DARKO anchor | EPM v2 anchor |
| --- | ---: | ---: |
| BIL (corrected) | −0.405 [−1.30, +0.50] | +0.608 [−0.11, +1.33] |
| **Portable (primary)** | **−0.272 [−1.16, +0.62]**, p=0.278, Holm 1.0 | **+0.725 [−0.06, +1.52]**, p=0.964, Holm 1.0 |
| Portable + steals | −0.294 [−1.23, +0.66] | +0.688 [−0.12, +1.51] |
| Team-only | −0.381 [−1.48, +0.75] | +0.600 [−0.27, +1.47] |
| Portable + lagged #486 two-point | −0.769 [−1.83, +0.31] | +0.252 [−0.68, +1.20] |
| ARC defense | +0.938 [−0.38, +2.29] | +2.278 [+1.12, +3.44] |
| xPM defense | −0.584 [−1.90, +0.78] | +0.404 [−0.89, +1.74] |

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
Portable − shuffle = +0.012 [−0.24,+0.26] / +0.002 [−0.25,+0.25]:
indistinguishable from the within-stratum placebo (point level-free
shuffle rule passes only marginally: portable var −0.271 vs shuffle
−0.252 DARKO; +0.679 vs +0.694 EPM). Portable − team-only = −0.069 /
+0.034 (CIs span zero); team-only level-free into DARKO (−0.378) is
point-wise better than portable (−0.271), so the team-only falsification
triggers. Steal ablation is nil (−0.294 vs −0.272; +0.688 vs +0.725).
The lagged #486 arm has the best DARKO point estimate (−0.769 calibrated)
but spans zero, is positive into EPM, and is a secondary unadjusted arm
tested last by design — no claim.

### K0 opening (defense RMSE, candidate − box anchor; player-clustered)

Precision first: pooled portable Δ **+0.0388 [+0.0267,+0.0512]**,
SE 0.0063, n=945 players — the overall gate (upper bound <0) fails by
~8 SE. Below 15 MPG: +0.0219 [−0.0005,+0.0450], SE 0.0116, n=248 — this
subgroup gate alone passes (≤+0.05) but cannot rescue the overall fail.
Per fold: 2021-22 Δ is exactly 0.0000 (n=485; opening beta is the
declared zero fallback — no earlier BIL-basis pool exists for that fold,
so opening evidence for 2021 is inadequate by construction);
2022-23 Δ **+0.0786 [+0.0548,+0.1022]**, SE 0.0121, n=460 (box RMSE
1.0133 → candidate 1.0919), below-15 +0.0361 [−0.0015,+0.0763] (n=128).
Team-only K0 is also worse than box (+0.0248 pooled [+0.0132,+0.0363]);
steal and #486 variants are worse still (+0.0464 / +0.0588 pooled).
Within-team ordering (weighted mean Spearman vs K0 target): 2022 box
0.271 vs portable 0.255 — the correction degrades within-team ranking.
K0 alone can reward shrinkage; here it actively rejects the correction.

### Falsification slices (pooled portable − BIL, level ΔMSE)

* Shuffle placebo: see above — no separable signal (CIs include 0).
* Team-only explains the DARKO point gain; no team signal is itself
  supported (both calibrated CIs span 0; team-only K0 positive).
* Post-trade (any defender changed team within trailing 365 d;
  n=311,862): portable − BIL +0.137 (DARKO) / +0.126 (EPM) — worse,
  so transfer evidence fails.
* Scheme-changed teams (top-tercile team-deviation shift proxy;
  n=141,594): +0.264 / +0.278 — worse.
* Opening first-4-weeks (n=72,128): −0.194 / −0.055 point estimates
  (level-free +0.210 / +0.260 — sign disagreement, no claim).
* Low-exposure/cold slices are in the evidence per fold; supported-only
  equals the full panel here (100% BIL presence), reported separately
  as required.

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
* 2021-22 K0 is identically the box anchor (no earlier BIL-basis pool);
  pooled K0 therefore mixes a null fold with a significantly worse
  2022-23 fold.
* Traded/scheme slices use declared proxies (see evidence).
* Context-matched dev comparisons are diagnostic only (#607 head
  inadmissible at dev origins; #223 offset absent, not fabricated).
* Gold/Silver stress is development-exposed and excluded from verdicts.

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
  --output /private/tmp/bil642/run-final2/evidence.json
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_defense_portable.py -q
```

Evidence SHA-256 `d62edc16…34` (above), 10,000 week draws seed 535
(game sensitivity pooled), module SHA recorded in the JSON. No new
#486 holdout designation, enrollment, deployment, scraping, or frozen
artifact change was made.
