# M12 witness corrections under bundle witnessing (#618)

Follow-up from the #573 round-2 review of PR #617. Synthetic machinery only:
**no prospective enrollment is authorized by this issue**, and nothing here
changes the #572 readiness NO-GO position.

## Problem

With #573 bundle witnessing, one #540 payload per game slot commits to the
*first* receipt core per arm, and `correction_of` is part of that committed
core. A later correction receipt (different core by construction) can never
match the witnessed arm payload, so no correction receipt can verify as
`witness_verified`. An invalid first freeze therefore permanently rejects that
arm-game under bundle witnessing (fails closed, documented in #573), and the
#572 "first valid freeze stands" recovery cannot operate.

## STEP-0: frozen #540 witness API semantics (verified in `m12_witness.py`)

| Question | Answer |
| --- | --- |
| Slot grammar | `_accept` and `recover` enforce `re.fullmatch(r"denominator\|002[0-9]{7}", slot)` at submission. Arbitrary/correction slot names are refused (`invalid rehearsal slot`). |
| One payload per slot | Yes. `_accept` is first-wins and atomic (`os.link`); a retry with identical bytes returns the original envelope, a conflicting payload raises `conflicting submission for sealed slot`. A sealed slot can never later carry a corrected payload. |
| Submission path | `submit(root, slot, payload)` spawns `python -m bil.evaluation.m12_witness` per request; `_accept` signs `{slot, sha256(payload), seen}` with the fixture key and stores `{receipt, signature, payload}`. |
| Verification entry point | `open_receipt(public, slot, raw) -> (seen, body)`: checks envelope/record key sets, canonical re-encoding, slot equality, `sha256(payload)`, hex signature, ECDSA verify, aware `seen`, and that the payload is a canonical JSON object. Content judgement is the caller's. |
| Cohort binding (#573) | `verify_sealed_receipts` bundle mode recomputes `witness_bundle_payload` (first receipt per arm, payload minus `prev_receipt_id`) and requires this receipt's payload-minus-prev to equal `body["arms"][arm]`; the witness `seen` must equal the receipt `frozen_at`. Slot consumption (N3): only *admitted* receipts consume a `(game, arm)` slot. |

Consequence: correction slots with new names are impossible under the frozen
grammar, and re-witnessing an updated bundle to the same slot is impossible
under first-wins. The only grammar-compliant design is **one slot per game
carrying one v2 bundle that commits the whole correction chain**, witnessed
once. That is the scheme implemented in
`src/bil/evaluation/m12_witness_v2.py` (additive; #540 and #573 untouched).

## Scheme definition

### Payload (one per game slot, submitted via `encode(bundle)`)

```json
{
  "scheme": "m12_correction_chain_bundle_v2",
  "version": 2,
  "game_id": "002…",
  "bundle_sha256": "<sha256 of the bundle without this field>",
  "arms": {
    "<arm>": {
      "steps": [
        {"step": 0, "kind": "initial",
         "payload": {…}, "payload_sha256": "…"},
        {"step": 1, "kind": "correction", "reason": "value_correction",
         "prev_payload_sha256": "<payload_sha256 of step 0>",
         "payload": {…}, "payload_sha256": "…"}
      ],
      "head_step": 1,
      "head_payload_sha256": "…"
    }
  }
}
```

* A step `payload` is the cohort `witness_payload_for_receipt` core with
  `prev_receipt_id` stripped (as in #573 bundles), `frozen_at` stripped (the
  witness `seen` replaces it), and `correction_of` stripped. The last strip is
  necessary, not cosmetic: `correction_of` points at a predecessor
  `receipt_id`, and that id commits to `frozen_at == seen`, which does not
  exist before witnessing — no pre-witness payload can commit to it. The
  verifier rebinds it at check time (below).
* `payload_sha256` is the #540 canonical-`encode` digest of the step payload
  **only** — it covers neither the step's reason, kind, step index nor its
  `prev_payload_sha256` field. Each correction step *names* the previous
  *admitted* step's payload hash in `prev_payload_sha256` and carries a frozen
  reason code from `{value_correction, clock_correction, format_correction}`.
  Integrity for the linkage/reason/kind fields comes from the #540 witness
  signature over the whole bundle payload bytes (envelope sha256 + ECDSA), not
  from any step hash; the in-payload `bundle_sha256` is a self-computed
  consistency digest an attacker can recompute and adds no security. Unknown
  reason codes are rejected, never normalized.
* The builder (`build_correction_bundle_v2`) validates form only (first step
  per arm is initial with `correction_of=None`; later steps are corrections
  with a frozen reason keyed by draft `receipt_id`), mirroring
  `witness_bundle_payload`. Receipt-level validity stays with the cohort
  verifier. One form rule has teeth since the PR #623 repair: a correction
  whose normalized payload equals its predecessor's is refused — it changes
  only stripped fields, so nothing new is witnessed. That makes
  `clock_correction` unreachable through the builder (a pure clock fix changes
  only the stripped `frozen_at`, which `seen` replaces); the code stays in the
  frozen enum for compatibility, and hand-built equal-payload chains fail
  closed in the verifier (predecessor/link/duplicate reasons).

### Chain replay (verifier, per arm)

Steps replay in listed order. A step is *admitted* only if: exact step keys
per kind; payload keys exactly the committed core; payload arm/game match the
bundle; `payload_sha256` matches; (corrections) reason in the frozen enum;
step index is the next admitted index (no gaps, no duplicate admitted index —
a duplicate is rejected, first valid step stands); (corrections)
`prev_payload_sha256` equals the current admitted head hash. Admitted steps
advance the head; rejected steps are recorded (`step_rejected` with reasons)
and do not consume the head, so a later well-linked step for the same index
can still admit. The arm chain is valid only if the declared
`head_step`/`head_payload_sha256` equal the admitted head and the bundle is
structurally sound (exact keys, scheme/version, `bundle_sha256`).

### Receipt verdicts (`verify_correction_bundle`, duck-typed cohort receipts)

A receipt matches a step by exact normalized-payload equality. It is
`witness_verified` **only** when all hold: the matched step is the admitted
head; the chain is valid; `frozen_at` equals the witnessed `seen`; for a
correction head, `correction_of` equals the `receipt_id` of the final receipt
carrying the predecessor admitted step (predecessor receipt must be supplied);
and it is the first claimant of the head. Two binding rules apply to *every*
receipt matched to an admitted step, heads and superseded predecessors alike:
`frozen_at` must equal `seen` (otherwise an operator could choose post hoc
between admitting a correction and voiding the arm-game by rebuilding a
predecessor receipt at another instant — its `receipt_id` is recomputable),
and `correction_of` must be `None` exactly for initial steps and set exactly
for corrections (a correction receipt must never verify against the initial
step merely because its stripped core matches). Non-head admitted steps are
`superseded`; rejected steps, payload mismatches, clock mismatches, link
mismatches, duplicate head claims and unsupported shapes are
`witness_failed` with machine-readable reasons — the `witness_verified` label
is never inherited. With no witness bytes/key the fallback is honestly
`self_reported` (or `self_reported_with_unverified_witness_token` with a token
but no key). Consequence worth stating plainly: correcting a *valid* initial
receipt voids the arm-game in the combined upgrade — the witness layer
supersedes the initial while the cohort layer's duplicate-after-first-freeze
veto blocks the correction, so neither admits. That is distinct from literal
first-valid-stands, under which the valid initial would simply stand.

### Backwards compatibility

A #573 v1 bundle (`{game_id, arms: {arm: payload}}`) verifies through the same
wrapper as a length-1 chain with cohort payload semantics (correction_of
included, only `prev_receipt_id` stripped), labelled scheme
`m12_bundle_v1_compat`. A v1 correction still cannot verify — exactly the #573
behaviour. `m12_cohort.py` itself is unchanged.

### Timing honesty

One slot witnessed once means one `seen` instant for the whole dossier. V2
proves the complete chain — including the corrected head content — existed at
`seen`. It does **not** prove per-step submission times, how long the invalid
first draft lived, or that the correction was made promptly. Draft
(placeholders) are built before witnessing and final receipts rebuilt with
`frozen_at == seen`, exactly the #573 bundle flow. Any future go-cycle that
needs per-step timing must change the frozen #540 process itself, which this
issue does not.

## Threat / tamper table

| Attack | Result |
| --- | --- |
| Tamper correction core after witnessing | Normalized payload matches no step → `witness_payload_mismatch`, `witness_failed`. |
| Tamper step payload inside the bundle pre-submission | Stored `payload_sha256` stale → step rejected (`step_payload_hash_mismatch`); head does not advance to it. An attacker who re-signs needs the witness key — same trust boundary as #540. |
| Wrong `prev_payload_sha256` on a correction | Step rejected (`correction_prev_hash_mismatch`); admitted head unchanged; declared head then mismatches → no `witness_verified` in that arm. |
| Duplicate valid correction at the same step index | Second step rejected (`duplicate_step_rejected_first_valid_stands`); first valid correction remains head and verifies. |
| Extra/forged arm, arm/game swap in payload | Payload arm/game or key-set check rejects the step; receipts for absent arms → `arm_not_in_bundle`. |
| Unknown correction reason | Builder refuses; verifier rejects the step (`unknown_correction_reason`). |
| Correction receipt pointing at the wrong predecessor | `correction_link_mismatch` → `witness_failed` even though the core matches the head step. |
| Predecessor receipt withheld from the verifier | `correction_predecessor_unverified` → `witness_failed` (full chain must be supplied). |
| Replayed v1 bundle presented as v2 (or vice versa) | Distinct scheme detection; v1 corrections still mismatch; unsupported shapes fail closed. |
| Clock games (frozen_at ≠ seen) | `witness_clock_mismatch`, `witness_failed`; self-reported fallback never upgraded without envelope + key + head match. Applies to superseded predecessors too, not only heads. |
| Correction receipt matched to the initial step (`correction_of` set, core = initial core) | `correction_link_mismatch`, `witness_failed` — kind/link must agree. |
| Pure clock correction (payload identical to predecessor) | Builder refuses (typed `ValueError`); hand-built chain fails closed in the verifier. |
| Forged reason / forged arm / reordered steps / dropped step | Step rejected (`unknown_correction_reason` / `step_payload_arm_game_mismatch` / `step_index_out_of_sequence` + prev mismatch / head mismatch); no `witness_verified` in the arm. |
| Multi-game upgrade adopting another game's verdict by row index | Impossible: matching is only on `(game_id, arm, receipt_id)`; other-game rows are untouched by a report and report-game rows absent from a presented report fail closed. |
| Second/conflicting payload to the sealed slot | Refused by frozen `_accept` first-wins (tested through `submit`). |
| Correction-slot name (`…-corr1`) | Refused by the frozen slot grammar (tested through `submit`). |

## Cohort integration (future adoption, not authorized here)

`upgrade_cohort_verdicts(cohort_verdicts, v2_report)` is the seam: run
`m12_cohort.verify_sealed_receipts` on the final receipts *without* a v1
witness token (self-reported clocks; the invalid first receipt is rejected
for cohort reasons and does not consume the slot), then upgrade with the v2
report for the same receipts. **Matching is only on
`(game_id, arm, receipt_id)`, never on `index`** (PR #623 blocker B1: cohort
indexes are store-wide positions, v2 indexes are per-game from 0, so index
matching across games silently adopts another game's verdict and seen
instant). Multi-game stores chain per-game reports sequentially in either
order: rows for a different game are left untouched by a report, while rows
for the report's game that are non-verified — or absent from the report —
fail closed whenever an envelope was presented, at any store position. A
v2-verified head clears only witness-layer reasons and recomputes admission
from the remaining cohort reasons — so an invalid-but-witnessed initial
receipt stays rejected (e.g. `value_out_of_range`) while its valid witnessed
correction admits as `witness_verified`. A presented-but-failing v2 envelope
fails closed. A
future go-cycle adopting v2 would: build witnesses as v2 dossiers at freeze
time (single sealing event per game before the deadline), store the envelope
beside the receipts, and replace the bundle-mode witness check in the cohort
verifier with this wrapper/upgrade path — a cohort change that needs its own
issue and review. Per-arm envelope mode is unchanged and unsupported by v2.

## Limitations

- Single witnessed instant per game (see Timing honesty); no per-step timing.
- The full chain of receipts (including invalid predecessors) must be supplied
  to the verifier for a correction head to verify.
- `prev_receipt_id` store-chain linkage, value ranges, pins and cohort clock
  order are not judged by v2; they remain the cohort verifier's job.
- Same-host simulation limits of #540 apply unchanged (no host-clock or
  operator-independence attestation).

## Verification (actual)

- Targeted: `tests/test_m12_witness_v2.py` — 11 passed (invalid-first →
  witnessed correction verified with content binding; tampered core and
  tampered step payload rejected; wrong prev-hash rejected with head
  unadvanced; duplicate valid correction rejected, first valid stands; v1
  compatibility incl. v1 correction still failing; slot grammar round-trip +
  correction-name and conflicting-payload refusals; clock-mismatch /
  self-reported / unverified-token / corrupted-envelope labels; builder
  reason-enum enforcement; cohort upgrade end-to-end; CLI refuse-overwrite;
  FS-free lazy import).
- Subset: witness-v2 + cohort + delivery suites — 65 passed.
- Clean-copy (src-tree copy) and installed-layout (site-packages copy) runs of
  the full new test file — 11 passed each, from a neutral cwd.
- Real witness round-trip demo in a `/tmp` store (initialize → submit v2
  bundle → verify): correction `witness_verified`, initial `witness_failed`;
  CLI wrote the report once and refused overwrite (exit 2), no repo writes.
- `ruff check`/`ruff format --check` clean; `mypy` strict clean on the new
  module; FS-free import (no cohort/witness/generator module loaded).

### PR #623 repair record (Opus review; honest-path outputs unchanged)

Blocker B1 (index-collision in `upgrade_cohort_verdicts`) and N1–N6 fixed;
the demo round-trip and v1 compatibility verdicts are identical to the
pre-repair run (verified by re-running both). Test count 11 → 21: multi-game
chained upgrades in both orders reproducing the reviewer's three cases
(clock-mismatched A correction survives B's upgrade as `witness_failed` with
A's seen; B/C invalid initial never inherits another game's verdict;
presented-failing envelope beyond the per-game verdict count fails closed),
correction-vs-initial-step link check, clock-only correction builder refusal +
hand-built fail-closed, superseded-predecessor clock check, and the
hand-verified threat rows (wrong/withheld predecessor, forged reason, forged
arm, reorder, dropped step) as executable tests. Subset after repair:
witness-v2 + cohort + delivery — 75 passed (no standalone witness test file
exists; witness coverage lives in the cohort/delivery suites). Clean-copy and
installed-layout runs: 21 passed each. `ruff`/`mypy` strict clean.
