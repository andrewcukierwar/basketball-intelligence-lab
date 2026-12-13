# #572 — Prospective comparison preregistration and forecast-freeze certification

Parent #48. Implementation: `src/bil/evaluation/m12_preregistration.py`
(`m12-preregistration-issue-572-v1`), tests `tests/test_m12_preregistration.py`.
Evidence class: preregistration protocol with retrospective rehearsal only. **No
prospective dates are enrolled by this study** (enrollment is #573, after a go
decision). The separate #170/#542–#544 minutes experiment keeps its own protocol
and clock; nothing here enrolls it or makes a minutes claim.

**Headline: readiness NO-GO.** Frozen manifest `7a50c1d3…80e6d2c517` (file
`prereg-repair2.json`, 32,797 bytes, SHA-256 `f1f8789c…45eabc23e2d`; real CLI
runtime 10.12 s) records `decision: readiness_no_go` with every prerequisite
except leakage structural checks failing on the evidence in hand. This
supersedes `3394595a…` (and before it `e99ad845…`) — see the repair addenda at
the end for exactly which fields moved at each step and why.

| Prerequisite for `enroll_go` | Status | Evidence |
|---|---|---|
| Qualifying challenger exists | **Fail** | #571 selection is `null_insufficient_evidence`; `direct_game_trained` (ΔRMSE +0.155, week CI [−0.035, +0.339], −1.09% relative) and `simulated` (+1.647, [1.052, 2.224], −11.67%) both fail the ≥1% and week-interval gates |
| Comparable on-time forecasts for every primary arm | **Fail** | #541: nine ten-arm members have no live 2026-27 producer (`retrospective_only`); `ei_daily` is `conditionally_ready` only, blocked by `refresh_config_equivalence_unconfirmed` (plus retrospective/dirty-tree refresh flags); the matched-minutes variant has no qualified live producer |
| Sample precision adequate for the remaining schedule | **Fail** | Requires 12,630 games at the 0.05-point contract floor (1,627 at a 1% relative effect); the hard upper bound on remaining 2026-27 regular-season games is 927 |
| Leakage checks pass | Pass (by construction) | Feature allowlist rejects every unknown/market/external name; tampered external fields do not change the manifest (tests below) |

Missing prerequisites recorded in the manifest, verbatim in substance:
`no_qualifying_challenger`; `ten_arm_not_prospectively_ready`;
`no_live_2026_27_producer:arc,bpm_bpm2,current_pulse,darko_dpm,epm_v2,lebron,openrapm,pipm_classic,xpm`;
`ei_daily_conditionally_ready_only:refresh_config_equivalence_unconfirmed,refresh_source_resolution_retrospective,refresh_working_tree_not_clean`;
`matched_minutes_variant_not_prospectively_qualified`;
`sample_precision_inadequate_for_remaining_schedule`. No candidate was
manufactured to fill the first row, and no reduced diagnostic is enrolled: the
only reduced claim available remains the #541 EI-only diagnostic, whose
disclaimer is inherited verbatim into the manifest: *"Reduced diagnostic only
(ei_daily alone). It cannot support a claim of beating the ten-arm M11 ensemble;
the full ten-arm reference remains the hurdle."*

## Frozen protocol

**Primary loss.** Final margin RMSE — `sqrt(mean((actual home-minus-away margin
including overtime − predicted margin)²))` on paired prospective games. Justification:
the contract's integrated game decision (#572–#574) names final margin RMSE as the
single primary game loss, and #571 applied the same loss to direct-vs-simulated
selection, so the prospective claim and the retrospective selection speak the same
metric. One primary claim per registration; everything else is secondary (below).

**Practical thresholds (against each of both controls separately).** A challenger
must, vs the full ten-arm reference *and* vs its matched-minutes variant: (1) reduce
margin RMSE on the point estimate by at least the contract floor of **0.05 points**
*and* at least `MIN_REL_IMPROVEMENT` = **1% relative** (imported from
`m12_frozen_candidate`, the #571 selection constant — the stricter union of the
two published thresholds, adopted deliberately); (2) have a Monday–Sunday Eastern
week-cluster 95% percentile interval (10,000 draws, seed 535) wholly below zero;
(3) reach **≥95%** of the expected schedule paired and verifiably scored across all
primary arms; (4) span **≥20 nonempty weeks**. Whole-game paired bootstrap is the
registered sensitivity, not the decision.

**Safeguards.** Win log-loss degradation ≤ 0.001 vs each control; |mean margin
error| ≤ 1 point; |home-win probability bias| ≤ 0.02. Frozen reporting: 10
equal-width win-probability calibration bins ([lo, hi), last bin right-closed;
per-bin n, mean probability, observed home-win rate), margin predictive-interval
coverage at nominal 50/80/90/95%, predictive quantiles 5/50/95, Brier, calibration
slope/intercept, and total MAE. A calibration improvement alone cannot rescue
the margin claim (contract).

**Clocks, origin, retraining.** Rating/pace inputs use the daily cutoff (midnight
America/New_York on game date D, strictly-before observations). The prospective
game forecast origin is frozen at **T−30** with freeze by **T−25** — the contract
Pregame clock and the #540 delivery clock (`origin ≤ generated ≤ freeze ≤ T−25`
and `freeze < witnessed actual tip`). This is a deliberate, labelled tightening
relative to #571's retrospective daily-cutoff examples: a future challenger must
be re-pinned at the T−30 origin before enrollment (another reason no candidate
can be carried over from #571). The T−30 availability snapshot feeds only the
matched-minutes variant's minutes; the minutes experiment itself stays separate
under #542–#544. Weights, heads, calibration and features are frozen for the
window (no refit); comparator arms keep only their own permitted daily snapshot
refits under frozen config/heads; any configuration change needs a fresh
registration and window. Simulation draws (control only, not selected) are pinned
at 1,000/game, seed 568. Compute caps are the contract's: 4 GiB peak aggregate
RSS, 120 s cold daily update, 240 s early-origin-to-sealed including controls
(60 s deadline slack).

**Schedule, scope, missing arms, stopping.** Denominator = every scheduled
regular-season game in the enrolled window from the independently timestamped
schedule snapshot pinned before the first origin; playoffs/play-in/exhibitions
are excluded from the primary denominator. Corrections: a same-ID revision known
by the origin governs that origin (first valid freeze stands); a post-origin tip/
team/orientation change invalidates the game but keeps it in the denominator;
cancelled/postponed-out-of-window stays in the denominator, out of paired
scoring; an in-window same-ID reschedule keeps its enrollment. A game missing a
primary arm's on-time forecast is excluded from that arm's pairs, counted in the
funnel with its reason, and counts against the 95% paired gate; below 95% the
result is inconclusive (no-go), with the supported-only set diagnostic only.
The window length is fixed at enrollment (the preregistered required weeks),
with no early stopping and no extension without a fresh registration; interim
monitoring is receipt counts only. **No window is enrolled here**: start/end are
null in the manifest, and the earliest permissible start is a Monday strictly
after independent review of the exact sealed version and after the last
inspected game date. Overlap exclusions (inspected, never eligible): #570 folds
(Gold 2023-24/2024-25, Silver 2025-26), the #571 300-game Gold-2024-25 stride, the
#568 40-game slice inside it, #541 rehearsal days and EI origins 2026-11-15/
2026-12-01, and #545 slices through the 2026-12-01 strict date — registered
`last_inspected_game_date: 2026-12-01`. #44 is preserved untouched.

## Sample size from paired development errors (derivation)

For per-game squared-error differences `d_i`, delta-RMSE ≈ `mean(d)/(2·RMSE_control)`,
so `SE(delta-RMSE) ≈ sd(d)/(2·RMSE·√n)` and each published paired interval gives
`sd(d) = width/(2·z₀.₉₇₅) · 2·RMSE·√n`. Required games for the 95% interval upper
bound to clear zero at 80% power: `n = ((z₀.₉₇₅+z₀.₈₀)·sd(d)/(2·RMSE·effect))²`
(ceil). Anchors (direct challenger vs ten-arm, the closest evaluated candidate):

| Anchor | n | Weeks | CI width (pts) | Control RMSE | Implied sd(d) | Req. @0.05 pt | Req. @1% |
|---|---|---|---|---|---|---|---|
| #571 week-cluster common set | 300 | 25 | 0.3740 | 14.118 | 46.67 | 8,576 | 1,076 |
| #570 Gold-2024-25 game-cluster | 1,225 | — | 0.2036 | 13.863 | 50.41 | 10,379 | 1,351 |
| #570 pooled-Gold game-cluster (**adopted, max SD**) | 2,455 | — | 0.1587 | 13.934 | 55.90 | **12,630** | **1,627** |

At full-season density (1,230 games / 26 assumed Monday weeks ≈ 47.3/week) the
adopted requirements are **267 weeks** at the 0.05-point floor and **35 weeks** at
1% — the week figure is density-dependent labelling; the game counts are the
binding quantities. Remaining-schedule bound: 1,230 − 303 preliminary 2026-27
games through 2026-11-30 (#541) = **927 games maximum**, and any window starting
after this registration (2026-12-12) is strictly smaller. Even the most optimistic
anchor's 1% requirement (1,076) exceeds 927, and at N=927 the adopted anchor gives
SE ≈ 0.066 points, i.e. ≈11.5% power at a true 0.05-point effect and ≈56% at a
true 1% effect (both below the 80% planning standard; the joint gate additionally
requires the estimate itself ≤ −0.05, at most 50% probable when the true effect
equals the floor). **Precision no-go recorded**, with achieved-width reporting
required instead of any extension of a future trial.

## Secondary claims (registered denominators; development-only)

All other outputs are development-only unless separately registered under the
generic gate (≥1% relative loss reduction, paired week upper bound < 0, ≤2%
relative increase in any prespecified safety slice, ≥95% paired coverage, ≥20
nonempty weeks overall and per required slice, positive control loss):

| Claim | Denominator | Metric | Controls | Status |
|---|---|---|---|---|
| Player line | eligible-roster + conditional-on-playing team-games | MAE per stat | #309 at matched minutes/pace | development-only |
| Pace | eligible team-games | MAE possessions/48 | prior/league rolling rates | development-only |
| Team factor rates | eligible team-games | abs. rate error/team-game | prior/league rates | development-only |
| Predictive rating | eligible player game-days | possession MSE on actual points | frozen possession ensemble | development-only |
| Minutes | separate #544 window | regulation-normalized minute MAE | #170 proportional, rolling | separate experiment, not enrolled here |

## Frozen manifest (contents and hashes)

The sealed manifest is content-addressed (`records_digest` over the canonical
encoding; any field or date change changes `manifest_sha256`). Real-build pins,
all computed from actual files/objects in this run:

| Pin | Value |
|---|---|
| Manifest (`manifest_sha256`) | `7a50c1d366019bf811c9e7f193308655466cc8cc4fdd13620869af80e6d2c517` |
| File SHA-256 / size | `f1f8789cc0bd7682670a8ab696876aabfd1cb5ae8806a6a03e00545eabc23e2d` / 32,797 bytes |
| #541 comparator manifest | `f29e478c…c79` (per-run; timing-free digest `fe182e9d…` reproduces) |
| Comparator pins / weights | `148eeb0c…3150f` / `fdfc9160…cf42e` |
| Freeze / report SHA-256 | `cd692f28…230f7` / `e2c3b383…aca4cb14` |
| Pace | 99.92825203252032 (frozen pin) |
| EI refresh config pin | `d68bcb1c…b655` (`EI_REFRESH_EQUIVALENCE_REASON` blocking) |
| Minutes control | #545 `availability-calibration-issue-545-v1` + #567 `m12-rotations-issue-567-v1` `deterministic_control`; source digest `fb9b47c7…d1d` |
| Scorer | `m12-preregistration-scorer-v1`, code SHA-256 `c43444cd…ccee29b` (repaired scorer; verify recomputes it from the module file) |
| Candidate evidence (#571 JSON) | SHA-256 `503fb704…f6c`, selection `null_insufficient_evidence` |

Also pinned: candidate identity **none** (#571 outcome, gate-4
`pending_external_reproduction`), both controls and their statuses, feature
allowlist, clocks, retraining policy, uncertainty draws (1,000/game, seed 568),
compute caps, inspected-window exclusions, and schedule/missing/stopping rules.
`verify_manifest` does **not** trust readiness-bearing fields from the manifest:
it requires candidate identity to match the #571 selection evidence, caps every
arm status at the code-owned producer-table ceiling (`ei_daily` can never exceed
`conditionally_ready` while its equivalence is unconfirmed, and the blocking
reason must remain present), pins sample anchors/bound and the
freeze/report/pins/weights/pace to module constants (freeze/report re-derived
from committed files when the loader is available), recomputes the scorer and
minutes-control file hashes, re-runs allowlist validation for leakage (no stored
flag is trusted), and requires enrollment to stay not-enrolled with null dates
and clocks/caps/retraining/schedule blocks to equal module constants. Synthetic
fixtures (`pin_source="synthetic_fixture"`) may carry fabricated pins but verify
refuses any `enroll_go` for them.

## Leakage proof (structural)

The builder rejects any feature not on the 8-field allowlist and any name
containing a forbidden substring (market, closing, quote(s), odds, moneyline,
bookmaker/sportsbook/betting, external-live/live-rating, outcome fields).
Tests pin this for `closing_spread`, `market_moneyline`, `external_live_*`,
`actual_margin`, `dk_odds`, etc. A tampered input mapping carrying
`closing_spread`/`external_live_rating`/`moneyline_odds` projects to the identical
allowlist (the identical manifest hash then follows near-tautologically — the
projection equality and the builder rejection are the real checks). The sole
external-derived inputs are the
frozen #349 pins inside the #541 comparator manifest — hashed before any window;
mutating them breaks the comparator digest and this manifest's hash, and no live
external rating or closing quote can enter a forecast or the selection. The
scorer (`score_sealed_forecasts`) reads only sealed receipts plus outcomes
supplied after close and rejects any receipt key containing a forbidden
substring (`closing_line`, `odds`, …) or an exact outcome key (tested; the
scorer itself only ever reads `margin_pred`/`win_prob`, so this makes the
registered claim true structurally rather than merely in effect). Scope note,
stated plainly: this proves live external/market/outcome
data cannot affect forecasts or selection *under this protocol*; the frozen
incumbent exports are pinned comparator identity under #541, not a live feed.

## Blind rehearsal (retrospective; proves machinery only)

Two bounded phases in the real CLI run (10.12 s wall):

1. **#540 delivery machinery, outcome-blind, simulated clocks** (6 fixture games):
   all 6 bundles admitted on time through witness sealing + independent reader
   (`admitted: 6`); fault pass recorded `missing 1, duplicate 1, unverifiable 1,
   invalid_correction 1, admitted 2`; partial-input bundles rejected; post-seal
   minutes scoring is deterministic on re-scoring (`scoring_reproduced` re-runs
   the same pure function over the same receipts — a reproducibility check, not
   independent rescoring). MAE vs synthetic actuals (fixture 0.0 **by
   construction** — the synthetic actuals are the fixture arm's own sealed
   minutes — proportional 0.267, rolling 3.875) are distances from that planted
   reference, not forecast skill. The external-field probe fields are never read
   by the scoring function (projection/determinism mechanics only). Fixture
   games/clocks are synthetic stand-ins — this phase proves receipts and scoring
   mechanics, not readiness of any arm (per #541).
2. **Bounded #541 prior-date comparator rerun** (2 game-days/season, 2023–2025):
   archived exports 6/6 successes for every arm; EI 2026 refresh 1 success
   (2026-11-15) and 1 recorded failure (`no_games_on_day`, 2026-12-01). Timing-free
   rehearsal digest `fe182e9d…ec2901`, reproducing the #541 statuses above. This
   is retrospective replay with then-visible exports; it does not cure the
   nine missing live producers.

Synthetic tests additionally pin rehearsal failure recording (reason codes kept,
never raised), scorer gate pass/fail on planted forecasts (now including the
≥20-week and safeguard gates, the true intersection paired count, substring
receipt rejection, and missing-day rejection), and every readiness branch at the
builder/`decide_readiness` level — a fabricated all-pass fixture reaches
`enroll_go` there solely to prove the logic, but `verify_manifest` refuses
`enroll_go` for any synthetic-fixture manifest, so it can never enroll anything.

## Limitations

- The no-go is overdetermined: any one of challenger, comparator readiness, or
  precision alone blocks enrollment for the remainder of 2026-27.
- Sample-size anchors are delta-method inversions of published intervals (normal
  approximation, no week-clustering design effect beyond the #571 week anchor);
  the adopted anchor is the most conservative direct-vs-ten-arm value, and the
  no-go survives even the most optimistic anchor. Caveat: the #570 anchors are
  game-cluster intervals while the decision gate is week-cluster; any positive
  within-week correlation would only *raise* the required n, so this caveat
  strengthens rather than weakens the precision no-go.
- The T−30 prospective origin differs from #571's daily-cutoff replay origin;
  carrying any future candidate across that change requires re-pinning (fresh
  registration rule), which the manifest records rather than assumes away.
- Re-running the real CLI reproduces the timing-free comparator digest but not
  the sealed manifest hash byte-for-byte, because the rehearsal block contains
  that run's timestamped sealed payloads (and the #541 comparator manifest hash
  carries its own run timings); `prereg-repair2.json` above is the certified
  record of this run.

## #573 handoff (what enrollment would require)

Enrollment may be reconsidered only when *all* of the following exist and are
pinned in a fresh sealed manifest, independently reviewed before its first origin:

1. A qualifying challenger at the frozen T-30 origin passing the #571-style
   computable gates on development replay, with gate-4 independent reproduction.
2. Live producers for all nine retrospective-only ten-arm arms (2026 pins,
   VARCHAR→int crosswalk, canonical writers per #541), **or** an explicit,
   separately registered comparator decision replacing the ten-arm hurdle;
   plus an explicit equivalence mapping for the EI refresh config
   (`d68bcb1c…`) to the frozen M11 pin if EI is to count as the frozen arm.
3. A qualified live matched-minutes producer that respects the #542–#544
   separation (its own enrollment remains separate).
4. A feasible precision plan: ≥1,627 paired games for 80% power at a 1% effect
   under the adopted anchor (≥12,630 at the 0.05-point floor) — i.e. a
   multi-season window or a formally amended stated effect; no extension of a
   started window.
5. Independent timestamping of the exact sealed version and schedule denominator
   before the first origin, with the window strictly after 2026-12-01 and after
   registration, and the scorer run only after window close.

## Repair addendum (independent review: one HIGH blocker + one should-fix)

The first version's `verify_manifest` re-derived readiness from manifest-internal
fields only, so a coherent multi-field reseal (flags + upgraded statuses +
inflated bound + recomputed sample block) verified as `enroll_go`, and single
resealed fields (origin clock, enrollment flag, freeze/scorer hashes) also
passed. Repaired in `verify_manifest`: candidate identity must match the #571
evidence outcome; arm statuses are capped at the code-owned
`default_ten_arm_statuses()` ceilings (EI ≤ `conditionally_ready` with its
blocking reason present); anchors/bound, freeze/report (loader-derived when
available, constants otherwise), comparator pins/weights, pace, enrollment
(not-enrolled, null dates), clocks, compute caps, retraining, schedule and
secondary blocks must equal module constants; scorer/minutes file hashes are
recomputed; leakage is re-run through allowlist validation rather than trusting
a stored flag; synthetic-fixture manifests are refused `enroll_go` on verify.
`test_verify_rejects_reviewer_multifield_reseal_attack` replicates the exact
review repro and now fails verification.

Scorer repairs (its pinned hash is part of the registration): paired count is
now the **intersection of game keys across all primary arms** (reviewer repro
reported 20/20 from 1 shared game; now 1/20 with coverage gate failing);
receipt rejection is by **forbidden substring** on keys (`closing_line`,
`odds`, …) plus the exact outcome denylist, making the registered claim true;
receipts without `day`/`week_monday` are rejected instead of silently week 0;
`passes_primary_gates` now also requires ≥20 nonempty weeks and the
log-loss/mean-error/home-win-bias safeguards on the paired subset.

**Hash move, exactly:** rebuilt manifest `3394595a…` differs from `e99ad845…`
only in `scorer/code_sha256` (`6f06df45…` → `6372c995…`: the scorer above is
the registered scorer, so its pin must move — the old manifest now correctly
fails verification), `rehearsal/delivery/process_peak_mib_at_attempt` (removed
by the timing-free projection), and the per-run digests
`sealed_payloads_digest`/`bundle_encoding_probe`/`comparator_manifest_sha256`
(timestamped rehearsal payloads; the timing-free comparator digest `fe182e9d…`
is unchanged). Every decision, protocol, sample-size and status field is
byte-identical; the decision remains `readiness_no_go` and verifies.

### Focused re-review repair (round 2: three should-fix gaps)

- **Candidate forgery (A):** verify now pins
  `selection_evidence_571.selected_candidate` to the code-owned #571 outcome
  `SELECTED_NONE` for non-synthetic manifests (the real #571 evidence file
  encodes `selection.selected_candidate = "null_insufficient_evidence"`; the
  extracted block differs from the module constant only in prose fields such as
  `source`, so the *outcome value* is pinned by constant — no evidence-file
  path is pinned in the manifest to re-extract from) and requires both evaluated
  candidates to record failing gates. A consistent four-field forgery
  (identity/label/qualifies/selected flipped together + reseal) is rejected
  (`test_verify_rejects_consistent_candidate_forgery`).
- **Readiness block equality (B):** verify now requires the **entire** readiness
  block to deep-equal the re-derived block (including `enroll` and
  `reduced_diagnostic.can_support_beat_m11_ensemble_claim`, which #573 may
  read). Resealed flips of either field are rejected.
- **Paired relative gate (C):** the scorer's relative-improvement gate now uses
  **paired-subset RMSEs** for both arms (new fields
  `paired_candidate_rmse`/`paired_control_rmse`; `required_reduction_points`
  likewise paired; the absolute floor was already paired via the week bootstrap
  delta). Reviewer fixture (tie on 300→200 shared games + 100 exact
  candidate-only rows) now fails with paired relative improvement 0% instead of
  reporting a full-arm illusion. Safeguards were already paired-subset and are
  unchanged. Also: `home_score`/`away_score` added to the forbidden receipt
  substrings (receipts carrying outcome-score keys are now rejected, matching
  the registered claim; the scorer still reads only `margin_pred`/`win_prob`).

**Hash move, exactly:** rebuilt manifest `7a50c1d3…` differs from `3394595a…`
only in `features/forbidden_substrings` and `scorer/rejects_receipt_fields`
(15 → 17 entries: `home_score`, `away_score` added), `scorer/code_sha256`
(`6372c995…` → `c43444cd…`: the paired-relative scorer fix is in the registered
scorer module, so its pin must move — the `3394595a…` record is superseded and
now correctly fails verification), and the per-run digests
`sealed_payloads_digest`/`bundle_encoding_probe`/`comparator_manifest_sha256`.
Every decision, protocol, sample-size and status field is byte-identical; the
decision remains `readiness_no_go` and verifies.

## Reproduce

```bash
PYTHONPATH=src /path/to/.venv/bin/python -m bil.evaluation.m12_preregistration \
  --data "$ROOT/data" \
  --output /private/tmp/bil572/prereg-repair2.json \
  --per-season-days 2 --rehearsal-games 6 \
  --candidate-evidence /private/tmp/bil571/evidence.json
PYTHONPATH=src /path/to/.venv/bin/python -m pytest tests/test_m12_preregistration.py -q
```

Output refuses overwrite and must stay under a temp directory outside the repo;
the data tree is read only.
