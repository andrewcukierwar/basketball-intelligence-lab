# Agent run: #499 regular_rows / continuous_inputs hardening (D1 review notes)

- **Date:** 2026-12-10
- **Status:** Awaiting review (Draft PR; do not merge)
- **Related issues:** #499 (D1 review of #490/PR #496; complements #490, #508)
- **Branch / commit / PR:** `fix/499-regular-rows-hardening` / Draft PR linked from #499

## Objective and authorized scope

Implement the D1 non-blocking hardening notes for the regular-season derivation and
continuous loader: computed (not literal) derivation checks, asserted identity
violations, fail-closed manifest field validation, pre-load game-reconciliation
regular-only assert, the 26 hard-check pin, derived-vs-pilot unresolved equality, and
the item-4 refusal test list. Constraint: re-derivation of a season must produce the
identical `build_id` (content-addressed) or a documented new revision.

## Work completed

- `src/bil/data/regular_rows.py`:
  - `source_artifacts_verified` / `output_row_counts_match_artifacts` are now computed
    booleans: the former accumulated from the real digest/size/row-count comparisons,
    the latter re-verified post-write against the written artifacts (digest, size,
    row count), with a final fail-closed gate inside the same try/cleanup semantics.
    No literals remain in `derivation_checks`.
  - `identity_violations` asserted at extraction: must be a non-empty dict of real
    zero ints, with the single documented exemption for `CONTROL_CHECK` when the
    source build recorded it unenforced (`count > 0` only; negative/malformed refuse).
  - Fail-closed manifest validation: missing/null `pilot_manifest_sha256` pin refuses
    (previously laundered into a pinned-looking derived manifest); `evidence_tier`
    must equal `retrospective_capture_bound`; `pilot_input_tables` must contain all
    eight `PILOT_TABLES` entries with 64-hex digests (previously `{}` passed and
    failed downstream as a bare `KeyError` in `multiseason.verify_pilot`).
- `src/bil/models/rapm/continuous_inputs.py`:
  - `_assert_regular_only` now scans `game_reconciliation.parquet` pre-load as well
    (previously refused only post-load via coverage keys); `score_reconciliation`
    remains digest-pinned at four layers (verified in audit, no change needed).
  - `_check_record`: pins `len(hard_check_results) == EXPECTED_HARD_CHECKS == 26`
    (18 base + 6 quarantine-free + manifest digests + consecutive-offenses) and
    `hard_checks == 26`, killing the vacuous `{}` + 0 pass; gates derived-vs-pilot
    unresolved counts for exact equality (holds on all four registered seasons);
    strict-bool `history_only` with malformed-year refusal.
- Tests (item-4 list covered): regular_rows — missing pilot pin, wrong evidence tier,
  incomplete/empty pilot tables, nonzero/malformed identity violations, control-check
  exemption boundaries (unenforced pass / other-check refuse / enforced refuse),
  unknown `season_type`, regular/playoff game-id overlap, orphan score row (manifest
  entries refreshed after mutation so the specific refusal, not digests, fires);
  continuous — playoff row in `game_reconciliation` refused pre-load, tampered derived
  artifact digest refusal at load (loader uncalled), empty/partial hard-check sets,
  derived-vs-pilot mismatch, `history_only` mismatches. Fixtures realigned to the
  26-check pin and derived==pilot counts.

## Key decisions and discoveries

- Kept the pre-write derivation gate for reconciliation checks and added the computed
  post-write gate for the two verified booleans, preserving cleanup-on-failure and
  valid-build behavior exactly (values remain `true`, real `bool`s for the `is True` gate).
- `CONTROL_CHECK` exemption follows `rapm_rows` semantics (unenforced conflicts are
  recorded, not failures); all shipped sources are all-zero, so the assert is
  unreachable on current data but fail-closed for future ones.
- **Build-id stability verified by execution:** re-deriving 2011–12 from the pinned
  main-checkout artifacts with the new code reproduces `build_id`
  `c9049cae…b8c`, identical `output_artifacts` digests, and identical
  `derivation_checks` (only `code_commit`/`generated_at` differ, inherent to any
  re-run). No new revision needed; existing `issue-490-rows-v1` row sets and the
  pinned registration remain valid untouched. No freeze hashes either module.

## Verification performed

| Check | Actual result |
| --- | --- |
| `ruff check .` / `ruff format --check .` / `mypy src` | Pass |
| `pytest -q` (full) | Pass — 1634 passed, 4 skipped |
| Re-derivation 2011–12 (new code, scratch dir) | Identical `build_id`, artifacts, checks vs shipped manifest |
| Real registration vs new `_check_record` | All 4 seasons pass (26 checks, derived==pilot counts) - verified by reviewer |
| Independent review | REQUEST-CHANGES (missing tamper test) -> added + note fixes -> focused re-review **APPROVE** |
| CI (Draft PR) | Pending at commit time; see PR checks |

## Blockers and remaining risks

- None blocking. Residual notes (reviewer, non-blocking): the 26 pin is cohort-specific
  (future control-rule/heave pilots would produce 27–28 checks and need a pin update);
  `_check_record` still coerces via `int()` (mitigated by the pinned registration SHA).

## Next actions

- Maintainer review of the Draft PR. Do not merge without separate authorization (per tasking).
