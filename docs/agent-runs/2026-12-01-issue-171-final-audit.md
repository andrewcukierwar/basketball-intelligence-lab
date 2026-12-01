# Agent run — #171 final frozen-candidate audit

- **Date:** 2026-12-01
- **Branch:** `codex/issue-171-final-audit` from `af8c44d11a7169e81850fa2024cd40e1fea61916`
- **Scope:** #171 after #226 froze the historical reference. #228 records the separate readiness and maintainer decision.

Reconciled the historical results with GitHub first. #224 records #239 as complete and awaits #170 for rotation work. #222 is complete with frozen Skills retained. The #245 and #246 downstream checkpoints still require a qualified candidate.

Verified 11 published #243/#218/#239/#226/#227 digests and all seven #226 parent pins. Re-ran the exact archived #218 and #239 scorers in detached worktrees. All values except elapsed times matched. Re-ran #226 validation before and after the correction and reproduced the original receipt bytes each time. Replayed #227 under its published post-freeze input contract and matched its receipt byte for byte. Independently recomputed the frozen candidate's paired Tier A comparisons against zero-prior W2, SPM-only, and home-court baselines. Exact denominators and intervals are in the [audit](../research/data-quality-v2-audit.md#final-checkpoint--frozen-historical-candidate-2026-12-01).

Fixed the G4 validator to require both the game and week intervals. Added tests for those two checks and non-finite input handling. Added four ADR-0046 remote replay tags for the original #253/#259/#218/#239 executions. The Tier A calibration slope remains 1.2521, outside the registered band. Live possession admission, prospective evaluation and R2 authorization remain separate dependencies.

Local verification on the proposed code passed with 981 tests, 3 skips and the two existing NumPy warnings. Ruff lint and format checks, mypy across 132 files, and `git diff --check` passed. All four published replay tags resolved to their exact commits.
