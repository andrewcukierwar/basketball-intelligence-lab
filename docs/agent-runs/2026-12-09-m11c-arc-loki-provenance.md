# Agent Run Handoff — M11c.8 ARC/LOKI v2 Provenance Repair & Verdict Completion (#468)

- **Date:** 2026-12-09
- **Issue:** [#468](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/468) (follow-up to `#459` / PR #461 and `#460` / PR #466)
- **Branch / Worktree:** `antigravity/issue-468-arc-loki-provenance` (dedicated git worktree `/tmp/bil-468-worktree`)

## Objective

Close all seven provenance, verification, deviation-recording, verdict, and housekeeping gaps identified in the second adversarial review (`#468`) without mutating any hashed freeze file.

## Work Done

1. **Tag SHA erratum & dynamic `git rev-parse` (Finding 1):**
   - Left `docs/research/arc-loki-freeze-v2.json` unedited (hashed by `arc-loki-validation-v3.json`).
   - Corrected full tag SHAs in `docs/research/arc-loki-validation.md` (`d3dc1ea9cd33fe61bab4a2d475615c3f5bbfa765` and `0796efb8d3f0b66aa7f39378a6927a82e96b409f`), added an explicit Erratum naming the wrong values in `arc-loki-freeze-v2.json` lines 104–105, and updated `write_freeze` in `validation.py` to resolve tag SHAs via `git rev-parse`.
2. **Clean-worktree replay at `25eed2c` & manifest code-hash enforcement (Finding 2):**
   - Replayed both `arc_v2` and `loki_v2` from a detached git worktree at `25eed2c` (`PYTHONPATH=/tmp/bil-468-replay-25eed2c/src`) into `data/processed/arc_loki/arc_v2_replay_25eed2c` and `loki_v2_replay_25eed2c`.
   - **Result:** `arc_v2` **39/39** artifact SHA-256 exact matches (`0` diffs); `loki_v2` **41/41** artifact SHA-256 exact matches (`0` diffs) — **80/80 byte-for-byte identical** to the frozen v2 artifacts. Recorded in `arc-loki-validation.md` §8.5; no rescore needed.
   - Added `code_sha256` and `git_head` to `arc.py` and `loki.py` build manifests, enforced them inside `validation.py`'s `write_freeze` (`verify_build_manifest_code_hashes`), and added a unit test in `tests/test_arc_loki_validation.py`.
3. **Verifiable review evidence on PRs #461 and #466 (Finding 3):**
   - Posted verbatim `claude/claude-sonnet-5-5` (`c1f8837`) review output on PR #461 and verbatim `research` subagent (`85496f9`) review output on PR #466.
4. **Formal U1 assist-split deviation (Finding 4):**
   - Recorded formal waiver of the U1 $\alpha_{\text{ast}} \in \{0.0, 0.40\}$ ablation (~40 min compute, does not alter primary M11c conclusions) in `docs/DECISIONS.md` under `ADR-0060` and in `docs/research/arc-loki-validation.md` §5.
5. **Completed §8.4 verdicts & next-season RAPM caveat (Finding 5):**
   - Added explicit v2 verdicts for Aging (null) and Context (mixed; significantly hurts Silver projected RMSE `+0.0600`), added that covariant shrinkage significantly hurts Silver projected RMSE (`+0.0106`), separated point estimates from significant CIs for LOKI vs. ARC, and noted the next-season RAPM structural advantage for `arc_box_reg`.
6. **Activity-pruning cold-start side effect (Finding 6):**
   - Reported the 365-day return-player cold-start increase (`actual_established_cold_minute_share` `0.0 → 0.00049` Gold / `0.0 → 0.00072` Silver; `possessions_with_fallback` `4,795 → 6,208` Gold / `3,558 → 4,670` Silver) in `arc-loki-validation.md` §8.1 and `arc-loki-methodology.md` §6 (U7).
7. **Housekeeping (Finding 7):**
   - Updated `#459` label to `state: done`, updated `docs/agent-runs/2026-12-09-m11c-arc-loki.md`, fixed `validation.py` module docstring and `freeze` help text, scoped §1's "unchanged code" sentence to `#459`, and documented which commit each freeze record replays at.

## Verification

- `pytest -q tests/test_arc_loki_*.py`: **19 passed**
- `ruff check` & `ruff format --check`: clean
- `mypy src/bil/models/arc_loki`: clean (0 issues)
- Clean `25eed2c` worktree replay: **80/80** artifact SHA-256 exact matches (`0` diffs)
