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
- 4,969 of 5,088 published player-seasons matched (97.7%).
- `pipm-classic` total PIPM r is 0.902 across all matched rows and 0.942 at 500+ minutes. All-rows D-PIPM r is 0.899, just under the issue's 0.90 threshold, driven by low-minute players.
- Agreement is highest for `classic` (`T-raw`). `T-sos` is nearly the same. `T-luck` and centered `T-off` are lower, and `refit`'s defense is compressed (SD ratio 0.58).
- The published MP totals exceed a regular season by about one postseason, so they likely include playoff minutes (Inferred).
- BIL has no 2017–18 build, so the issue's "2017–18 box-only fallback" comparison is not possible.

## Verification performed

| Check | Actual result |
| --- | --- |
| Diagnostic run (from the worktree with `PYTHONPATH=src`, main-checkout data) | 4,969 pooled player-seasons. A rerun was byte-identical before the minute totals were added. |
| `pytest -q` | 1236 passed, 15 skipped |
| `ruff check .`, `ruff format --check .`, `mypy src` | Clean |

## Blockers and remaining risks

- The source of the remaining disagreement was not isolated: playoff inputs, spec §5 readings, or restatement.
- The crosswalk drops 119 rows. Unmatched rows are mostly low-minute players.

## Next actions

- After review and merge, close #405 and the M10b tracker #328.
