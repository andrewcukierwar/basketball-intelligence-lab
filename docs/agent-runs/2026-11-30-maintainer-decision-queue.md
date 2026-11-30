# Agent run: Maintainer decision queue (#259, #253, #255, #256) and ADR-0049

- **Date:** 2026-11-30
- **Status:** Completed
- **Related issues / PRs:** #259 (PR #264), #253 (PR #265), #266, #255 (PR #263), #256 (PR #262), #219, ADR-0048, ADR-0049
- **Branch:** `antigravity/adr-0049-maintainer-rulings`

## Objective and authorized scope

Execute the maintainer's rulings on the four pending ADR-0048 follow-up decisions:
1. `#259` / PR `#264`: merge PR `#264` and record the ruling accepting V3-derived shots for future separately registered non-frozen paths (with the coordinate-read caveat).
2. `#253`: complete independent review, open and merge its PR, keep Stage R waiting on Shufinskiy `liveData`, and file `v3-native-2` as a deferred optional child issue.
3. `#255`: verify/install the 14-day metadata-only latency monitor, record acceptance of the Bill Mill permitted-use recommendation, and defer the ADR-0040/0041 next-day admission amendment until monitor data and a qualified byte route exist.
4. `#256`: verify/install the weekly mirror capture `launchd` jobs (weekly baseline; no daily roster trial) and record acceptance of the §3–4 prospective roster census contract.

## Work completed

- **PR `#264` (`#259`):** Verified CI green on `614cb20` and squash-merged into `main` (`7cc6412`), closing `#259`. Fast-forwarded local `main`.
- **Issue `#253` / PR `#265`:**
  - Committed the unstaged run4 round-1 updates in the `#253` worktree (`45abca3`), merged `main` (`e0c33c9`), and ran full verification (`931 passed, 3 skipped`; `ruff` and `mypy` clean).
  - Ran a fresh-context independent review (different model family from the implementer), which identified two blockers:
    1. `open_jump_games` used a one-sided `LEFT JOIN` omitting `status`/`defense_team_id`/`end_reason` and `mark_unresolved` omitted untouched pre-existing `unresolved` possessions in added games (making `0022400159` report `0` affected possessions and understating projected unresolved shares).
    2. §4 of `docs/research/v3-fallback-failure-diagnosis.md` stated the `liveData` build rejected 16 of 19 minutes-tolerance games when it rejects all 19.
  - Fixed both blockers plus non-blocking hygiene items (`a533d71`), added symmetric `open_jump_games` + `mark_unresolved` unit tests (`31/31` focused tests passing), regenerated `docs/research/v3-fallback-failure-diagnosis-counts.json` from `run4`, and updated §4/handoff figures (`109` affected + `6` pre-existing across 52 material games; projected needed shares `0.093%`, `0.059%`, `0.120%`).
  - Fresh-context re-review approved `a533d71` with zero blockers. Opened PR `#265`, waited for both CI checks to pass, and squash-merged into `main` (`5e65de3`), closing `#253`.
  - Filed deferred optional child issue `#266` (`[M1+] Revision-5 fallback candidate: liveData-free V3 slot repairs (v3-native-2)`).
- **`#255` & `#256` `launchd` jobs:** Verified before touching system files that all three jobs were already staged from the reviewed `origin/main` commits (`dac2afe` / `c83a4b6`), loaded in `launchctl` with exit status `0` and 0-byte stderr logs, and had already produced clean live captures:
  - `com.basketball-intelligence-lab.latency-monitor`: pinned at `dac2afe`, window through `2026-12-13` UTC, captured `2026-11-30/20Z` and `21Z` (`failures: []`).
  - `com.basketball-intelligence-lab.mirror-roster`: runtime byte-identical to `main`, ran `15:35` capture (529 rows, 2 requests, `failures: []`).
  - `com.basketball-intelligence-lab.mirror-tracking`: runtime byte-identical to `main`, ran `15:50` capture (8 requests, `failures: []`).
- **ADR-0049:** Recorded all four maintainer rulings in `docs/DECISIONS.md` cleanly separated from lead implementation notes, preserving all frozen protocols, adapters, and limits.

## Verification

| Check | Result |
| --- | --- |
| PR `#264` CI + merge | Both CI checks passed; squash-merged as `7cc6412` |
| `#253` full `uv run pytest -q` (`e0c33c9`) | `931 passed, 3 skipped` |
| `#253` post-fix `uv run pytest tests/test_v3_fallback_diagnosis.py -q` (`a533d71`) | `31 passed` |
| `#253` `ruff check`, `ruff format --check`, `mypy src` (`a533d71`) | Clean (0 errors, 114 source files) |
| PR `#265` CI + merge | Both CI checks passed; squash-merged as `5e65de3` |
| `launchctl list` + runtime/log inspection (`#255`, `#256`) | All 3 jobs loaded, exit `0`, 0 stderr, initial captures succeeded |

## Next actions

1. Start P0 framing issues `#213` (EPM fidelity audit & preregistered R1++ readiness gate) and `#225` (permitted date-aligned EPM benchmark input contract).
2. Continue active R1++ modeling trials (`#221`/`#249–#250` defensive tracking shrinkage, `#218` centering/shrinkage, `#222`/`#244` age/era).
3. Wait for the 14-day latency monitor window (`2026-12-13` UTC) and the Shufinskiy `liveData` release for Stage R (`#191`/`#219`).
4. Optional local housekeeping: prune stale git worktrees and refresh top-level status in `README.md`.
