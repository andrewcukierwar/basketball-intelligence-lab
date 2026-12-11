# Agent run: restore the historical M11 supplement replay after the PULSE v2 rebind

- **Date:** 2026-12-11
- **Status:** Awaiting review
- **Related issues:** #525 (follow-up to #522 and PR #523); #520 supplement; #349 study; ADR-0074
- **Branch / commit / PR:** `claude/issue-525-pulse-historical-replay`; code commits `e22b922` and the review fix; final replay at merge candidate `9e8d554`

## Objective and authorized scope

The supplement replay had to succeed on current `main` with the genuine archived #349 artifacts, keeping #522's guards. The historical freeze, the archives and the committed supplement JSON stay unchanged.

## Work completed

- **`src/bil/evaluation/m11_final.py`:**
  - **`PULSE_HISTORICAL`** pins the #349 PULSE binding: `pulse-freeze-v1.json`, `9498f663…`, and the recorded freeze status.
  - **`pulse_binding(data, cache, *, historical=False)`** is new.
    - In live mode it runs `pulse_validation.check_freeze`, which is v2, unchanged.
    - In historical mode it requires the v1 freeze file to match the pinned digest, the archived `native.json` to bind that digest, and the artifact to match the receipt.
  - **`record(data, *, historical=False)`** and **`_frontier`** pass the flag through. Historical mode reports the v1 `freeze` and `freeze_sha256` for `current_pulse`, so the record equals the committed #349 manifest.
- **`src/bil/evaluation/m11_final_supplement.py`:** `bind` calls `record(data, historical=True)`. All of #522's checks are unchanged.
- **`m11_final_supplement.verify_record`** factors out the whole-manifest comparison, so CI can test it. This was added after review.
- **`tests/test_m11_final_supplement.py`** gains 3 tests:
  - historical v1 verification succeeds without calling the live check, while the live path still calls a stubbed v2 `check_freeze` and rejects the v1 exports;
  - `pulse_binding` in historical mode rejects a changed rating artifact under an unchanged receipt, a receipt bound to v2, and a changed v1 freeze file;
  - `verify_record` rejects a substituted export with a rewritten receipt that still binds v1. `pulse_binding` alone accepts such an export, so the whole-manifest comparison is the guard.
- **`docs/research/m11-final-supplement-v1.md`** has a binding note about the PULSE rebind.

## Key decisions and discoveries

- **Root cause.** PR #512 and PR #518 repointed `pulse_validation.FREEZE` and `m11_final.FREEZES` / `FREEZE_FILES` to v2. Two things then broke the replay. `_native_export` rejected the v1 receipt, and the recorded `freeze` and `freeze_sha256` no longer matched the #349 manifest.
- **Design.** Historical mode does not run the live v2 `check_freeze`. Tying a historical replay to current PULSE health is exactly what broke this replay. Instead, the v1 file, receipt and artifact are bound by digest to the committed manifest. The `freeze_status` string in historical mode is the text recorded at the #349 freeze. It is copied so the record equals the manifest, not re-verified, and the code comment says so.
- **A regression caught before push.** My first edit put the PULSE override inside the `record` model loop, which skipped `relative_to(data)` for artifacts on the live path too. The genuine replay found it, and it was fixed before push. No unit test covers `record`, because it needs private data.

## Verification performed

| Check | Actual result |
| --- | --- |
| Reproduced the issue on `57ec968` | `ValueError: current_pulse: exports were made under a different freeze` |
| `record(data, historical=True)` vs committed `m11-final-freeze.json` | Identical: no differing top-level key |
| Live `record(data)` | Still validates v2 and rejects the v1 exports, as on `57ec968` |
| Genuine CLI replay at `e22b922` on `57ec968`, then again at merge candidate `9e8d554` with `main` `d108bc1` (#526–#528) integrated | Exit 0. 100 score checks (max gap 3.6e-12), 22 historical regime blocks and 1,188 comparisons (max gap 8.9e-16), ARC `test_in_m12`. Every section except `binding` identical to the committed supplement |
| `pytest -q tests/test_m11_final_supplement.py tests/test_m11_final.py` | 27 passed (28 after review fixes) |
| Full `ruff check`, `ruff format --check`, `mypy src`, `pytest -q` | All pass; 1801 passed, 3 skipped, then 1807 passed, 3 skipped on the merge candidate with review fixes |
| Supplement tests under a non-editable wheel install (as in CI) | 17 passed |

| Independent review (fresh-context Opus subagent, read-only) | No blockers. Fixed: stale "main had not moved" claim (replay rerun on new main); no CI test of the manifest comparison (`verify_record` test added); unverified historical `freeze_status` (comment clarified). Not changed: the live check order moved (output identical), and no CI test of `record` because it needs private data. The first review attempt stopped on a usage limit without returning and could not be resumed; it was rerun |

## Blockers and remaining risks

- `m11_final.record` and the replay still need the private `data/` artifacts. CI covers only the binding helper.

## Next actions

- Get an independent review, then merge with `--merge --match-head-commit`. Then close #525.
