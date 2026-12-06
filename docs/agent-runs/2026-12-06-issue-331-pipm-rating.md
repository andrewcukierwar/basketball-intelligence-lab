# Agent run: PIPM ratings (M10b.3)

- **Date:** 2026-12-06
- **Status:** Completed after independent review, pending merge
- **Related issues:** #331 (parent #328), which unblocks #332
- **Branch / commit / PR:** `claude/issue-331-pipm-rating`

## Objective and authorized scope

Implement spec §3.3–§3.8 and §4: the box prior, combination, both shrinkage steps, team adjustment, carry and Wins Added. Materialize every preregistered #332 arm on the descriptive and as-of clocks. Nothing under `src/bil/models/lebron/` or `src/bil/evaluation/` was edited.

## Work completed

- `src/bil/models/pipm/rating.py`, building on #330's components:
  - Per season, it builds box features and team ratings in SQL. Arms are evaluated over global tables: descriptive first, then as-of with each arm's own previous-season carry.
  - `pipm-refit` parents are fit on #28 labels at dated origins.
  - Box-log fallback seasons are handled per arm.
  - Build: `data/processed/pipm-rating-v1/`, 18 s and 3.3 GB.
- `tests/test_pipm_rating.py`: 13 tests.
- `docs/research/pipm-rating.md` and `pipm-rating-v1.json`.

## Key decisions and discoveries

- **#331 falsification triggered, and reported as preregistered.** `pipm-classic`'s offensive league mean before the team adjustment drifts by +1.07 to +1.16 per 100 in 2023–26, above the 0.5 threshold. The 2018 intercepts underpredict modern offenses. `T-raw` absorbs it, at the cost of large shifts. `refit` drifts by −0.12 to −0.18.
- **Early as-of team shifts are large.** In days 0–14 the 99th percentile is about 4 points. `T-pad` cuts it to about 1.2. #332 must report days 0–14.
- **Wins Added totals about 905 per season,** the mechanical expectation for a centered league.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | 1215 passed, 15 skipped |
| `ruff check`, `ruff format --check`, `mypy src` | Pass |
| Build | No non-finite values in any arm or clock. Manifest code hashes and git commit match. |
| Independent review (fresh Opus Explore, high effort) | Round 1: 1 blocker (fallback carry not same-arm) and 13 non-blocking. Round 2: blocker resolved, no new blockers; doc nits fixed. Open code nits: `_git_commit` uses the current directory and ignores a dirty tree; `peak_rss_bytes` is in KB on Linux. |

## Blockers and remaining risks

- `T-sos` and `T-luck` use box-log opponent ratings and attempts. These are labeled Original.
- Output path: the build uses a versioned directory rather than `data/processed/pipm/`.

## Next actions

#332: freeze the record first, then score the arms with Codex's merged M11 scorer (#397). Use the possession predictor fixed in spec §7, and report days 0–14.
