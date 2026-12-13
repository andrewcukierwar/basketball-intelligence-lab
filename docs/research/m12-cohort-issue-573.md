# #573 — Sealed-forecast cohort collection and independent grading: skipped trial

Parent #48. Implementation: `src/bil/evaluation/m12_cohort.py`
(`m12-cohort-issue-573-v1`, scorer `m12-cohort-independent-scorer-v1`), tests
`tests/test_m12_cohort.py` (22 synthetic tests). Evidence class: enrollment
guard + skipped-trial record; all grading machinery is proven on
synthetic/rehearsal fixtures only.

**Headline: the trial is skipped, by design.** Acceptance criterion 2 of #573
states that if the #572 readiness decision bars enrollment, the reason is
documented as a skipped trial and passed to the final review (#574) *without
collecting forecasts*. That is the outcome here: the verified #572 decision is
`readiness_no_go`, the guard refuses collection before any receipt or output is
created, **zero forecasts were collected and zero dates were enrolled**, and
the only aggregate result published is the NO-GO itself. Nothing in this issue
weakens the guard, enrolls a window, or manufactures a candidate.

## Skipped-trial record (the actual outcome for this cycle)

Deterministic artifact (`build_skipped_trial_record` / CLI below), produced
from a manifest rebuilt with the actual #572 builder in this worktree
(see the drift note under Verification):

| Field | Value |
|---|---|
| Rebuilt manifest (`manifest_sha256`) | `4f701783fab51ad10a9606103270465682f21266d0e60221c7da6d6f44ae42c1` |
| Skipped-trial record (`record_sha256`) | `254543a762cd932d2056936f275b1786eec71e28e1110e0df9fd44e1aadfc2ce` |
| Record file SHA-256 | `ce3f23fe439a3d7dd27f802685e693f489db9b39528456af03b5d557ca3188a9` (`/tmp/m12-cohort-573-skipped-trial.json`) |
| Decision | `readiness_no_go` (`enroll: false`) |
| Forecasts collected / receipts written / dates enrolled | 0 / 0 / `[]` |

Missing prerequisites, verbatim from the verified manifest (identical list in
both the certified #572 record and this run's rebuild):

- `no_qualifying_challenger`
- `571 selection is null_insufficient_evidence: direct_game_trained and simulated both fail the >=1% relative and week-interval gates vs the ten-arm`
- `ten_arm_not_prospectively_ready`
- `no_live_2026_27_producer:arc,bpm_bpm2,current_pulse,darko_dpm,epm_v2,lebron,openrapm,pipm_classic,xpm`
- `ei_daily_conditionally_ready_only:refresh_config_equivalence_unconfirmed,refresh_source_resolution_retrospective,refresh_working_tree_not_clean`
- `matched_minutes_variant_not_prospectively_qualified`
- `the #542-#544 prospective minutes window has not been enrolled; no live T-30 availability producer is qualified for the ten-arm minutes variant`
- `sample_precision_inadequate_for_remaining_schedule`

Sample-precision numbers in the record are imported from #572
(`sample_size_plan`, cross-checked against the manifest block — not recomputed
divergently): **12,630** games required at the 0.05-point contract floor
(**1,627** at a 1% relative effect) vs a hard remaining-schedule upper bound of
**927**; adopted anchor `#570 pooled-Gold game-cluster direct_game_trained vs
ten-arm`; `precision_adequate: false`.

## Enrollment guard (design)

`collect_cohort(manifest, ...)` calls `assert_enrollment_allowed` **before any
directory or file creation**:

1. Production path (default): re-verify through #572 `verify_manifest`; require
   a non-synthetic `pin_source` (double-checked after verification) and a
   verified decision of exactly `enroll_go` with `enroll` true. Otherwise raise
   the typed `EnrollmentBarredError` carrying a machine-readable `reason`
   (`barred_code`, `decision`, verbatim `missing_prerequisites`, `pin_source`,
   `manifest_sha256`). A synthetic-fixture manifest is refused even when its
   stored decision claims `enroll_go` (#572 verify already caps synthetic
   fixtures at no-go; the guard converts that cap into `EnrollmentBarredError`
   with `barred_code: synthetic_fixture_capped_at_no_go` and double-checks the
   pin source). A tampered manifest fails verification and propagates —
   fail-closed, no artifact.
2. Test seam (never reachable from the CLI — there is no CLI flag for it):
   `synthetic_test_seam=True` requires a `pin_source == "synthetic_fixture"`
   manifest, checks only its canonical hash and stored `enroll_go` decision,
   and labels every output synthetic. It refuses real manifests. This is the
   only way the go-path machinery is exercised, in tests.

On a (hypothetical future) verified `enroll_go`, `collect_cohort` with an
explicit Monday-start window creates an append-only store (`enrollment.json` +
empty `receipts.jsonl`) under `/tmp`, refuse-overwrite, outside the repo.

## Sealed-receipt verification (machinery, synthetic-proven)

`make_sealed_receipt` builds hash-chained receipts (origin T−30 / deadline
T−25 derived from the scheduled tip using the imported #572 constants);
`verify_sealed_receipts` checks, per receipt: canonical hash + chain linkage,
origin/deadline equality, `origin ≤ generated ≤ frozen ≤ deadline`, freeze
strictly before the verified actual tip (verified #538 clocks override any
tip claimed on the receipt; unknown tip ⇒ rejected and preserved), model hash
in the manifest pin set, manifest pin equality, value ranges, and forbidden
market/outcome fields. The first valid freeze per (game, arm) stands; later
duplicates/corrections are rejected for scoring but preserved and counted.
Per-game fallback, missing-arm, correction, duplicate and late counts are
reported. Receipts can additionally be bound to #540 witness envelopes
(`witness_payload_for_receipt` + `verify_witness_envelope` via `open_receipt`):
the independently witnessed `seen` instant must equal `frozen_at` and the
envelope payload must match the receipt commitment. The append-only store
(`append_receipt`/`load_receipts`/`verify_receipt_store`) rejects tampered
lines by hash (tested, including a real openssl witness round-trip).

## Independent scorer (machinery, synthetic-proven)

`score_cohort` is a separate code path reading only the manifest, sealed
receipts and verified outcomes (via the #538 adapter
`outcomes_from_postgame_labels` / lazy `load_verified_outcomes`). An AST test
pins that this module imports no forecast-generation module (allowed bil
imports: #572 preregistration, #571 frozen-candidate constants, and lazy
#540/#538 loaders only). It reproduces the paired estimates and Monday
week-block intervals of the #572 scorer from the imported registered constants
(`CONTRACT_FLOOR_POINTS`, `MIN_REL_IMPROVEMENT`, `MIN_PAIRED_COVERAGE`,
`MIN_NONEMPTY_WEEKS`, bounds, 10 bins, coverage levels/quantiles, bootstrap
draws/seed 10,000/535 by default) — a test cross-checks delta-RMSE, week CIs
and paired relative improvement against `score_sealed_forecasts` exactly.
Also reported: whole-game sensitivity bootstrap, leave-one-game-out delta
range, per-arm calibration bins/Brier/log-loss, margin predictive coverage
when receipts carry quantiles/SDs (else an explicit not-reportable status),
deadline-slack latency, prespecified subgroup harms (the #570 safety-slice
flags plus explicit subgroup fields; empty honestly when absent), and playoffs
in a separate denominator.

Decision order mirrors #572 — **coverage first**, then failed verified
clocks, then sample precision (achieved paired n vs the manifest's required
games at the contract floor), then the per-contrast primary gates:
`inconclusive_insufficient_paired_coverage` →
`inconclusive_failed_clocks` → `inconclusive_inadequate_precision` →
`conclusive_primary_gates_pass` / `primary_gates_fail`. Inconclusive outcomes
still report every paired estimate; failed forecasts are preserved and listed
as protocol deviations, never dropped.

The scorer refuses production scoring on a barred manifest and before the
enrolled window's closing Monday-week ends (`WindowNotClosedError`), unless
explicitly labelled rehearsal mode on a synthetic-fixture manifest is in force
(`rehearsal=True` requires the synthetic seam). Secondary outputs are scored
only when the manifest registers them against a named control: on the current
manifest none is qualified (`development_only` / separate minutes experiment),
so the registry is honestly empty. Market diagnostics (#489) follow the
registered gate: quotes are scored only with `details` basis, captured
strictly before the verified actual tip, and a verified outcome — quotes
without verified clocks are counted and skipped with the reason recorded;
diagnostics are never in the primary selection.

Synthetic-fixture results (machinery proof only, never prospective evidence):
200-game perfect-candidate cohort reproduces the #572 contrasts exactly and
reports `inconclusive_inadequate_precision` (200 < 12,630-equivalent required
n on the fixture anchors); halving paired coverage flips the outcome to
coverage-first inconclusive; 5 failed verified clocks at 97.5% coverage flip
it to `inconclusive_failed_clocks`.

## What enrollment would require to open

The #572 handoff prerequisites, unchanged: (1) a qualifying challenger pinned
at the T−30 origin with independent reproduction; (2) live producers for all
nine retrospective-only ten-arm arms (or a separately registered comparator
decision) plus EI refresh equivalence; (3) a qualified live matched-minutes
producer respecting the #542–#544 separation; (4) a feasible precision plan
(≥12,630 paired games at the contract floor / ≥1,627 at 1% under the adopted
anchor); (5) a fresh sealed manifest, independently reviewed, with the
schedule denominator pinned before the first origin. Until all hold in a
verified `enroll_go` manifest, `collect_cohort` refuses — by construction,
not by convention.

## #574 handoff (inputs available now)

- The skipped-trial record above: manifest hash, verbatim missing
  prerequisites, imported sample-precision numbers, zero collected forecasts.
  This is the aggregate result for the cycle; there are no paired estimates to
  report because no cohort was enrolled.
- The guard/scorer machinery is ready for a future go cycle: receipt
  verification, witness binding, append-only store, and the independent
  scorer with coverage-first inconclusive encoding, all tested synthetically.
- **Pre-existing stack issue found during verification (not introduced here):**
  the certified #572 manifest file `prereg-repair2.json`
  (`7a50c1d3…`, decision `readiness_no_go`) no longer verifies against the
  stacked base (commit `a8f3ce5`): its pinned minutes-control source hash for
  `availability_calibration.py` is `e6796337…` while the committed file hashes
  to `e289aa90…`. The cohort CLI therefore fails closed on that exact file
  (exit 2, no artifact) rather than weakening verification. The artifact above
  was produced from a manifest rebuilt with the actual #572 builder on the
  current code (9.87 s), whose decision and missing-prerequisite list are
  byte-identical to the certified record. #574/lead should reconcile the
  minutes pin (rebuild/re-certify the #572 manifest, or amend the pinning
  rule) before any future enrollment relies on the certified file.

## Reproduce

```bash
PYTHONPATH=src /path/to/.venv/bin/python -m bil.evaluation.m12_preregistration \
  --data "$DATA_ROOT" --output /tmp/bil573/prereg-rebuilt-573.json \
  --per-season-days 2 --rehearsal-games 6 \
  --candidate-evidence /private/tmp/bil571/evidence.json
PYTHONPATH=src /path/to/.venv/bin/python -m bil.evaluation.m12_cohort \
  --manifest /tmp/bil573/prereg-rebuilt-573.json \
  --output /tmp/m12-cohort-573-skipped-trial.json
PYTHONPATH=src /path/to/.venv/bin/python -m pytest tests/test_m12_cohort.py -q
```

Output refuses overwrite and must stay under `/tmp`; the data tree is read only.
