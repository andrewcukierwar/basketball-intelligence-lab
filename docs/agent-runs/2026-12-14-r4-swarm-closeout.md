# R4 swarm closeout — 2026-12-14

## Objective

Execute parent #635 (R4: test challengers to the ten-arm ensemble after M12)
child issues #636–#649 autonomously: parallel implementations in isolated
worktrees, sequential merges, lead review plus independent adversarial gate
(Opus 5.5 High; Gemini Neon High `antigravity/gemini-4-neon` during Opus quota
windows) and green CI on the exact head before every merge. No enrollment,
deployment, captures, or frozen-artifact changes (ADR-0051).

## Outcome

All 14 children closed. Every challenger hypothesis was tested under
earlier-only discipline and **rejected or withheld**; the ten-arm incumbent
(retained via `b2b_control` / box-prior / v1 weights / `pure39` fallbacks per
study) stands. Prospective verdict remains **NO-GO** (#649, six independent
grounds). One positive component result (#640 `logistic_roles` turnover
winner) is recorded as a separate later cycle per the roadmap, not folded
into selection #648.

| Issue | PR | Result |
|---|---|---|
| #636 A skill-fit repair | #652 | Shipped: past-only v2 fit (July-1 cadence), v1 byte-untouched; corrected folds ΔMSE −0.233/−0.159/−0.177 |
| #637 B panels + power | #651 | Shipped: 8/10 arms diagnostic-only (dev-tuned); controls re-selected pre-2021; feasible ≳0.20pt/season |
| #638 C live qualification | #650 | 0/10 qualified (EI `blocked_identity` hash-domain; nine `blocked_missing_producer`); rehearsal-only timing |
| #639 D ensemble/team-form | #653 | Retain `b2b_control`; stacks null, team-form harmful, placebos at parity |
| #640 E turnover benchmark | #656 | `logistic_roles` wins vs #555; trees do not beat linear logit at fixed information; downstream Δ −0.196 |
| #641 F FT exposure | #655 | ΔMSE ≈ −0.02 null → retain v1 weights; dated export pinned for downstream |
| #642 G portable defense | #657 | No portable claim (both anchors Holm 1.0; K0 vs box prior fails) |
| #643 H ARC placements | #659 | All placements harmful on dev folds despite in-sample-tuned scales → retain `none` |
| #644 I availability | #654 | Candidate worse (+0.54 MAE vs `pure39`); live claim withheld (0 verified rows) |
| #645 J talent simulator | #658 | Pilot inconclusive; budget gate refuses full run; deterministic means retained |
| #646 K embeddings/Deep Sets | #660 | No supported interaction (pure bilinear +0.04 null; gains were linear main effects) |
| #647 L sequence models | #661 | Within-game signal collapses at matched learner class (−0.0003); governing stop fires → not advanced |
| #648 M selection | #662 | NO CANDIDATE (earned blocks ∅; freeze-before-score proven) |
| #649 N prospective readiness | #663 | NO-GO ×6 grounds (no challenger; 0/10 qualified; matched-minutes missing; power infeasible ≤0.35pt; denominator unpinned; witnessed-tip unmet) |

Earlier swarm history (M12 studies #535–#630, decision record `8813d7e5…`)
is in `docs/agent-runs/2026-12-12-m12-swarm-day.md`.

## Key decisions and tradeoffs

- **Eligibility discipline from #637 propagated everywhere**: dev-tuned arms
  (xpm, darko, epm, lebron, arc) are `diagnostic_only`; only
  `pre_dev_constants` parents enter primary contrasts/Holm. This single rule
  shaped #639/#642/#643/#645/#646/#647/#648.
- **Matched-class controls matter**: #640 (trees vs linear logit) and #647
  (`count_last_lgbm`) showed apparent nonlinear/order gains collapse when the
  simpler model gets the same learner class. Headline claims were narrowed
  to what paired head-to-head contrasts support.
- **Negative results shipped as completions** with machine-readable verdicts;
  no candidate was manufactured at selection (#648) from null/harmful blocks.
- **Gate hierarchy under quota pressure**: Opus 5.5 High primary (gates for
  #650, #651, #652, #653, #654, #655, #657, #658, #659, plus #661/#663 focused
  re-reviews after its 03:50 ET reset). Gemini Neon High gated #656 (all
  rounds), #660 (initial REQUEST CHANGES + focused re-review; PR body
  template anticipated Opus), #661 initial (REJECT B1–B5), #662 (no blockers),
  and #663 initial review, during Opus 5-hour quota windows (resets published
  in errors). No merge ever lacked an adversarial verdict or green CI on the
  exact head; after each merge the next PR was branch-updated with
  owned-files byte-identity verified vs the cleared head.

## Discoveries (adversarial reviews repeatedly caught real defects)

- #636 loader admitted unflagged/late/unpinned rows (fail-open) — fixed strict.
- #637 parents tuned on the scored folds marked `eligible`; pace constant
  derived in-fold; control config picked post-hoc — all repaired.
- #638 heads/weights "identical" check was tautological; input-ID test
  circular — replaced with consumed-digest comparison + independent pin.
- #639 power block wired to wrong controls; single-draw placebos at favourable
  seed; α harm was update-size, not persistence absence.
- #640 no tree-vs-logit head-to-head; "equal cost caps" unimplemented;
  downstream overstated.
- #641 opening-day ratings leaked future rosters (250 export rows) —
  removed, export re-pinned 221,450 rows; broader-count sentinel bug fixed.
- #642 K0 "box anchor" was actually corrected BIL; supported/full splits
  missing — rebuilt vs `prior_def_per100`, 2021 marked inconclusive.
- #643 ARC scales/EBV settings were tuned on the scored dev folds —
  disclosed; harm holds *despite* in-sample tuning.
- #644 frozen #39 excluded from paired comparison — `pure39` became strongest
  control/fallback; candidate gap restated +0.54.
- #645 sampled rotations centred on reference roster R, not today's roster T
  (corr(E,W) ≈ −0.99) — contrasts confounded; budget gate lacked MCSE floor;
  advancement label skipped decision rule 2.
- #646 v1 skill fit reintroduced the #636 future-target leak in nested
  selection; undisclosed linear main effects inside "bilinear" arm;
  single-seed dead-ReLU collapse.
- #647 transfer window off-by-one season (2022–23 never scored); BOS clock
  leaked first-event timestamp (+11.8s); horizon sign double-negative;
  ARC comparator 5× attenuated (mean vs sum) on unpaired universes.
- #648/#649 freeze-order and SHA-pin enforcement verified by tamper replay
  (dead #637 pin in #649 caught and enforced).

Recurring lesson (again): verify in clean-archive **and** pip-installed
layouts — checkout-only runs masked CLI guard bugs in #639/#644 (fixed
fail-fast, layout-independent tests adopted swarm-wide).

## Verification (final state)

- Every merged PR: lead-run targeted tests + adversarial gate + hosted CI
  (`Python quality and tests`) green on the exact merged head.
- Full-suite counts recorded on most PR heads (2,796–3,029 passed, 6 skipped,
  as main grew). Exceptions: the #649 repair head was not full-suite rerun
  locally (32 targeted + 95 subset tests passed; its 3,029 count is
  pre-repair), and #647's full-suite count (2,984) is in the implementer
  return message, not committed in its handoff. Hosted CI
  (`Python quality and tests`) passed on every merged head regardless.
- All evidence artifacts are external (`/private/tmp/...`, SHA-pinned in
  committed docs/evidence JSONs); frozen modules/artifacts byte-untouched
  (verified per-PR by diff).
- #635 closed with summary comment; #636–#649 all CLOSED.

## Remaining open issues (disposition)

- **Documented-blocked (external prerequisites)**: #544 (witnessed stints,
  receipts, registration review, enrollment authorization), #486
  prospective path (no 2026–27 capture receipts on disk), #492/#502 Era-1
  (maintainer pilot #502 must run captures; agents must not).
- **Open by design**: #48 (M12 validation umbrella; stays open per its
  falsification rule — untested claims remain open).
- **Pre-existing carryovers outside R4 scope** (untouched by this swarm):
  #524, #489 (M12-Data in progress), #501, #483, #283, #266, #240/#224,
  #212, #170, #165, #159, #133, #55, #49 (M13), #44 (shadow test).
- **Next authorized steps if pursued**: #640 winner downstream placement is
  a separate later cycle (#648 scope note); any prospective trial requires
  #649 NO-GO grounds lifted (eligible challenger, live-qualified controls,
  feasible power) plus separate authorization. Nothing is enrolled.

## Failed approaches worth remembering

- Post-hoc placebo expectation rewriting (#640) and "clean contrast" ladder
  confounding (#645) — both caught by adversaries; protocol history must be
  recorded verbatim, revisions labelled post-hoc.
- Single-seed neural claims (#646) and single-draw placebos (#639): seed
  distributions are part of the estimand.
- Scratch-only reproduction harnesses (#636): commit the rerun script or the
  numbers are not reproducible evidence.
