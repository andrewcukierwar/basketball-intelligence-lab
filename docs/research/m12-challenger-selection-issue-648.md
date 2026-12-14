# Select one integrated challenger or retain the incumbent (#648, step M)

**December 14, 2026 · Earlier-only development selection (2021-22/2022-23) ·
exposed Gold/Silver post-selection stress only · no prospective claim**

Module: `src/bil/evaluation/m12_challenger_selection.py`
(`bil.evaluation.m12_challenger_selection`, version
`m12-challenger-selection-issue-648-v1`). Tests:
`tests/test_m12_challenger_selection_648.py` (24 synthetic tests).
Freeze manifest (committed before exposed scoring):
`docs/research/m12-challenger-selection-issue-648-manifest.json`, file
SHA-256 `ce759378…425ff`, content SHA-256 `3cadb869…64c7`, frozen commit
`a981b3f59f567c654bf31f0b56737724d00a57f9` (`frozen_at_utc`
2026-12-14T08:19:43Z). Sealed evidence (outside the repo,
exclusive-create): `/private/tmp/bil648-final/evidence.json`, SHA-256
`c75a4698…737d`, runtime 0.80 s, peak RSS 437.8 MiB; module SHA-256
`f7311966…950` recorded inside matches the committed module. Predecessor
modules (#637 panels, #639 margin gate, #536 fixture reader) are imported,
never edited; #639/#640/#641/#642/#643/#644-owned files are untouched.

**Verdict: no candidate. Retain the ten-arm incumbent.**
No block earns a dev-fold margin gain under the roadmap hierarchy, so no
combination is formed (a combination of null/harmful blocks is never
fabricated). `b2b_control` remains the retained development comparator.
Advancement stops at selection; the exposed historical veto is therefore
reported as a control audit with a NONE-candidate statement, and the
matched-minutes ten-arm control is withheld (no eligible vintage).

## STEP 0 — prerequisite conclusions reproduced from sealed evidence

Dev inputs are SHA-256-pinned sealed JSONs verified at load (drift fails
closed): #637 `de9d00e5…`, #639 `8544fb99…`, #642 `affbaa5d…`,
#643 `c9a3528b…`, #644 `1e4c60d4…`, #640 context `6b1114e1…`. Pooled deltas
below are extracted from the stored scores/contrasts and cross-checked in
the runner (STEP-0 checks all pass, fail-closed).

| Prerequisite | Reproduced dev conclusion (exact) |
|---|---|
| #637 controls (both origins) | prior_only_team pooled RMSE 13.62244126305484 (2021 14.242309329732066; 2022 12.972988741496124); b2b_control pooled 13.564513568802507 (2021 14.182599778735309; 2022 12.916885082428806); b2b−prior pooled −0.05792769425233324; max \|#637−#639 fresh\| = 0.0 |
| #639 D (retain b2b; no candidate passes) | Best eligible stack_simplex_elig pooled Δ vs b2b **−0.015887607675958648**, week CI [−0.10646572247431085, +0.07342710599921166], Holm p = 1.0; 2022 fold Δ vs b2b −0.0006885015193418553 (≈tie). All 10 primary candidates fail the imported margin gate (recomputed verdicts equal sealed verdicts). Team-form states harmful: +0.3127403164363347 (on b2b), +0.42208266153950724 (on ridge stack) |
| #642 G (no portable claim) | Portable pooled calibrated ΔMSE vs base: DARKO −0.2693561780105148 [−1.1575, +0.6198], EPM +0.7282175568437829 [−0.0574, +1.5229]; calibrated level-free +0.4596397524576674 / +0.46610932443587627 (both positive); portable−BIL level +0.12666191635192509 / +0.11604366981286629; K0 informative 2022 supported ΔRMSE +0.19398122043592214 [+0.11137232434745284, +0.2758723137607186] (n=395), below-15 +0.1918875767934869 (n=96) |
| #643 H (retain none) | Pooled ΔMSE vs none, all harmful: target_augmentation +13.146388286365035, feature_input +2.2838197991940787, centered_lineup_prior +3.9415048163565802, oof_action_residual +19.88178035771261 (Holm adj p 0.0008 each — harm rejections). Parent ARC settings are exposed-parent settings (tuned on the dev seasons); own fits strictly pre-origin — disclosure carried in evidence |
| #644 I (candidate worse; pure39 strongest; live withheld) | role_similarity_headroom pooled ΔMAE vs pure39 **+0.5367451526839363** [+0.344335904832244, +0.7770908204391321] (folds +0.5596/+0.5139); pooled MAE 7.845477105536858 vs pure39 7.308731952852922; downstream candidate−pure39 pooled margin RMSE +0.031673953147439704, win log loss +0.001742503209448576; verdict `withheld` (verified-label support 0) |
| #640 E (context only) | logistic_roles pooled turnover-rate ΔMAE −0.001117032258206515 [−0.0013774869400777412, −0.0008526455574278713] vs #555 candidate; downstream #556 margin Δ −0.19625843112549823 (diagnostic). **Not in selection**: E-transfer is a separate later cycle |

## Selection (pooled margin RMSE, two verified dev origins)

Same earlier-only controls on both origins (`prior_only_team`,
`b2b_control`). Earned = eligible margin vintage + negative fold deltas vs
**both** controls in **both** folds + pooled week-CI upper < 0 vs both +
pooled Holm rejection vs both + slice harm ≤ 2% + coverage ≥ 95% + weeks
≥ 20 (roadmap rule 2 via the imported #639 `evaluate_margin_gate`).
Ranking among earned: pooled RMSE → complexity → cost.

| Block | Dev pooled evidence vs matched control | Earned? |
|---|---|---|
| D alone (#639 eligible stacks on pipm/bpm) | Best point Δ −0.0159 vs b2b but CI spans 0, Holm 1.0, 2022 ≈ tie; all 10 primary fail the gate | **No** — D contributes nothing; retain b2b_control itself |
| D team-form / corrections (#639) | Team-form +0.313/+0.422, raw team_daily +0.871, corrections +0.019…+0.042 pooled vs b2b (fold sign flips) | No (harmful/null) |
| G defense portable (#642) | No portable claim; EPM anchor positive; level-free positive both anchors; K0 gate fails; post-trade portable−BIL +0.137 (DARKO) / +0.127 (EPM) | No — and no margin-RMSE vintage exists to combine |
| H ARC placements (#643) | All four placements harmful on both folds (pooled ΔMSE +2.28…+19.88) | No — retain `none`; no margin vintage |
| I availability candidate (#644) | Worse on primary MAE both folds; downstream margin/log-loss worsen; verified support 0, live withheld | No — pure39 (already the #639 panel minutes) retained; no margin vintage for the candidate |
| E turnover (#640) | Gate winner on turnover rate (context above) | Excluded by design — separate later cycle, recorded only |

Diagnostic stacks (DARKO+EPM, all-ten on dev-tuned parents) are reported
in the evidence as rejected variants (11 diagnostics + 10 primary = 21
rejected variants listed) and excluded from selection and Holm.
**Combination: none.** Earned blocks = ∅, so leave-one-out is vacuous.
No earlier vintages were rebuilt for G/H/I because their native metrics
(possession MSE, minutes MAE) have no margin-RMSE vintage on the #637
panel; converting them arithmetically would fabricate a challenger. Those
blocks are excluded/withheld and recorded, per the acceptance rule.

## Freeze-then-score order proof

Manifest content hash `3cadb869…64c7` was committed in `a981b3f` before any
exposed scoring. The sealed run verifies the committed manifest (content
hash, candidate identity = recomputed dev selection, `frozen_at_utc` ≤ run
start) **before** invoking the exposed scorer
(`verified_before_exposed_scoring_at_utc` 08:19:47Z > frozen 08:19:43Z);
the scorer receives only the verified hash. A tampered or reselected
manifest fails closed with zero scorer calls (synthetic-tested).
Candidate in manifest: `null`.

## Exposed stress (post-selection only; original ten-arm control audit)

Fixture `#536` `ensemble_all_projected`, regular season; pinned MSEs
recomputed exactly (Gold pooled 194.1689624726805, Silver 207.76355697521564).

| Panel | n expected/scored | Coverage | Weeks (Mon–Sun ET) | RMSE | MAE | Bias (act−pred) |
|---|---|---|---|---|---|---|
| Gold 2023-24 | 1230/1230 | 1.000 | 25 | 14.00509734112262 | 10.8960 | +0.1896 |
| Gold 2024-25 | 1225/1225 | 1.000 | 25 | 13.863156824084365 | 10.8626 | −0.3218 |
| Gold pooled | 2455/2455 | 1.000 | 50 | 13.934452356396376 | 10.8793 | −0.0656 |
| Silver 2025-26 | 1225/1225 | 1.000 | 25 | 14.414005583987251 | 11.2566 | −0.3425 |

Fallback count: not applicable in the fixture (frozen predictions per key;
missing/nonfinite = 0 in every panel — recorded as such, never invented).
Playoffs kept separate (Gold 166, Silver 85). Calibration for the control
is reported in the evidence (actual-on-predicted slope/intercept
diagnostic); candidate calibration/slices are not applicable (no candidate).

**Matched-minutes ten-arm: withheld.** No eligible full-season vintage
exists — the fixture stores own-projected predictions and oracle
actual-minutes arms, never a ten-arm ensemble rebuilt on a challenger's
minutes (#638 wired it on a sampled day only; live producers 0/10). With
no candidate there is also no minutes vector to match. Missing mandatory
control ⇒ insufficient evidence for any future candidate's veto.

## Historical veto table

| Control | Gold 23-24 Δ | Gold 24-25 Δ | Gold pooled Δ | Silver Δ | Status |
|---|---|---|---|---|---|
| original_ten_arm | — (no candidate) | — | — | — | no_candidate_not_evaluated |
| matched_minutes_ten_arm | — (withheld) | — | — | — | missing mandatory control |

Overall: `no_candidate_stop_advancement`. Panel audit itself passes
(coverage 1.000 ≥ 0.95 and weeks 25/25/50/25 ≥ 20 in all panels) — the
stop comes from selection (NONE), and would additionally be
insufficient-evidence via the withheld matched-minutes control. No
candidate-minus-control point estimate exists to report; none is
fabricated from the harmful/null blocks above.

## Promotion thresholds (quoted, not claimed)

> "Only an untouched prospective test after N and separate authorization
> can justify a game replacement. Against the full ten-arm incumbent and
> its matched-minutes version separately require a reduction
> ≥max(0.05 points, 1% of control margin RMSE), upper 95% paired week
> bound <0, ≥95% paired and verifiably scored schedule coverage, ≥20
> nonempty weeks, the preregistered sample and no >2% relative loss
> increase on a required safety slice. Limit win log-loss degradation to
> 0.001, absolute mean margin error to 1 point and absolute home-win
> probability bias to 0.02. Require independent reproduction."

These apply only to a separately approved untouched cohort after the #649
readiness review. Nothing here claims them met; no tuning, replacement or
superiority claim follows from these inspected games.

## Limitations and deviations

- Bounded compute, stated: dev selection extracts sealed predecessor
  evidence (already 10,000 Mon–Sun ET week draws, seed 535 + game
  sensitivity) instead of refitting #639/#642/#643/#644; exposed scoring is
  pinned-fixture array scoring only (0.80 s). No predecessor refit is
  claimed as reproduced beyond the STEP-0 cross-checks above.
- #642/#643/#644 blocks have no margin-RMSE vintage on the shared dev
  panel, so they cannot enter a margin combination by construction.
- Matched-minutes control withheld (above); historical veto for any
  candidate would be insufficient-evidence until an eligible vintage
  exists.
- Dev folds are previously inspected (retrospective); Gold/Silver are
  exposed. J–L and E-transfer remain separate later cycles. No enrollment,
  deployment, scraping, or frozen-artifact change was made.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
# Freeze (dev only; manifest then committed before exposed scoring):
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.evaluation.m12_challenger_selection \
  --freeze-output /private/tmp/bil648-final/manifest.json \
  --evidence-637 /private/tmp/bil637-repair/panel-evidence.json \
  --evidence-639 /private/tmp/bil639-repair2/ensemble-teamform-evidence.json \
  --evidence-642 /private/tmp/bil642/run-repair-final2/evidence.json \
  --evidence-643 /private/tmp/bil643/run1/evidence.json \
  --evidence-644 /tmp/bil644-v3/availability-evidence.json \
  --evidence-640 /private/tmp/bil640-repair/turnover-evidence.json
# Sealed evidence (verifies committed manifest before exposed scoring):
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.evaluation.m12_challenger_selection \
  --output /private/tmp/bil648-final/evidence.json \
  --manifest docs/research/m12-challenger-selection-issue-648-manifest.json \
  --freeze-commit <manifest-commit> \
  --fixture /private/tmp/bil570/reference-v1 \
  --evidence-637 /private/tmp/bil637-repair/panel-evidence.json \
  --evidence-639 /private/tmp/bil639-repair2/ensemble-teamform-evidence.json \
  --evidence-642 /private/tmp/bil642/run-repair-final2/evidence.json \
  --evidence-643 /private/tmp/bil643/run1/evidence.json \
  --evidence-644 /tmp/bil644-v3/availability-evidence.json \
  --evidence-640 /private/tmp/bil640-repair/turnover-evidence.json
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_challenger_selection_648.py -q
```

Output refuses overwrite (exclusive-create) and stays outside the repo;
input evidence files are SHA-256-pinned in the module (drift fails closed).
