# Agent run: reject mismatched inputs in the M11 final supplement replay

- **Date:** 2026-12-11
- **Status:** Awaiting review
- **Related issues:** #522 (follow-up to #520 and PR #521), study #349
- **Branch / commit / PR:** `claude/issue-522-supplement-binding`; code commit `8275dd6`

## Objective and authorized scope

The task was to make `m11_final_supplement` reject stale, mismatched or incomplete historical inputs before it writes any output. The historical freeze, the private #349 artifacts and the committed supplement JSON are not changed.

## Work completed

- **`src/bil/evaluation/m11_final_supplement.py`:**
  - **`verify_report`** checks the published `m11-final-benchmark.json` against the pinned `REPORT_SHA256`. The report's freeze digest then pins the freeze manifest in turn.
  - **`verify_analysis`** requires four things. The verified `benchmark.json` digest must equal the report's. The analysis' `benchmark_sha256` and `freeze_sha256` must match. Its `development` and `cohorts` must equal `report.analysis`. Its reproduction record must equal `report.reproduction.analysis`.
  - **`bind`** runs these cheap checks before the costly `m11_final.record(data)` binding check. It also returns the verified report, so `run`, the stability check and the ARC verdict use only that report.
  - **`historical_checks`** replaces `historical_gap`. It returns one gap per `role:reference:arm` and raises when a recomputed pair is missing or undefined.
  - **`expected_historical` and `verify_historical`** require exact coverage: every regular-season regime (`m11_final.REGIMES`) plus the postseason `all` block for both cohorts, 3 roles, 2 references and 9 arms, for 1,188 pairs in 22 regime blocks. Any gap above `TOLERANCE` (1e-9) is an error. This check runs before the output is assembled, so the CLI writes nothing on failure.
- **`tests/test_m11_final_supplement.py`** gains 8 tests:
  - full coverage counts;
  - incomplete regime coverage, including the empty case that used to fail late through `max()`;
  - an out-of-tolerance correlation, using the issue's 0.909 gap;
  - a stale benchmark digest, both in the analysis and in the raw file;
  - changed analysis cohort content, both an edited correlation and a dropped regime;
  - a changed published report, using the issue's `orthogonality.arc.orthogonal = false` case;
  - acceptance of the published record;
  - that the pin equals the committed supplement's binding.
- **`docs/research/m11-final-supplement-v1.md`** has a note under "Binding and reproduction" describing the hardened checks. The JSON is not regenerated; it remains the `240aac0` output.

## Key decisions and discoveries

- **Report pin.** The report is pinned by a digest constant rather than by a git lookup. The constant equals the `m11_final_report_sha256` already recorded in the committed supplement, and a test enforces this.
- **Two layers of protection.** The coverage check is kept even though matching `cohorts` to the report already rejects a tampered analysis. It guards the replay itself, for example a cohort skipped for lack of playoff rows.
- **Output schema.** `historical_prediction_correlation_checks` still counts regime blocks (22), so the replay output stays comparable with the committed supplement.

## Verification performed

| Check | Actual result |
| --- | --- |
| Issue reproduction: analysis with a stale benchmark digest, only Gold `all` kept and the OpenRAPM correlation set to 0 | Rejected: `analysis.json was made from a different benchmark.json`. No output written |
| Same, with only the regimes removed (benchmark digest kept) | Rejected: `analysis.json cohorts differs from the published report`. No output written |
| Genuine #349 replay at `8275dd6` | 100 score checks (max gap 3.6e-12), 22 historical regime blocks (max gap 8.9e-16), ARC `test_in_m12`. Every section except `binding` identical to the committed `m11-final-supplement-v1.json` |
| `uv run pytest -q tests/test_m11_final_supplement.py tests/test_m11_final.py` | 24 passed |
| Full `ruff check`, `ruff format --check`, `mypy src`, `pytest -q` | All pass; 1782 passed, 3 skipped |

## Blockers and remaining risks

- The replay still depends on the private `data/` artifacts. The new negative tests use the committed report only, so they run in CI.

## Next actions

- Get an independent review, then merge with `--merge --match-head-commit`. Then close #522.
