# Agent run: PIPM post-freeze agreement diagnostic (#405)

- **Date:** 2026-12-06
- **Status:** Awaiting review
- **Related issues:** #405 (parent #328; inputs from #332 and #333)
- **Branch / commit / PR:** `claude/issue-405-pipm-agreement`

## Objective and authorized scope

Run an aggregate agreement diagnostic between the frozen descriptive PIPM ratings and the archived published PIPM captured in #333. The run is post-freeze, commits aggregates only, and must not modify the frozen code or ratings. The maintainer assigned #405 and asked for #328 to be closed once PIPM is complete.

## Work completed

- New module `src/bil/models/pipm/agreement.py`, which is outside the freeze's code hashes. It has:
  - a freeze guard: the committed record, the build manifest SHA-256 and every output digest
  - #333 receipt verification
  - a primary-against-secondary source cross-check
  - a roster-based name crosswalk with three tiers
  - aggregate statistics per season and pooled, in three minute strata, for six arms.
- `docs/research/pipm-agreement-v1.json` (aggregates only) and the write-up in `docs/research/pipm-agreement.md`.
- Pointers added to `pipm-validation.md` (limitation row) and `pipm-methodology.md` (§6).
- `tests/test_pipm_agreement.py`: freeze guard, receipt tampering, tie-aware Spearman with NaN dropping, crosswalk tiers, primary-table parsing, and a check that the committed output holds aggregates only.

## Key decisions and discoveries

- Both 2018-10 BBall Index snapshots equal The Pudding's 2017–18 slice exactly. MP differs by at most 0.5.
- 4,970 of 5,088 published player-seasons matched (97.7%), with a two-pass, order-independent crosswalk.
- `pipm-classic` total PIPM r is 0.902 across all matched rows and 0.942 at 500+ minutes. All-rows D-PIPM r is 0.899, under the issue's 0.90 threshold, and only 0.910 at 500+ minutes. The divergence is documented and not acted on.
- By r, agreement is highest for `classic` (`T-raw`, an Original reading), and `T-sos` is indistinguishable from it. Centering is not isolated. `refit`'s defense is compressed (SD ratio 0.58).
- The published MP totals exceed a regular season by about one postseason, so they likely include playoff minutes (Inferred).
- BIL has no 2017–18 build, so the issue's "2017–18 box-only fallback" comparison is not possible.

## Verification performed

| Check | Actual result |
| --- | --- |
| Diagnostic run (from the worktree with `PYTHONPATH=src`, main-checkout data) | 4,970 pooled player-seasons. Reruns are deterministic. |
| `pytest -q` | 1237 passed, 16 skipped (the published-name leak test skips in a worktree without data; run by hand, it found 0 leaks) |
| `ruff check .`, `ruff format --check .`, `mypy src` | Clean |

## Blockers and remaining risks

- The source of the remaining disagreement was not isolated: playoff inputs, spec §5 readings, or restatement.
- The crosswalk drops 118 rows. Unmatched rows are mostly low-minute players.

## Next actions

- After review and merge, close #405 and the M10b tracker #328.
