# #574 — Independent M12 go/no-go decision: no-go, no adoption

Parent #48. Implementation: `src/bil/evaluation/m12_decision.py`
(`m12-decision-issue-574-v1`), tests `tests/test_m12_decision.py` (20 synthetic
tests). Evidence class: decision record recomputed from bound upstream
artifacts; no new fits, no enrollment, no deployment or promotion authorized
anywhere in this decision.

**Headline: NO-GO.** The primary prospective game-margin claim is
`inconclusive_no_go`; every #572 secondary output is `development_only`;
descriptive ratings are supported only as descriptive period accounting.
Nothing is adopted. The frozen ten-arm reference remains the hurdle, and the
readiness failure leaves the untested prospective claims open (this is
insufficient evidence, not demonstrated harm).

## STEP 0 — bound input artifacts (exact hashes)

The builder recomputes its verdict from these artifacts; it trusts no stored
verdict string.

| Artifact | File / source | Hash | Role |
|---|---|---|---|
| #571 selection evidence (manifest-pinned) | `/private/tmp/bil571/evidence.json` (46,356 B) | SHA-256 `503fb704a93200257b29edca3d0289186452d523cbdbf714e17a15cf9e415f6c` | `selected_candidate = null_insufficient_evidence`, retained `ten_arm_reference`, reproduction `pending_external_reproduction`; direct ΔRMSE +0.155 [−0.035, +0.339], simulated +1.647 [+1.052, +2.224] |
| #571 repair-rerun evidence (reference) | `/private/tmp/bil571-repair/evidence.json` (72,856 B) | SHA-256 `3fd72e1459e8b17adb7f307c3f5c6af3568fb1ae35946f37c970fe472d533f88` | programmatically identical selection values per #571 doc; bound by reference constant |
| #572 primary manifest (rebuilt for #573, verifies) | `/tmp/bil573/prereg-rebuilt-573.json` (32,797 B) | `manifest_sha256 4f701783fab51ad10a9606103270465682f21266d0e60221c7da6d6f44ae42c1`; file SHA-256 `087f03d4bd94798b76246d4f11a46c84c16db53f604529da6d316946b1d7018f` | canonical verified input on current code; `readiness_no_go` |
| #572 certified manifest (superseded) | `/private/tmp/bil572/prereg-repair2.json` (32,797 B) | `manifest_sha256 7a50c1d366019bf811c9e7f193308655466cc8cc4fdd13620869af80e6d2c517`; file SHA-256 `f1f8789cc0bd7682670a8ab696876aabfd1cb5ae8806a6a03e00545eabc23e2d` | bound alongside the rebuilt hash with the six-field drift disclosure below; fails #572 verification on current code only at the minutes-source pin |
| #573 skipped-trial record | `/tmp/m12-cohort-573-skipped-trial.json` | `record_sha256 254543a762cd932d2056936f275b1786eec71e28e1110e0df9fd44e1aadfc2ce`; file SHA-256 `ce3f23fe439a3d7dd27f802685e693f489db9b39528456af03b5d557ca3188a9` | zero forecasts/receipts/dates; recorded_at `2026-12-13T06:06:07.630577+00:00` |
| #541 qualification verdicts | inside the verified manifest (`controls.ten_arm_reference.statuses`) | comparator pins `148eeb0c…3150f`, weights `fdfc9160…cf42e`, freeze `cd692f28…230f7`, report `e2c3b383…aca4cb14` | nine arms `retrospective_only`; `ei_daily` `conditionally_ready` (below) |
| #574 decision record (this run) | `/tmp/m12-decision-574-repair.json` | `decision_sha256 8813d7e5a0a8342e94e96d47df9e18d69378a8c14c1cca020ead458a687e84a0` | canonical hash over bound inputs + verdicts; rerun byte-identical. Supersedes `63d92804…` from the first build, whose #48 registry row for #573 was stale minutes before PR #617 merged (2026-12-13T06:39:53Z, commit `2656997b`); the rebuild diff is exactly that row + counts + hash |

## Bound-input recomputation (what the builder actually checks)

- **(a) #572 manifest:** any stored `enroll_go`/`enroll: true` refuses the
  build before verification; otherwise `verify_manifest` must pass and the
  verified decision must be exactly `readiness_no_go` with `enroll: false`.
  Non-synthetic records must carry the rebuilt manifest hash `4f701783…`.
- **(b) #573 skipped record:** canonical `record_sha256` recomputed; decision,
  `forecasts_collected/receipts_written = 0`, `dates_enrolled = []`,
  prerequisites and the missing-prerequisite list must match the verified
  manifest verbatim, and the sample-precision block must match the manifest.
  Non-synthetic records must carry `254543a7…`.
- **(c) #571 evidence:** file hash cross-bound to the manifest pin
  (`503fb704…` for real records); selection must be
  `null_insufficient_evidence`, retained reference `ten_arm_reference`,
  reproduction `pending_external_reproduction`, and both evaluated
  candidates must record `passes_all_computable_gates = false`. Both the
  full #571 file shape (`core.selection`/`gate_table`/contrasts) and the
  manifest extracted-block shape are accepted and bound to the same values.
- **(d) #541 readiness:** all ten arms present; no arm may claim
  `prospective_ready`; `ei_daily` must be `conditionally_ready` with
  `refresh_config_equivalence_unconfirmed` present (plus
  `refresh_source_resolution_retrospective`, `refresh_working_tree_not_clean`
  in the bound reasons). The nine retrospective-only arms are
  `arc, bpm_bpm2, current_pulse, darko_dpm, epm_v2, lebron, openrapm,
  pipm_classic, xpm`.
- **Sample precision** is recomputed from the manifest anchors via the
  imported #572 `sample_size_plan`: 12,630 games required at the 0.05-point
  floor (1,627 at 1% relative) vs a 927-game remaining-schedule upper bound;
  `precision_adequate: false`.

## Decision table (per registered output)

Verdict enum: `adopt / retain_incumbent / inconclusive_no_go /
development_only`. No row is `adopt`.

| Output | Verdict | Basis (bound evidence) |
|---|---|---|
| Primary game margin (prospective, vs ten-arm *and* matched-minutes variant) | **`inconclusive_no_go`** | No qualifying challenger (#571 null), no enrolled cohort (#573 skipped trial, 0 forecasts), precision inadequate (12,630 > 927), no live producer for either control. A prospective comparison against **both** controls is impossible on this record. Retrospective development evidence only: #570 direct loses to ten-arm (Gold pooled +0.159) while beating like-for-like minutes controls; #571 direct +0.155 / simulated +1.647 vs ten-arm fail the frozen gates |
| Player line | `development_only` | #557 retain `neutral_309`; #558 retain neutral baselines; #559 retain direct recent rates (role variant not adopted); #560 retain `neutral_309` (exposure_adj fallback only) |
| Pace | `development_only` | #553 retain simple rolling pace (candidate does not beat it; coverage <95% gate); #552 reconciliation governs comparators |
| Team factor rates / components | `development_only` | #554 keep prior-season league-average benchmark; #555 event channels; #556 direct control kept, component estimate loses on margin in every set |
| Predictive player rating | `development_only` | #548 daily predictive impact is retrospective development replay only; not qualified under the #572 generic gate |
| Minutes | `development_only` | #545 retain simple probabilities where calibration fails; #543 historical screen only. Separate #544 experiment not enrolled (see limitations) |
| Descriptive ratings (separate claim class) | `development_only` — **supported as descriptive only** | See supported-claim statement below |

**Descriptive ratings — exactly what is and is not supported (#551).**
Supported: as a descriptive, in-period accounting claim — for a selected
completed period (and season-to-date as-of mode), net per 100 = offensive +
defensive per 100 exactly, each side decomposes prior + residual under the
disclosed centering/ridge choices, and cumulative value vs league-average
and replacement baselines reconciles to team totals in the #551 evidence.
Not supported: any predictive/pregame adoption, any causal claim, and any
superiority over the #41 uniform anchor (within-period held-out descriptive
minus anchor = +3.81 MSE, week 95% CI [+0.88, +6.70]). Predictive use
remains the separate #548 secondary output above.

## Fresh-reviewer reproduction

The module itself is the reproduction: `build_decision` re-verifies the #572
manifest, recomputes the #571/#573 hash bindings, the #541 readiness
summary and the sample-precision plan from the bound artifacts, and
re-derives every verdict; `verify_decision` re-checks the sealed record
(hash, complete output set, registry equality, cross-bound manifest/skipped
hashes, no-adoption/no-deployment flags). Independent reproduction in the
contract sense is this builder **plus the adversarial review record on the
#574 pull request** (exact commits/manifests linked there); no candidate was
selected, so #571 gate-4 (`pending_external_reproduction` of a challenger)
remains pending for any future candidate.

Thresholds, calibration, subgroup harm, fallback and compute budgets are
checked per output from the bound evidences (recorded verbatim from the
verified #572 manifest; no new fits here): contract floor 0.05 points and
≥1% relative RMSE reduction vs **each** control, Monday-week 95% interval
wholly below zero (10,000 draws, seed 535), ≥95% paired coverage, ≥20
nonempty weeks; win log-loss degradation ≤0.001, |mean margin error| ≤1 pt,
|home-win bias| ≤0.02, 10 calibration bins with Brier/slope/intercept and
50/80/90/95% margin coverage reporting (calibration alone cannot rescue the
margin claim); secondary generic gate ≥1% relative reduction, week upper
bound <0, ≤2% safety-slice harm, ≥95% coverage, ≥20 weeks per required
slice; compute caps 4 GiB peak RSS, 120 s cold daily update, 240 s
origin-to-sealed including controls (60 s slack). On this record the
prospective subgroup/calibration scoring does not exist (no cohort);
retrospective safety-slice results are bound by reference from #570/#571.

## Limitations, unresolved claims, rights

Missing prerequisites, verbatim from the verified manifest (identical in the
certified and rebuilt records and in the #573 skipped record):

- `no_qualifying_challenger`
- `571 selection is null_insufficient_evidence: direct_game_trained and simulated both fail the >=1% relative and week-interval gates vs the ten-arm`
- `ten_arm_not_prospectively_ready`
- `no_live_2026_27_producer:arc,bpm_bpm2,current_pulse,darko_dpm,epm_v2,lebron,openrapm,pipm_classic,xpm`
- `ei_daily_conditionally_ready_only:refresh_config_equivalence_unconfirmed,refresh_source_resolution_retrospective,refresh_working_tree_not_clean`
- `matched_minutes_variant_not_prospectively_qualified`
- `the #542-#544 prospective minutes window has not been enrolled; no live T-30 availability producer is qualified for the ten-arm minutes variant`
- `sample_precision_inadequate_for_remaining_schedule`

**Certified-vs-rebuilt drift (exact six differing leaf fields, recursive
diff recomputed by the builder when the certified artifact is supplied):**

| Field | Certified `7a50c1d3…` | Rebuilt `4f701783…` |
|---|---|---|
| `manifest_sha256` | `7a50c1d366019bf811c9e7f193308655466cc8cc4fdd13620869af80e6d2c517` | `4f701783fab51ad10a9606103270465682f21266d0e60221c7da6d6f44ae42c1` |
| `controls.ten_arm_reference.comparator_manifest_sha256` | `f29e478cff6eb55c8466638f61edb8c22694760ba1e740a73a38c4ea558b9c79` | `af9a43cda9ca683295208b6e03093c4a2bb912d63ea8593542ff58704f9b0a1e` |
| `controls.matched_minutes_variant.minutes_control_identity.source_sha256.availability_calibration.py` | `e6796337dda919d16b54ff913efd9347e8573839ef4d8bef84cbdd2bc9c9b7ad` | `e289aa90b51b14f84261d7787069b7f3883039ceace08974177b63c7c257405c` |
| `controls.matched_minutes_variant.minutes_control_identity.source_sha256_digest` | `fb9b47c7dad2138f41aa06eba7a8ff58a1b9234be891e5292eadd20e06156d1d` | `77f261c383f5f71069ae14f640dffb4284f528c74d88c03bf3645579b165836e` |
| `rehearsal.delivery.sealed_payloads_digest` | `b127035ac46da1c5f5719d04e8fa1fb68aee20a8fd7ea424f6df403e3f2a2e07` | `11dafd45142b4ef70b6226d861aa8497c72db31fd63f7171a1815d1d0658d6d2` |
| `rehearsal.delivery.bundle_encoding_probe` | `3a911e04a441a0e9ba4353c8aff63c62173b79bcd11c7620c770734b3bb4d869` | `a52dd6678800379951a91c49662abb6dee3e987f170931d5cd6e604a890b46fb` |

Only the minutes-source pin breaks #572 verification of the certified file
on current code; the comparator/rehearsal digests are the known per-run
values from #572. The lead should reconcile the pin (rebuild/re-certify, or
amend the pinning rule) before any future enrollment relies on the certified
file — see the #573 handoff.

Unresolved claims left open: the primary prospective margin claim vs both
controls (untested; readiness failure, not demonstrated harm); the separate
#544 minutes experiment (not enrolled); all secondary outputs
prospectively; gate-4 reproduction of any future challenger; EI
refresh-config equivalence. Rights: this decision grants no deployment,
publication or product rights and changes no source restrictions.

**What would require a new cohort:** (1) a qualifying challenger passing
the #571 gates on a ≥95%-coverage prospective set, pinned at the frozen
T−30 origin, with gate-4 independent reproduction; (2) live 2026-27
producers for all nine retrospective-only ten-arm arms (or a separately
registered comparator decision), plus confirmed EI equivalence or ten-arm
live producers; (3) a qualified live matched-minutes producer respecting
the #542–#544 separation; (4) a precision-feasible sample (≥12,630 paired
games at the 0.05-point floor, ≥1,627 at 1%) — a multi-season window or a
formally amended effect via fresh preregistration, never an extension of a
started window; (5) a fresh sealed manifest, independently reviewed, with
the schedule denominator pinned before the first origin.

## #48 reconciliation (summary)

The decision record encodes a curated registry as data (as-of 2026-12-13,
from gh reads at the rebuild run, 2026-12-13T06:43Z; the module makes no
gh/network calls). The hashed `as_of_date` stays date-only deliberately so
reruns of the builder from the same bound artifacts reproduce the record
byte-identically; within that day, #573 is recorded closed via PR #617
(merged 2026-12-13T06:39:53Z): the 40 core sub-issues
#535–#574 plus the 11 integration/data PRs cited in #48's body (#575, #577,
#578, #582–#588, #596) — 51 rows: **48 closed, 2 open (#571, #574),
1 blocked (#544)**. The #48 body fetched for this run still leaves boxes
unchecked for 19 gh-closed sub-issues (#541, #545, #548–#551, #558–#560,
#562, #564–#570, #572, #573); a draft checklist update for the lead to post after
merge is in `docs/agent-runs/2026-12-12-issue-574.md` (this issue does not
edit #48). Per-item evidence links are in the registry in the decision
record and in `m12_decision.RECONCILIATION_REGISTRY`.

**#49 referral:** any later product proposal arising from M12 outputs is
referred to #49. This decision authorizes no deployment, promotion or
product work.

## Verification

- Targeted: `tests/test_m12_decision.py` — 20 passed (verdict recomputation,
  hash-flip rejections, resealed tamper rejections for verdict/manifest/
  registry/deployment flag, enroll_go refusal, registry exact-set and
  counts, AST no-deployment/no-network guard, CLI roundtrip + refuse-overwrite).
- Subset (decision + preregistration + cohort + frozen-candidate): 128 passed.
- Full suite on the stacked base including these tests: 2,650 passed,
  4 skipped (stacked base excluding the new file: 2,630 passed, 4 skipped).
- ruff + format clean; mypy strict clean on the new module.
- Clean-copy import sim (copied `src/tests/pyproject` to a fresh tree):
  FS-free import succeeds and the decision tests pass there.
- Real CLI run binding the actual artifacts above produces
  `8813d7e5a0a8342e94e96d47df9e18d69378a8c14c1cca020ead458a687e84a0`
  byte-identically on rerun; overwrite is refused (exit 2). Programmatic
  diff vs the superseded `63d92804…` record is limited to registry row
  #573 (state/source/note), counts (47/3→48/2), and `decision_sha256`.

## Reproduce

```bash
PYTHONPATH=src /path/to/.venv/bin/python -m bil.evaluation.m12_decision \
  --manifest /tmp/bil573/prereg-rebuilt-573.json \
  --certified-manifest /private/tmp/bil572/prereg-repair2.json \
  --skipped-record /tmp/m12-cohort-573-skipped-trial.json \
  --candidate-evidence /private/tmp/bil571/evidence.json \
  --output /tmp/m12-decision-574-repair.json
PYTHONPATH=src /path/to/.venv/bin/python -m pytest tests/test_m12_decision.py -q
```

Output refuses overwrite and must stay under `/tmp` outside the repo; input
artifacts are read only. Missing artifacts fail closed (exit 2, no record);
no artifact is fabricated.
