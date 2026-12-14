# ARC action credit placements (#643)

**December 14, 2026 · Placement isolation on the corrected #636/#641 update · retrospective development evidence · v1 artifacts and the ten-arm freeze preserved**

Module: `src/bil/evaluation/m12_arc_prior.py`
(version `m12-arc-prior-issue-643-v1`), an additive evaluation module importing
the frozen #550 EBV aggregation/scales, the #636 past-only provider and the
#641 dual-panel walk/`score_arm` by reference. No upstream file is modified.
Tests: `tests/test_m12_arc_prior.py` (14 synthetic tests). Sealed evidence
(exclusive-create, outside the repo): `/private/tmp/bil643/run1/evidence.json`,
SHA-256 `c9a3528ba30dba8b16a99add14dfa5e4541f41b3e426a4d78bf536073f4b2a64`;
module SHA-256 `9743264e64fac0d769a0446c264577c3889b69be41193e3d622e811f82e23ceb`
(recorded in the evidence and matching the committed module), runtime 578.0 s,
peak RSS 4.75 GiB (2 threads; telemetry non-reproducible). STEP-0 archival
reproduction evidence: `/private/tmp/bil643-step0/evidence.json`, SHA-256
`67e719dff1d40743611dad2ae8b66bae849a8f0a63401c87c42f469c9753764e`.

## Question

Does a dated ARC action signal add value beyond box information **and**
beyond ARC already present in the ten-arm stack — specifically when it
*centers the lineup solve* (the placement #550 did not test) versus when it
augments prior-training targets (tested in #550)?

## STEP 0 — archival #550 reproduction (before building)

Exact inputs: the archival #548 build via the `bil.models.m12_ablations` CLI
(`--data-root data`, `--split-root data/processed/stint-split-v1-reviewed`,
`--action-ev-dir data/processed/arc_loki/action_ev/player_game_ebv_asof`,
as-of tables 2005–2022 loaded by the upstream loader, 10,000 week-cluster
draws, seed 535), rerun in full before any #643 code was written.

| Quantity | Published (#550) | Reproduced | Δ |
| --- | ---: | ---: | ---: |
| Pooled action_value ΔMSE | −1.7875799435 | −1.7875799435 | **0.0** |
| Pooled 95% CI | [−2.967, −0.607] | identical | 0.0 |
| Gold 2023–24 Δ | −1.103 | identical | 0.0 |
| Gold 2024–25 Δ | −1.480 | identical | 0.0 |
| Silver 2025–26 Δ | −2.765 | identical | 0.0 |
| Base MSEs (3 folds) | 14053.505 / 14252.224 / 14154.972 | identical | 0.0 |
| Module SHA-256 | `52379bb6…c18cd` | identical | — |

Tolerance declared: 0.05 MSE points (the #641 STEP-0 convention), pass/fail
recorded in the evidence. The rerun SHA differs from the published evidence
SHA only in runtime/telemetry fields (193.5 s vs 202.4 s); every scored
number is bit-identical. In-run validation through the rebased machinery:
the `none` Gold 2023–24 stress arm reproduces the #641 v1-training MSE
14053.272218781638 exactly (Δ 0.0, tolerance 0.05), and the dev `none` MSEs
match #641's published v1 values (14012.605 / 13942.883).

## Design (frozen in-module before the scored run)

All arms share the #641 retained construction: #636 past-only skills, **v1
training weights** (the #641 verdict), fixed v1 scoring shares, weekly
expanding residual ridge (4000/8000), actual-point possession MSE on
identical keys including fallbacks. Dev folds are **own-fit** earlier-only
2021-22 and 2022-23 (prior on 2019-20 labels alone, residuals from
2020-21, disjoint label windows); every dev **own-fit** origin (skill
prior, feature coefficients, OOF residualization, residual checkpoints)
is strictly before 2023-07-01 (fail-closed). EBV enters only through the
imported #550 aggregation at each season opening: decay half-life 1.5
seasons, pseudocount 4000/side, possession-weighted leaf centering over
active players (the frozen centering), frozen scales `s_O = 1.4627`,
`s_D = 2.3294`, games strictly before the opening only, pricing season
strictly before the row season. **Exception — ARC parent settings are
outcome-informed on the dev seasons (B1 disclosure, PR #659 repair):**
the frozen scales were fit jointly inside the pre-2023 development
solves and the EBV/ridge settings (`h_box`, `K_ebv`, `λ_O`, `λ_D`,
`h_lineup`) were *selected on the 2021–22 and 2022–23 dev folds by
possession MSE*, then frozen in the final pre-2023-07-01 parent
(`docs/research/arc-loki-methodology.md` §4.2, line 183;
`data/processed/arc_loki/arc_v2/dev_selection.json` stage-1/stage-2
grids, `dev_end = 2023-07-01`, single `frozen_s_o`/`frozen_s_d` — no
per-fold dated scales are stored). Dev ARC placements therefore use
**exposed-parent settings, not clean pre-origin parents**; only this
module's own fits and the EBV row cutoffs are strictly pre-origin. A
dated per-fold rerun with origin-specific scales is unavailable (the
artifacts store only the single frozen scales; refitting them per
origin would require re-running the upstream joint ARC solves — not
done, out of scope). The direction is conservative-*inferred* for the
drop verdict: the tuning minimised upstream ARC MSE on these very
seasons (Inferred: likely favourable to EBV placements, not
demonstrated for these placements — it did not optimise any of these
placements' MSE), yet every placement is harmful on dev (Results). The
#641 export is likewise only **verified/pinned, not consumed in
scoring**: this study is rebased via the imported #641 machinery
(dual panel, walk, `score_arm`), while the dated export CSV
(SHA-256 `7568ae85…`, 221,450 rows) is pin-checked when passed and
otherwise unused. Missing-season/actor fallback: the zero leaf vector.
The eight leaves are derived leaf-by-leaf from the imported aggregator
(masked single-leaf calls), so all placements consume identical leaf
values.

Placements, one at a time (weight 1.0; synthetic prior-level
zero-weight/zero-EBV identities tested — see audit section for scope):

| Placement | Where EBV enters |
| --- | --- |
| `none` | — (retained #641 baseline) |
| `target_augmentation` | prior-training targets `+ s·EBV`, prior refit (#550 B rebased) |
| `feature_input` | 8 leaves appended to SPM prior features; coefficients learned on prior-fit targets |
| `centered_lineup_prior` | residual solve centered on skill prior + frozen scaled EBV lineup offset (skill block unchanged, leaf block = frozen scales) |
| `oof_action_residual` | centered, but EBV residualized against the box prior prediction (`s·EBV − a − b·prior_pred`, weighted fit on prior-fit rows only) — removes the double-credit component |

Secondary (unadjusted, outside the Holm family): centered offense-only and
defense-only splits (other side held at the box baseline); shuffled-actor
placebo (EBV rows permuted across **all** panel players within season —
including zero-leaf inactive players, so it dilutes/recentres EBV among
active players rather than a pure actor shuffle among actives; seed 535)
and stale-by-one-season time-shift placebo, both on the centered arm.

**Context/eligibility.** The frozen #607 context head (through 2023-04-09)
is inadmissible at dev origins, so dev scoring is context-free but matched
across arms (as #641); context-matched comparisons that need it are
diagnostic-only on dev folds. Per #637 the ARC arm is `diagnostic_only`
(dev-tuned): no dev ten-arm stack claim is made, stress contrasts are
unadjusted and reported separately, and Gold/Silver are exposed
post-selection stress only.

**Statistics.** Primary family (Holm, α = 0.05): the four pooled-dev
placement contrasts vs `none`. Week-cluster (Mon–Sun ET) paired bootstrap,
10,000 draws, seed 535; whole-game sensitivity; level-free and in-slice
calibrated decomposition via `paired_contrast`. Paired keys asserted
identical across arms (coverage 1.0; 239,501 + 240,280 dev possessions,
25 weeks each).

**Pin audit (ARC scorer reads the intended freeze/export).** The CLI
fail-closed-verifies before loading: ARC freeze SHA-256
`33abced2…c4bdd2df6` (`docs/research/arc-loki-freeze-v2.json`), action_ev
manifest SHA-256 `51bded85…585faff6090`, per-table SHA-256s recorded in the
evidence, and (when passed) the #641 dated export SHA-256
`7568ae85…e443657` with 221,450 rows — verified and pinned as a
rebase reference, **not consumed in scoring** (scoring runs through
the imported #641 panel/walk/`score_arm` machinery). Output paths are isolated:
exclusive-create evidence directory outside the repo, layout-robust guard
(#639/#644 pattern) firing before any input loading in both checkout and
installed layouts (tested).

## Results — dev folds (candidate − none; negative favours the placement)

| Placement | 2021-22 ΔMSE [95%] | 2022-23 ΔMSE [95%] | Pooled ΔMSE [95%] | Pooled level-free | Holm p |
| --- | ---: | ---: | ---: | ---: | ---: |
| target_augmentation | +10.69 [+6.32, +14.85] | +15.59 [+10.10, +21.22] | +13.15 [+9.60, +16.69] | +13.03 | 0.0008 |
| feature_input | +1.79 [+0.78, +2.87] | +2.78 [+1.61, +3.93] | +2.28 [+1.49, +3.07] | +1.86 | 0.0008 |
| centered_lineup_prior | +2.21 [−0.09, +4.58] | +5.67 [+3.33, +8.17] | +3.94 [+2.25, +5.72] | +3.88 | 0.0008 |
| oof_action_residual | +17.39 [+14.12, +20.71] | +22.37 [+18.63, +26.23] | +19.88 [+17.30, +22.53] | +17.02 | 0.0008 |

Whole-game intervals agree (pooled upper bounds +16.41 / +2.94 / +5.55 /
+22.31). **Every placement is significantly worse than `none` on both dev
folds**; Holm rejects because the harm is systematic, not because any
placement helps. This holds *despite* the B1 disclosure above: the ARC
parent settings were tuned for upstream ARC on these dev seasons
(Inferred: likely favourable to EBV placements, not demonstrated for
these placements), so the dev harm is conservative-inferred evidence
against them (own fits remain strictly pre-origin; the settings do
not). Offense-only (+2.26 [+1.28, +3.29]) and defense-only
(+1.79 [+0.57, +2.98]) centered splits are each independently harmful, so
holding either side fixed does not rescue the placement. Safety slices
show no >2% relative harm (largest: target-augmentation cold possessions
2022-23, −1.02% i.e. favourable; all slice harms < 0.5%) — the harm is a
broad level/accuracy loss, not a concentrated slice failure. Calibrated
in-slice deltas track raw deltas (level-free ≈ raw), so the loss is not a
calibration artefact.

Why harmed here but not in #550 stress? #550's −1.79 was measured on
exposed Gold/Silver with multi-season priors under the v1 walk provider.
The rebased dev test uses a single-season (2019-20) prior under the
past-only provider: EBV augmentation/centering then injects noise that the
weak prior cannot absorb. On the rebased stress folds (below)
target augmentation recovers the #550 sign in two of three folds
(per-fold values below) — consistent with a small, prior-quality-dependent effect that
does not survive the own-fit earlier-only dev design. It is **not** evidence for
the dev folds, and the dev rules govern retention here.

The OOF arm is the worst (+19.88 pooled): its defense residualization
slope is `b_D = 6.92` (offense `b_O = 0.91`), so the combined defense prior
is scaled by `1 − b_D ≈ −5.9` — residualizing scaled defense EBV against
the shrunken box prior flips the box component's sign. The frozen
definition is applied as written; the instability is itself the finding:
the double-credit correction, fitted this way, destroys the box signal.

Placebos (pooled dev, unadjusted): shuffled-actor centered +5.36
[+3.70, +7.01] (point estimate worse than true centered +3.94; note the
shuffle permutes across all panel players including zero-leaf inactive
players, so it also dilutes/recentres EBV among actives — see Design),
but stale-by-one-season centered has a *lower point estimate*, **+2.45
[+0.86, +4.08]**, than correctly-timed centered **+3.94 [+2.25, +5.72]**.
The intervals overlap substantially, no paired stale-vs-correct contrast
was computed, and one-season-stale EBV is highly correlated with correct
EBV under the 1.5-season half-life — so no timing-specificity claim is
made in either direction. What stands is narrower: no placement beats
`none`, so no actor/timing claim is retained.

## Conservation / identity audit

* **Leaf extraction consistency (near-circular, labelled as such):**
  per-season leaf sums reproduce the direct imported `decayed_ebv_at`
  side sums (max abs error 0.0, all 7 openings). This compares the
  masked single-leaf extraction against the *same* upstream aggregation
  function, so it verifies the extraction arithmetic only — it is not
  an independent check of the upstream EBV pricing.
* **Leaf centering / unit exposure (checked here):** exposure-weighted
  leaf means are 0 to ≤ 3.4e-15 per opening on loaded rows (the
  imported aggregator's leaf-centering property holds on its output);
  v1 unit exposure conserved (max per-possession weight-sum error
  2.2e-16; 1,993,348 possessions, 2,473,101 segments loaded
  2018–2025).
* **Signed-point conservation / made–missed ownership (relied upon,
  not re-verified end-to-end):** the real-data conservation and
  ownership properties of the EBV leaves are inherited from the
  upstream action-EV construction (`bil.models.arc_loki.action_ev`
  as-of tables, loaded via `bil.models.m12_ablations.load_ebv_rows`
  with its pricing-season < row-season assert). This study does not
  re-derive or end-to-end verify that upstream accounting; synthetic
  tests check only row attribution on fixture rows (conversion leaf to
  the making player, selection leaf to the other player, on-cutoff row
  excluded, inactive player zero).
* **Zero-weight identity (synthetic, prior-level only):** tests assert
  exact prediction equality at weight 0 at the *prior/example level*
  for target (examples unchanged) and centered/OOF (leaf coefficients
  0, skill block unchanged). The feature-input check is a zero-EBV
  *allclose* identity (atol 1e-9: zero EBV columns → zero leaf
  coefficients → baseline predictions), not a weight-0 exact identity.
  No end-to-end real-data `score_arm` byte-identity check at zero
  weight was run; claims are limited accordingly.
* **No double credit:** placements are mutually exclusive by construction
  (single placement argument; composite names fail closed); side splits
  hold the other side at baseline (exact equality asserted in synthetic
  prior-level tests); the OOF arm
  additionally removes the box-correlated EBV component by construction.
* **Fail-closed clocks:** EBV cutoff strictly earlier (on-cutoff row
  excluded in tests); dev own-fit origins ≥ 2023-07-01 rejected; frozen
  context head inadmissible at dev origins; pin mismatches refuse to
  score. Exception (B1): the frozen ARC parent settings themselves were
  selected on the dev seasons — own fits are pre-origin, the inherited
  settings are exposed-parent (Design section).

## Post-selection stress (exposed; unadjusted; separate)

ΔMSE vs rebased `none` (Gold23/24, Silver25): target +1.21 / −0.97 / −2.58;
feature +0.42 / +0.17 / +0.88; centered +0.82 / +2.04 / +1.69; OOF +6.23 /
+4.97 / +8.32. Only target augmentation shows the #550 sign, and only on
the exposed folds with multi-season priors.

Context-matched vs the frozen ten-arm on shared fixture keys
(210,323 / 208,154 / 210,318 scored; 1/1/0 y-mismatches excluded):
`none` trails the full ten by +13.73 / +13.52 / +13.43 MSE (same ordering
as #641). Centered widens the gap on Gold (+15.26 / +14.00) and narrows it
slightly on Silver (+11.57); feature narrows it by 0.7–2.4 on this subset
despite being worse on full keys; target trails by ≈ +28–32 on the subset;
OOF ≈ +13–14. **Level caveat for the target row (unverified):** target
augmentation is ≈ 0 vs `none` on the full stress keys *without* context
but trails the ten-arm by ≈ +28–32 context-matched (vs `none` ≈ +13.5).
A plausible mechanism — labelled plausible, not verified — is that the
context-matched construction (`matched_hca + pred − intercept_res`)
removes each arm's residual intercept per eval row, which may absorb a
prior-level shift differently across arms. A level-free ten-arm
comparison is not computable from the stored evidence (per-arm mean
errors / sufficient statistics on the context-matched subset were not
saved), so no level-free ten-arm figure is claimed. Frozen
`matched_arc` MSEs: 14157.9 / 14360.0 / 14283.3;
two-arm `ensemble_base`: 14155.3 / 14355.6 / 14282.7. **No placement adds
value beyond the full ten-arm on stress, and none improves the BIL-only
comparison on dev** — by the stop rule this is substitution/redundancy
evidence at best; redundant action credit is dropped.

**Leave-ARC-out (reported separately, with a limitation).** An exact
pair-split `all-arc` ensemble cannot be reconstructed from the frozen
fixture, which stores only context-matched per-arm totals while the frozen
possession weights are per (offense, defense) pair; rebuilding it would
require re-running the upstream adapters through the frozen ARC scoring
paths (out of scope). The leave-out comparison actually available is the
BIL-internal one (`none` vs placements on identical keys, above) plus the
frozen ARC-arm/base diagnostics here. This is recorded as a deviation;
no reconstructed leave-out number is fabricated.

## Verdict

**No placement is supported; retain `none` (v1 weights, #636 past-only)
and drop redundant ARC action credit on this evidence.** Target
augmentation's #550 stress gain does not transfer to the own-fit
earlier-only dev folds under the corrected update (+13.15 pooled,
Holm-significant harm);
the untested centered placement is harmful on both dev folds and both
sides; the OOF residualization is unstable on defense; feature input is
harmful; and the stale-timing placebo's point estimate is lower than
correct timing's (overlapping intervals, no paired test — no timing
claim either way). The dev harm holds despite the ARC parent settings
having been tuned for upstream ARC on the dev seasons (Inferred:
likely favourable to EBV placements, not demonstrated for these
placements; B1), which makes the drop verdict conservative-inferred.
The ten-arm
freeze and all upstream ARC studies are preserved untouched; frozen
artifacts are byte-identical (no tracked file modified).

## Limitations

* Dev priors are deliberately single-season (2019-20) for disjointness;
  placement effects may interact with prior quality (the stress folds
  hint target augmentation needs the multi-season prior). The dev design
  is the governing test per the roadmap, so this bounds, not rescues,
  the placements. ("Rebased" throughout means via the imported #641
  machinery, with the #641 export pin-verified but not consumed in
  scoring.)
* EBV is static within a season (season-opening snapshot); within-season
  dated EBV updating is untested here.
* **ARC parent settings are exposed on the dev seasons (B1):** the
  published frozen scales `(s_O, s_D)` and the selected
  `(h_box, K_ebv, λ_O, λ_D, h_lineup)` were tuned on 2021–22/2022–23 by
  possession MSE (methodology §4.2 line 183; `dev_selection.json`
  grids) and are used here as-is, not refit per dev origin — a dated
  per-origin rerun is unavailable because the artifacts store only the
  single frozen scales. Dev ARC placements are therefore
  exposed-parent-setting comparisons, not clean pre-origin-parent
  comparisons; the tuning minimised upstream ARC MSE on those seasons
  (Inferred: likely favourable to EBV placements, not demonstrated for
  these placements), so their dev harm is conservative-inferred. A
  jointly refit scale inside the solve
  (upstream ARC) remains a different arm.
* Context-matched dev comparison is unavailable (frozen head inadmissible
  pre-2023); dev arms are context-free matched, ten-arm stress is
  dev-tuned diagnostic per #637.
* Exact leave-ARC-out ten-minus-one reconstruction is unavailable from
  fixture totals (above).

## Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
# STEP-0 archival #550 rerun (before building; must not exist, outside repo):
PYTHONPATH=src OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 \
"$ROOT/.venv/bin/python" -m bil.models.m12_ablations \
  --data-root "$ROOT/data" \
  --split-root "$ROOT/data/processed/stint-split-v1-reviewed" \
  --action-ev-dir "$ROOT/data/processed/arc_loki/action_ev/player_game_ebv_asof" \
  --output /private/tmp/bil643-step0/evidence.json
# Sealed #643 run (output dir must not exist; outside repo):
PYTHONPATH=src OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 \
"$ROOT/.venv/bin/python" -m bil.evaluation.m12_arc_prior \
  --data-root "$ROOT/data" \
  --split-root "$ROOT/data/processed/stint-split-v1-reviewed" \
  --ftaware-root /private/tmp/bil641/stint-split-v1.1-ftaware \
  --action-ev-dir "$ROOT/data/processed/arc_loki/action_ev/player_game_ebv_asof" \
  --fixture /private/tmp/bil570/reference-v1 \
  --arc-freeze docs/research/arc-loki-freeze-v2.json \
  --prior-export /private/tmp/bil641/run3/impact-ftaware-export-2026-12-13.csv \
  --step0-evidence /private/tmp/bil643-step0/evidence.json \
  --output-dir /private/tmp/bil643/run1
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_arc_prior.py -q
```

Evidence JSON pins the ARC freeze/manifest/table SHAs, the #641 export SHA
(221,450 rows — pin-verified, not consumed in scoring), module SHA,
EBV audit, per-fold/pooled contrasts with level/calibration
decomposition, Holm family, verdicts and the ten-arm stress block.
One earlier sealed attempt failed fast on a missing `ftaware` targets
key in the imported examples builder (before any scoring; no output
written); the fix passes both weight keys and the rerun above is the
sealed one.

## Repair note (PR #659 review)

Doc-only repair; **no module code or comments were edited** (path
taken: preferred doc+handoff-only path, so the evidence module-SHA
pin `9743264e…` continues to match the committed module byte-for-byte
and no rerun was needed). **B1:** the Design-section clock statement
now discloses that the frozen ARC scales and EBV/ridge settings were
selected on the 2021–22/2022–23 dev folds by possession MSE
(verified directly: `arc-loki-methodology.md` §4.2 line 183;
`arc_v2/dev_selection.json` — `dev_end 2023-07-01`, stage-1 grid of
100 cells with best `(h_lineup 1.5, h_box 1.5, K_ebv 4000)`, single
`frozen_s_o`/`frozen_s_d`, no per-fold dated scales), that dev ARC
placements are therefore exposed-parent-setting comparisons, that a
dated per-origin rerun is unavailable, and that the dev harm holds
despite tuning for upstream ARC on those seasons (Inferred: likely
favourable to EBV placements, not demonstrated for these placements;
conservative-inferred for the drop verdict). **N1:**
conservation/ownership relabelled —
leaf-centering and unit-exposure checks performed here, masked-vs-
direct comparison flagged near-circular, upstream action-EV
conservation/ownership relied upon rather than re-verified. **N2:**
zero-weight identities scoped to synthetic prior-level tests
(feature = zero-EBV allclose); no end-to-end `score_arm` byte-identity
claim. **N3:** stale-placebo wording weakened to point-estimate /
overlapping-interval / no-paired-test (1.5-season half-life implies
high stale-vs-correct correlation). **N4:** shuffled placebo labelled
as permuting across all panel players including zero-leaf inactive
players. **N5:** target-arm level caveat added (plausible, unverified
intercept-removal mechanism; level-free ten-arm figure not computable
from stored evidence). **N6:** "#641 export verified/pinned, not
consumed in scoring; rebased via imported #641 machinery" stated at
the Design, pin-audit and Limitations claims. No scored number
changes; verdict unchanged. Focused re-review nits (same repair):
every tuning-"favour" claim is now inferred-labelled (tuning
minimised upstream ARC MSE, not these placements'), and every
"earlier-only" claim is scoped to own fits.
