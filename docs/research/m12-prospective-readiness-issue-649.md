# #649 — Prospective readiness and power for a new two-control trial: NO-GO

**December 14, 2026 · Readiness decision only · no enrollment, no registration,
no live captures · previous #574 NO-GO stands**

Module: `src/bil/evaluation/m12_prospective_readiness.py`
(`bil.evaluation.m12_prospective_readiness`, version
`m12-prospective-readiness-issue-649-v1`). Tests:
`tests/test_m12_prospective_readiness_649.py` (25 synthetic tests).
Sealed evidence (outside the repo, exclusive-create):
`/private/tmp/bil649-final/evidence.json`, file SHA-256
`3a12444a304823353005844ff40852562c9f8cad26e4643cf30f4cbf10acd065`,
readiness (canonical) SHA-256
`a3a0661d9271aeadca353615175c0895350814a7460f9f52b90300cd58e80423`,
module SHA-256 `034f05e8f75c25f3b8901c1087d61ef1ce5d8017741e080f749fe51e4ca55816`,
runtime 1.14 s; a seeded rerun is byte-identical.
Predecessor modules (#572, #573,
#574, #637, #638, #648) are imported, never edited; frozen artifacts are
byte-identical (ADR-0051). #44/#544 are unchanged.

**Verdict: NO-GO. Register nothing.** Six independent grounds each suffice
alone; the first three are missing-prerequisite failures, the fourth is
power infeasibility within the current remaining schedule, the fifth is an
unpinned schedule denominator, the sixth is rehearsal-only evidence.

| # | Ground (code) | Blocks because |
|---|---|---|
| 1 | `no_eligible_challenger` | #648 selection is `None` (no earned block, no combination) — the exact independently reproduced finalist prerequisite fails by construction; no finalist is manufactured |
| 2 | `live_controls_not_qualified` | #638 qualifies **0/10** arms (EI `blocked_identity`, nine `blocked_missing_producer`), recomputed from primitives by import |
| 3 | `matched_minutes_control_missing` | matched-minutes ten-arm withheld (no eligible full-season vintage, no challenger minutes vector) — mandatory control missing |
| 4 | `power_infeasible_within_remaining_schedule` | no plausible effect ≤0.35 pt delivers an 80% joint pass within the current remaining-schedule estimate under the analytic anchor **and** both empirical actual-paired-error series (binding governs) |
| 5 | `schedule_denominator_not_currently_pinned` | last dated denominator source is the #541 crosswalk through 2026-11-30; the 927-game bound is stale provenance, explicitly not reused as current |
| 6 | `witnessed_tip_prerequisites_unmet_rehearsal_only` | only archived/synthetic offline rehearsal exists; witnessed actual tips, independent denominator/prediction timestamps and live final labels are unmet |

Only a GO could propose a separately authorized registration after inspected
dates. This record creates no registration; §Conditional annex below is a
NOT AUTHORIZED template for the record only.

## STEP 0 — hashes and derivation inputs reproduced (exact)

All values below were recomputed in this worktree from the sealed artifacts
through the imported verifiers (fail-closed); nothing is trusted from stored
verdict strings.

| Artifact | Pin (exact) | Reproduction |
|---|---|---|
| #648 freeze manifest file / content | `ce759378c2e9d48b4bce9061a4bf5a35ddf9a6871eb612a5b137adc776a425ff` / `3cadb869e0b44ac994cf329157e9b3f9178f6be409dbc040f29dd91bfa9864c7` | `verify_freeze_manifest(expected_candidate=None)` returns the content hash; committed candidate `null`, frozen 2026-12-14T08:19:43Z |
| #648 sealed evidence file / module | `c75a4698b9c34337d49034f2c0b80c0b47cac38766cba5e07f4bd76bb42f737d` / `f7311966c131398e361684c243ff020a4abf589f7a247a287907b092f5d49950` | `dev_selection.selected_candidate = None`, `earned_blocks = []`, combination `null`; module file hash matches the in-evidence pin |
| #638 evidence (canonical seal) | `37dfcca18e1010ac4a8a350e2f9797cfca59e77910010d918ad26ef72d0536ae` | `read_evidence` recomputes the digest; file `cb4ffbdf…` (124,565 B); 0 qualified |
| #572 rebuilt manifest / file | `4f701783fab51ad10a9606103270465682f21266d0e60221c7da6d6f44ae42c1` / `087f03d4bd94798b76246d4f11a46c84c16db53f604529da6d316946b1d7018f` | `verify_manifest` passes, `readiness_no_go`, `enroll: false` |
| #572 certified manifest / file (superseded) | `7a50c1d366019bf811c9e7f193308655466cc8cc4fdd13620869af80e6d2c517` / `f1f8789cc0bd7682670a8ab696876aabfd1cb5ae8806a6a03e00545eabc23e2d` | canonical digest reproduces; full verification fails **only** at the known stale minutes-source pin (`e6796337…` vs current `e289aa90…`, the documented six-field drift) — fail-closed, not weakened |
| #573 skipped-trial record / file | `254543a762cd932d2056936f275b1786eec71e28e1110e0df9fd44e1aadfc2ce` / `ce3f23fe439a3d7dd27f802685e693f489db9b39528456af03b5d557ca3188a9` | canonical digest reproduces; 0 forecasts, 0 receipts, `dates_enrolled = []`, bound to rebuilt manifest `4f701783…` |
| #574 decision record | `8813d7e5a0a8342e94e96d47df9e18d69378a8c14c1cca020ead458a687e84a0` | `verify_decision` passes; primary verdict `inconclusive_no_go`, no adoption/deployment |
| #637 panel evidence file | `de9d00e56cc2e6b476878fa4dc05ee9d0d1c9b9da561f89acdf41e22d020733d` | dev empirical scan source (seed 535, stored 1,500-draw cells) |

Power-derivation inputs (imported #572 `sample_size_plan`, recomputed):

| Anchor | n | CI width (pts) | Control RMSE | Implied sd(d) | Req. @0.05 pt | Req. @1% |
|---|---|---|---|---|---|---|
| #571 week-cluster common set | 300 | 0.374046 | 14.117640 | 46.666 | 8,576 | 1,076 |
| #570 Gold-2024-25 game-cluster | 1,225 | 0.203636 | 13.863157 | 50.412 | 10,379 | 1,351 |
| #570 pooled-Gold game-cluster (**adopted max-SD**) | 2,455 | 0.158677 | 13.934452 | **55.896144** | **12,630 (267 wk)** | **1,627 (35 wk)** |

Roadmap planning illustration anchors (for reviewer cross-check): sd 55.90,
control RMSE 13.934; at 1,230 games SE ≈0.0572, 80% one-control effect
≈0.187, 90% ≈0.213 (recomputed by the imported `analytic_illustration` and
pinned in tests). Fixture actual paired-error SDs recomputed from the #536
fixture: ten-arm vs `projected_team_daily` sd(d)=70.912, vs
`projected_darko_dpm` sd(d)=54.704 (n=2,455 Gold regular, 50 weeks).

## Promotion thresholds (fixed, quoted not claimed)

> "Only an untouched prospective test after N and separate authorization can
> justify a game replacement. Against the full ten-arm incumbent and its
> matched-minutes version separately require a reduction
> ≥max(0.05 points, 1% of control margin RMSE), upper 95% paired week bound
> <0, ≥95% paired and verifiably scored schedule coverage, ≥20 nonempty
> weeks, the preregistered sample and no >2% relative loss increase on a
> required safety slice. Limit win log-loss degradation to 0.001, absolute
> mean margin error to 1 point and absolute home-win probability bias to
> 0.02. Require independent reproduction."

(#648 `PROMOTION_RULE` / roadmap decision rule 4, imported verbatim into the
record.) Against the adopted control RMSE 13.934452 the per-control floor is
`max(0.05, 0.139345) = 0.139345` points before the interval term binds.

## Parity matrix (recomputed from pinned #638 primitives)

Rights and parity gaps are **recomputed** through the imported #638
`rights_posture` / `parity_gaps`; verdicts are recomputed from
producer/identity primitives and cross-checked against the imported
`overall_verdict`. Any drift fails closed. Latency is the archived-replay
measurement where a path ran (adapter loading excluded), never a live
producer measurement.

| Arm | Verdict | Live producer | Rights: permitted / tier | As-of: end season / max / live-2026 | Config: frozen → live (equal) | Latency (archived replay) | Owner |
|---|---|---|---|---|---|---|---|
| epm_v2 | blocked_missing_producer | no | None (unassessed) / gold_or_silver_primary_required | 2025 / 2026-07-01 / no | `0745cf52…` → None (None) | measured_archived_replay, 0.00127 s | `bil.models.epm.v2_validate` |
| ei_daily | **blocked_identity** | yes (refresh) | True (private only) / silver_preliminary | 2025 / 2026-04-12 / **yes** | `b3cf2c9c…` → `d68bcb1c…` (**False**) | measured_adapter_and_rehearsal, 0.00059 s | `bil.models.ei_2027_silver_refresh` |
| darko_dpm | blocked_missing_producer | no | None / primary required | 2025 / 2026-04-12 / no | `b3cf2c9c…` → None (None) | measured_archived_replay, 0.00115 s | `bil.models.darko.validation` |
| lebron | blocked_missing_producer | no | None / primary required | 2025 / 2026-04-12 / no | `cae322cb…` → None (None) | measured_archived_replay, 0.00128 s | `bil.models.lebron.validation` |
| openrapm | blocked_missing_producer | no | None / primary required | 2025 / 2026-06-13 / no | `dd02b9c9…` → None (None) | measured_archived_replay, 0.00107 s | `bil.models.openrapm.reference` |
| pipm_classic | blocked_missing_producer | no | None / primary required | 2025 / 2026-04-12 / no | `0b15f438…` → None (None) | measured_archived_replay, 0.00104 s | `bil.models.pipm.rating` |
| bpm_bpm2 | blocked_missing_producer | no | None / primary required | 2025 / 2026-04-12 / no | `7a81b93b…` → None (None) | measured_archived_replay, 0.00103 s | `bil.models.bpm.rating` |
| xpm | blocked_missing_producer | no | None / primary required | 2025 / 2026-04-12 / no | `a0b5c239…` → None (None) | measured_archived_replay, 0.00109 s | `bil.models.xpm.rolling` |
| current_pulse | blocked_missing_producer | no | None / primary required | 2025 / 2026-04-12 / no | `4177908b…` → None (None) | measured_archived_replay, 0.00106 s | `bil.models.pulse.rolling` |
| arc | blocked_missing_producer | no | None / primary required | 2025 / 2026-06-13 / no | `33abced2…` → None (None) | measured_archived_replay, 0.00104 s | `bil.models.arc_loki.validation` |

EI detail: method fields match (W2, ridges 8000, SPM pin/origin/manifest),
but the digests are incommensurable — the frozen pin `b3cf2c9c…` is the
shared M9.6 archive-*file* hash (also `darko_dpm`'s), while the live refresh
digest `d68bcb1c…` hashes manifest config+parents+version. No mapping exists
in code/data; inventing one would alias EI to DARKO's hash. EI remains the
#541 `conditional_diagnostic_only` reduced diagnostic, never the frozen arm.

| Forecast | Status | Why |
|---|---|---|
| challenger | **no_candidate** | #648 `selected_candidate = None`; no config/minutes/producer to seal; independent reproduction impossible |
| full ten-arm reference | **not_qualified (0/10)** | table above; `full_reference_qualified = false` recomputed |
| matched-minutes ten-arm | **withheld** | no eligible full-season vintage (fixture stores own-projected + oracle actual-minutes arms, never a ten-arm ensemble on a challenger's minutes); #638 proved wiring on a sampled day only; with no candidate there is no minutes vector to match |

## Offline rehearsal assessment (labelled rehearsal ONLY)

Clock rule (imported #572 constants): origin T−30 ≤ generated ≤ frozen ≤
T−25 **and** frozen strictly before witnessed actual tip. The #638 battery
(clean 15/15 admitted; revision/duplicate/missing/lost-receipt/earlier-tip
each lose exactly 1 game; restart recovers byte-identical) ran on archived
exports + synthetic delivery machinery with local clocks. Rehearsal budgets
were inside caps (cold ≈5.45 s ≤120 s, seal ≈3.80 s ≤240 s, RSS ≈1.02 GiB
≤4 GiB) — but those measure the archived loader + synthetic delivery on this
host, not live production. Live prerequisites recorded **unmet**, not waived:
independent denominator timestamp, independent prediction timestamps,
witnessed actual tip, live corrections, unknown VARCHAR→int identities
(nine arms), reliable final labels, live-producer latency. No live captures
were taken for #649.

## Remaining schedule (current-date derivation; 927 is stale)

Basis stated exactly: decision date **2026-12-14**; last dated source is the
#541 preliminary crosswalk carried by #572 (**303 games through
2026-11-30**); full season 1,230 games; #572 density assumption 26
Monday–Sunday weeks ⇒ **47.3077 games/week** (labelled assumption).

| Quantity | Value |
|---|---|
| Stale hard upper bound at source date (1230 − 303) | 927 — provenance only, **not current** (issue forbids reusing it as current) |
| Elapsed source → decision | 14 days = 2.0 weeks ⇒ expected 94.62 games elapsed |
| **Current remaining-games estimate** | 927 − 94.62 = **832.38 (floor 832)** |
| **Current remaining-weeks estimate** | **17.60 weeks (floor 17)** — below the ≥20 nonempty-week gate |

Uncertainty: at 40–55 games/week the week estimate spans ≈15–21 weeks, so
the week reading is density-sensitive — but no dated denominator after
2026-11-30 pins any figure (ground 5), and the game-count bound binds at
plausible effects regardless (§Power). Every feasibility comparison below
uses the 832-game / 17.6-week current estimate, never 927.

## Power (actual paired errors, fixed thresholds, receipt losses)

Planning effects vs the stronger control: contract floor 0.05 pt, 1%
relative (0.139345 pt at RMSE 13.934452), and larger plausible effects
0.20 / 0.30 / 0.35 pt (0.35 = roadmap one-season planning-target
neighbourhood; larger effects have no supporting evidence — best dev
candidate Δ was −0.016 pt and the standing direct deficit is +0.159 pt).
Challengers in both empirical series are the imported #637 labelled
proxy-series error-scaling hypotheticals over **actual** paired errors —
not candidates (none exists).

### Analytic (adopted #572 anchor, sd(d)=55.896, RMSE=13.934452, at n=832)

SE = 0.0695; gate g = max(0.05, 0.1393, 1.96·SE) = 0.1393; required effect
for 90% one-control (union-bound 80% joint) = **0.2285 pt**.

| True effect (pt) | Req. games (CI-only, 80% 1-control) | Req. weeks @full density | P(pass 1 control) | Joint union lower bound |
|---:|---:|---:|---:|---:|
| 0.05 (floor) | 12,630 | 267 | 0.099 | 0.000 |
| 0.1393 (1%) | 1,627 | 35 | 0.500 | 0.000 |
| 0.20 | 790 | 17 | 0.808 | 0.617 |
| 0.30 | 351 | 8 | 0.990 | 0.979 |
| 0.35 | 258 | 6 | 0.999 | 0.998 |

Reading: the CI-only column alone looks feasible at 0.20+, but the **joint**
gate (point ≥ floor **and** week-interval < 0 vs **each** control) needs
90% per control by the union bound — at n=832 that requires a true effect
≥0.2285 pt (analytic, equal-scale optimistic approximation; the
matched-minutes SD is unknown because the vintage is withheld).

### Empirical (week-resample joint passage over actual paired errors)

Fixture series (#536 Gold actual errors; ten-arm vs team_daily scale proxy,
darko proxy; 1,000 draws/cell this run, seed 535, 49.1 games/week).
**Control B here is a labelled scale/dependence proxy, NOT the withheld
matched-minutes control** — any feasibility claim for the real joint test
would additionally need the missing vintage itself.

| Effect (pt) | 20 wk joint | 26 wk joint | First ≥80% joint | Games at first-80% | Fits remaining (832 / 17.6 wk)? |
|---:|---:|---:|---:|---:|---|
| 0.05 | 0.038 | 0.036 | none in grid | — | no |
| 0.20 | 0.837 | 0.902 | 20 wk | 982 | **no** (982 > 832; 20 > 17.6) |
| 0.30 | 0.992 | 0.999 | 20 wk | 982 | **no** |
| 0.35 | 0.998 | 0.999 | 20 wk | 982 | **no** |

Dev series (stored #637 cells; b2b stronger base vs prior-only, epm proxy;
49.19 games/week; grid max effect 0.30 — no 0.35 cell exists to claim):

| Effect (pt) | 20 wk | 26 wk | 52 wk | First ≥80% joint | Games | Fits remaining? |
|---:|---:|---:|---:|---:|---:|---|
| 0.05 | 0.071 | 0.078 | 0.113 | none | — | no |
| 0.10 | 0.149 | 0.162 | 0.274 | none | — | no |
| 0.20 | 0.428 | 0.516 | 0.798 | none (52 wk = 0.798 < 0.80) | >2,558 | **no** |
| 0.30 | 0.715 | 0.831 | 0.983 | 26 wk | 1,279 | **no** (1,279 > 832; 26 > 17.6) |

Binding conclusion: **no plausible effect is feasible within the current
remaining schedule in the binding (dev) series, and none fits the remaining
games/weeks even in the optimistic fixture series.** A multi-season window
would be a different, separately authorized registration against a future
dated denominator — it cannot rescue readiness on today's record, and the
80% joint-pass requirement is explicitly not met for any defensible
effect+schedule available now. (Null check: 0.0-effect joint ≈0.000–0.029
in both series.)

### Receipt-loss sensitivity (required paired = 1,627 at the 1% effect)

| Loss rate | Provenance | Paired coverage | ≥95% gate | Required scheduled | Fits 832? |
|---:|---|---|---|---:|---|
| 0.00 | scenario | 1.000 | pass | 1,627 | no |
| 0.02 | scenario | 0.980 | pass | 1,661 | no |
| 0.05 | scenario | 0.950 | pass (exact) | 1,713 | no |
| **0.0667 (1/15)** | **#638 single-failure variants (14/15)** | **0.933** | **fail** | 1,744 (moot: gate fails) | no |
| 0.10 | scenario | 0.900 | fail | 1,808 (moot) | no |

A lost receipt removes the whole game bundle and counts against coverage.
One #638-style failure per 15-game slate sustained at that rate already
fails the coverage gate at any sample size. No prospective empirical loss
rate exists (#573 collected zero), so losses are rehearsal-observed +
labelled scenarios only. The imported simulator's coverage parameter is a
structure gate; loss thinning is modelled here analytically (gate +
scheduled-games inflation), stated as a limitation.

## Decision logic

GO requires ALL of: eligible independently reproduced challenger, both
controls live-qualified (matched-minutes vintage present), a feasible ≥80%
joint-pass case at a plausible effect within the remaining schedule,
a currently pinned dated denominator, and live witnessed-tip prerequisites.
Each is false on this record (grounds 1–6 in the sealed record, every input
hash/derivation above reviewer-verifiable from the bound artifacts).
Synthetic fixtures are capped at NO-GO in `verify_readiness_record` even if
every power cell is artificially feasible (tested).

## Conditional annex (NOT AUTHORIZED — template only, no registration created)

For the record, a future GO would still need a separately authorized
registration specifying: one primary claim (final margin RMSE reduction vs
**each** control); both controls; schedule denominator pinned from an
independently timestamped snapshot before the first origin; eligibility
(expected-schedule funnel with reasons, playoffs separate); cadence (daily
midnight-ET cutoff, T−30 origin, freeze by T−25 strictly before witnessed
tip, frozen weights/heads); fixed stopping (preregistered weeks/games, no
early stopping, **no interim outcome access, no extension**); hashes
(challenger/control/schedule/scorer/manifest pins re-derived then); grader
(independent receipt+outcome scorer, no generation calls); harm slices
(≤2% relative per required slice, support prechecked) and safeguards
(log-loss ≤0.001, |mean error| ≤1, |home-win bias| ≤0.02). The sealed
record carries this as `conditional_annex_not_authorized` with
`authorized: false`, `registration_created: false`; the verifier rejects
any flip. #44 and #544 remain separate and untouched.

## Limitations and deviations

- Bounded compute, stated: analytic tables are closed-form imports; the
  fixture empirical scan is 4 effects × 2 week-grids × 1,000 draws over the
  pinned fixture arrays (1.14 s total CLI); the dev scan reuses stored #637
  cells (1,500 draws) instead of refitting panels. No predecessor refit is
  claimed beyond the STEP-0 recomputations above.
- Matched-minutes actual paired errors do not exist; the fixture series'
  second control is a labelled proxy and the analytic second control
  borrows the ten-arm scale (optimistic). Both choices favour feasibility,
  and the verdict is still NO-GO — the honest direction of the bias.
- Remaining-schedule figures are pro-rata estimates on the #572 density
  assumption with the uncertainty stated; the denominator-after-2026-11-30
  absence is itself ground 5.
- Plausible-effect cap 0.35 pt is a judgement anchored to the roadmap
  planning target; effects above it are neither evidenced nor needed for
  the verdict (even 0.35 fails on games/weeks in both series).
- Receipt-loss thinning is analytic/gate-level (see limitation above);
  #638/#573 provide no prospective loss rate.
- Dev folds are previously inspected (retrospective); Gold/Silver exposed;
  nothing here tunes, selects or claims superiority on inspected games.

## Verification

- Targeted: `tests/test_m12_prospective_readiness_649.py` — **25 passed**
  (power known-values, joint-pass both-controls logic, receipt-loss gate,
  schedule derivation, manifest/hash fail-closed incl. resealed tampering,
  synthetic GO-cap, refuse-overwrite, layout-robust CLI guards in both
  layouts, missing-input CLI exit 2).
- Subset (649 + decision + preregistration + cohort + live-qualification +
  challenger-selection + panels): **220 passed**.
- Full suite: **3029 passed, 6 skipped** (2 unrelated pre-existing
  warnings in `test_skill_bundle.py`).
- `ruff check` + `ruff format --check` clean on touched files; `mypy
  --strict` clean on the new module.
- Clean-copy sim (copied `src/tests/pyproject` to a fresh tree): 25 passed.
- Installed-layout check: wheel built with `uv build`, installed to a fresh
  target; import resolves to the installed package and the 25 tests pass
  there (cwd outside the repo).
- Real CLI: sealed run above; seeded rerun byte-identical and second write
  to the same output refused with exit 2. Origin/main was
  fetched and merged before final verification (merge `7c63fc2`); all
  predecessor pins unchanged by the merge.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.evaluation.m12_prospective_readiness \
  --manifest-648 docs/research/m12-challenger-selection-issue-648-manifest.json \
  --evidence-648 /private/tmp/bil648-final/evidence.json \
  --live-638 /tmp/m12-638-evidence-repair1.json \
  --manifest-572 /private/tmp/bil573/prereg-rebuilt-573.json \
  --record-573 /tmp/m12-cohort-573-skipped-trial.json \
  --decision-574 /tmp/m12-decision-574-repair.json \
  --evidence-637 /private/tmp/bil637-repair/panel-evidence.json \
  --fixture /private/tmp/bil570/reference-v1 \
  --output /private/tmp/bil649-final/evidence.json
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_prospective_readiness_649.py -q
```

Output refuses overwrite, uses exclusive-create, and must stay outside the
repository (guard fires before any input loading, in both source and
installed layouts). Input artifacts are read only; pinned-hash drift fails
closed with exit 2 and no record.
