# #573 — Sealed-forecast cohort collection and independent grading: skipped trial

Parent #48. Implementation: `src/bil/evaluation/m12_cohort.py`
(`m12-cohort-issue-573-v1`, scorer `m12-cohort-independent-scorer-v1`), tests
`tests/test_m12_cohort.py` (31 synthetic tests). Evidence class: enrollment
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
tip claimed on the receipt; unknown tip ⇒ rejected and preserved), the
**per-arm** model pin (`expected_model_pin`: challenger→#571 evidence digest,
ten-arm→comparator pins digest, matched-minutes→minutes-control digest;
cross-use and scorer/manifest hashes are rejected as forecast pins), manifest
pin equality, value ranges, and forbidden market/outcome fields. The first
*valid* freeze per (game, arm) stands — an invalid receipt does not consume
the slot, so a valid correction may still admit; duplicates/corrections after
a valid freeze are rejected for scoring but preserved and counted. Per-game
fallback, missing-arm, correction, duplicate and late counts are reported.
Receipts can additionally be bound to #540 witness envelopes. The witness
admits **one payload per game slot** (its slot grammar is
`denominator|002[0-9]{7}` and `_accept` keeps the first payload per slot), so
multi-arm games are witnessed as one bundle payload committing to every arm's
core at a single witnessed instant (`witness_bundle_payload`, tested with all
three arms of a game through one slot); per-arm envelopes remain supported for
single-arm checks. The bundle commits to the **first** receipt per arm, and
each receipt is additionally bound to its own witnessed arm payload: a later
correction whose core differs from `bundle["arms"][arm]` is rejected
(`witness_payload_mismatch`, `clock_source=witness_failed`) even when its
freeze instant matches the witnessed time — witness verification of the first
receipt never transfers to unwitnessed correction content. A verified
envelope's `seen` instant *is* the freeze
instant for the clock checks and must equal the receipt's claimed `frozen_at`
(mismatch ⇒ rejected); every verdict reports `clock_source`
(`witness_verified` only on a passing envelope, else honestly
`self_reported` / `self_reported_with_unverified_witness_token`).
`verify_receipt_store(..., witness_public=...)` and
`score_cohort(..., witness_public=...)` wire stored bundle/per-arm tokens
(`attach_witness_tokens`) into those checks. The append-only store
(`append_receipt` requires the existing store + chain-head match, else typed
`ReceiptStoreError`) rejects tampered lines by hash (tested, including real
openssl witness round-trips).

## Independent scorer (machinery, synthetic-proven)

`score_cohort` is a separate code path reading only the manifest, sealed
receipts and verified outcomes (via the #538 adapter
`outcomes_from_postgame_labels` / lazy `load_verified_outcomes`). Independence
claim, stated accurately: the scorer **calls no forecast-generation function**
— an AST call-site test scans every scorer/receipt function for generation-API
calls (`simulate_games`, `score_fold`, `forecast_minutes`,
`deterministic_control`, `generate_*`/`simulate_*`/`forecast_*`, …) and finds
none; direct imports are limited to the #571/#572 registered-constant sources
plus lazy #540/#538 loaders. Importing this module *does* transitively load
generator modules through those constant sources (measured lower bound in a
fresh interpreter, not exhaustive — including `bil.models.m12_direct_margin`,
`bil.models.m12_simulation`, `bil.models.m12_rotations`,
`bil.models.availability_calibration`, `bil.evaluation.m12_reference`,
`bil.evaluation.m12_qualify`, `bil.models.m12_frozen_candidate`,
`bil.models.m12_events`, `bil.models.m12_luck`, among others; the lazy witness
and postgame modules are *not* loaded at import) — so independence is
call-site/data-flow based, not import-graph based, and no claim of the latter
kind is made. It reproduces the paired estimates and Monday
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
in a separate denominator. The whole receipt chain (playoffs included) is
verified once before that split, so a mid-chain playoff game cannot break the
chain or drop regular-season paired games (repair B1, tested with a 40-game
chain whose game 10 is a playoff: 120/120 admitted, paired n = 39 regular
games exactly).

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
(`rehearsal=True` requires the synthetic seam). Production scoring also
requires an explicit expected-games denominator (argument, else manifest-scope
enrollment count); inferring it from outcome counts is available only under
the synthetic test seam (`_resolve_expected_games`, unit-tested). Secondary outputs are scored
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
  stacked base (commit `a8f3ce5`). A recursive field-by-field comparison
  against the rebuilt manifest below shows **exactly six differing leaf
  fields** — everything else, including the decision, missing prerequisites,
  sample-size block and scorer pin, is identical:

  | Field | Certified `7a50c1d3…` | Rebuilt `4f701783…` |
  |---|---|---|
  | `manifest_sha256` | `7a50c1d366019bf811c9e7f193308655466cc8cc4fdd13620869af80e6d2c517` | `4f701783fab51ad10a9606103270465682f21266d0e60221c7da6d6f44ae42c1` |
  | `controls.ten_arm_reference.comparator_manifest_sha256` | `f29e478c…b9c79` | `af9a43cd…e8593542ff58704f9b0a1e` (full `af9a43cda9ca683295208b6e03093c4a2bb912d63ea8593542ff58704f9b0a1e`) |
  | `controls.matched_minutes_variant.minutes_control_identity.source_sha256.availability_calibration.py` | `e6796337dda919d16b54ff913efd9347e8573839ef4d8bef84cbdd2bc9c9b7ad` | `e289aa90b51b14f84261d7787069b7f3883039ceace08974177b63c7c257405c` |
  | `controls.matched_minutes_variant.minutes_control_identity.source_sha256_digest` | `fb9b47c7dad2138f41aa06eba7a8ff58a1b9234be891e5292eadd20e06156d1d` | `77f261c383f5f71069ae14f640dffb4284f528c74d88c03bf3645579b165836e` |
  | `rehearsal.delivery.sealed_payloads_digest` | `b127035a…de07` | `11dafd45…a6d2` |
  | `rehearsal.delivery.bundle_encoding_probe` | `3a911e04…4d869` | `a52dd667…b46fb` |

  Only the minutes-source pin (`e6796337… → e289aa90…`, the committed file's
  actual hash) breaks #572 verification; the comparator/rehearsal digests are
  the known per-run values documented in #572. The cohort CLI therefore fails
  closed on that exact file (exit 2, no artifact) rather than weakening
  verification. The artifact above was produced from a manifest rebuilt with
  the actual #572 builder on the current code (9.87 s). Exact comparison for
  #574 (recursive diff of the two JSON files):

  ```bash
  PYTHONPATH=src /path/to/.venv/bin/python - <<'PY'
  import json
  a = json.load(open("/private/tmp/bil572/prereg-repair2.json"))
  b = json.load(open("/tmp/bil573/prereg-rebuilt-573.json"))
  def walk(x, y, p=""):
      if isinstance(x, dict):
          for k in sorted(set(x) | set(y)):
              walk(x.get(k), y.get(k), f"{p}.{k}")
      elif isinstance(x, list):
          for i, (u, v) in enumerate(zip(x, y)):
              walk(u, v, f"{p}[{i}]")
      elif x != y:
          print(p, x, "->", y)
  walk(a, b)
  PY
  ```

  #574/lead should reconcile the minutes pin (rebuild/re-certify the #572
  manifest, or amend the pinning rule) before any future enrollment relies on
  the certified file.

## Repair addendum (independent review of `93a96b7`: B1/B2 + N1–N7)

Review verdict on the first version: skipped-trial deliverable sound (artifact
hash verified, guard holds, drift fail-closed); two medium machinery blockers
and seven non-blocking items repaired here, all as new commits on the same
branch. The guard/skipped-record path is untouched by the B1/B2 scorer fixes
except CLI error polish (N7): rebuilding the skipped record at the original
artifact's `recorded_at` (`2026-12-13T06:06:07.630577+00:00`) reproduces
`record_sha256 254543a7…adfc2ce` **byte-identically** after the repairs, and a
fresh CLI run differs only in `recorded_at` (hence the consequent hash).

- **B1 (playoff chain break):** `score_cohort` now verifies the whole chain
  once over all receipts, then splits verdicts into primary/playoff blocks
  (`receipt_verification_all_chain`, `playoffs_separate.n_admitted/counts`).
  Test: 40-game chain, game 10 playoff mid-chain — 120/120 admitted, no
  `hash_chain_break`, paired n = 39, no phantom deviation on game 11.
- **B2 (independence wording):** module/research claims corrected to the
  call-site/data-flow statement above (transitively loaded generator modules
  named; `sys.modules` reality pinned by a clean-interpreter test). No
  generation-API call exists in any scorer/receipt path (AST call-site scan).
- **N1 (witness multi-arm):** #540's slot grammar admits one payload per game
  slot, so multi-arm games are witnessed as one bundle payload (single
  witnessed instant per game); per-arm envelopes still supported. Tested: all
  three arms of a game through one slot, and through the store.
- **N2 (independent clocks wired):** verified envelopes' `seen` instants now
  drive the clock checks in `verify_sealed_receipts`, `verify_receipt_store`
  and `score_cohort` (`witness_public` + stored tokens); claim mismatch is a
  rejection reason and every verdict/output reports `clock_source` honestly.
- **N3 (first valid freeze):** slots are consumed only by admitted receipts;
  invalid-then-valid correction admits, valid-then-second rejects (tested).
- **N4 (per-arm pins):** `expected_model_pin` binds each arm to its own
  manifest slot; cross-use and scorer/manifest hashes rejected (tested).
- **N5 (denominator):** production scoring requires an explicit/manifest-scope
  expected-games count; outcome-count fallback only under the synthetic seam
  (`_resolve_expected_games` + integration test).
- **N6 (drift disclosure):** full six-field certified-vs-rebuilt table and the
  exact comparison command in the #574 handoff above.
- **N7 (CLI/store polish):** overwrite refusals exit 2 with a clean stderr
  message (no traceback, tested); `append_receipt` requires an existing store
  and chain-head match (`ReceiptStoreError`, tested, file unchanged on refusal).

Counts after repair: 30 cohort tests; subset (cohort+preregistration+
delivery+frozen-candidate) 130 passed; full suite 2629 passed, 4 skipped;
ruff/format/mypy-strict clean; clean-copy import sim barred identically.

**Focused re-review (one new blocker, N1×N3 interaction):** bundle mode
checked the envelope against the store-derived bundle (built from the first
receipt per arm) but never bound *this* receipt to the witnessed arm payload,
so an invalid first receipt (e.g. `win_prob=1.7`) sitting in the bundle let a
later correction with different content claim `witness_verified` at the same
witnessed instant. Fixed exactly as prescribed: bundle-mode receipts must
satisfy `witness_payload_for_receipt(receipt)` minus `prev_receipt_id` ==
`body["arms"][arm]`, else `witness_payload_mismatch` + `witness_failed`.
Regression test covers the invalid-first/witnessed-correction repro, the
honest first-receipt path (unchanged, cores are the bundle source), and the
prior tamper behaviour (store core change ⇒ derived-bundle mismatch ⇒ all
arms `witness_failed`). Counts after this fix: 31 cohort tests, subset 131
passed; skipped-trial record still reproduces `254543a7…` byte-identically at
the original `recorded_at` (guard path untouched). The B2 measured-modules
list is now phrased as a lower bound (“including … among others”); the
six-module assertion remains as a minimum.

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
