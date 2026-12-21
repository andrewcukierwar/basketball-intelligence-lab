# Agent run: #672 per-game player tracking from the SportsDataverse raw mirror

- **Date:** 2026-12-21
- **Status:** Awaiting review and CI
- **Related issues:** #672 (and #673, which pins the same commit)
- **Branch / commit / PR:** `claude/issue-672-tracking-mirror`, stacked on PR #714 (`claude/issue-672-boxscore-tracking-capture`, with main merged in at `dcc0bdeb`)

## Objective and authorized scope

The maintainer asked for #672 per-game player tracking for all seasons, 2013–14 to 2025–26, from the CC-BY GitHub mirror found on 2026-12-20 ("Yes please, all seasons"). Agents may contact GitHub only, never NBA hosts. Per-game hustle has no mirror and stays out of scope.

## Work completed

- **Code.**
  - New `src/bil/data/boxscore_tracking_mirror_672.py`, with three steps:
    - `fetch`: a shallow, sparse, blob-filtered clone of the pinned commit, with a tree-SHA check;
    - `import`: per-file git-blob verification, written into the #714 store as `track` observations;
    - `build`: a cross-check against #670 appearances that fails closed, then the #714 `write_build`.
  - Two additions to `boxscore_tracking.py`, both backward compatible: `rows_as_of(..., endpoints=None)`, and `write_build(..., attribution=, extra=)`.
- **Tests.** `tests/test_boxscore_tracking_mirror_672.py` has 17 tests. A local git repo stands in for GitHub, so the real fetch path runs.
- **Docs.**
  - The #672 record: an update note, the corrected audit verdict and table row, and a new §6.
  - ADR-0090.
  - The `docs/data-sources.md` row.
- **PR #714.** I merged main into it to resolve its `docs/data-sources.md` conflict, and pushed the result as `dcc0bdeb`. Its earlier CI failure was the mypy breakage in #715, which main has since fixed.
- **Private data.**
  - `data/raw/boxscore-tracking-672/mirror-sdv-7f342b77`, the clone.
  - `data/raw/boxscore-tracking-672/store`, the #672 store with one import run.
  - `data/processed/boxscore-tracking-672/mirror-v1` and `mirror-v2`, each a parquet plus `coverage.json`. v2 was rebuilt after the review fixes and its parquet is byte-identical to v1.

## Key decisions and discoveries

- The 2026-12-16 #672 audit missed `hoopR-nba-stats-raw`. Its `boxscoreplayertrackv3` files are the same V3 payloads, and all 16,758 in scope pass the #714 parser unchanged.
- **Pin by tree SHA, not by 17k per-file hashes.** Git object names are content hashes, so the tree pin fixes every byte. The import re-hashes the checked-out files to catch local edits.
- **Timestamps.**
  - `observed_utc` is the payload's `meta.time`, the publisher's fetch. Every value falls between 2026-07-02 and 2026-07-23.
  - `received_utc` is our fetch time, 2026-12-21.
  - The rows are therefore retrospective only.
- **Cross-check keys on team.** A first check keyed only on game and player showed 870 false "tracked but absent" rows. These were trade-day duplicates in #670: an `absent` row for the old team and a played row for the new one. Keyed on team as well, the agreement is exact.
- `rows_as_of` needed an endpoint subset. Without it, every track-only row would fail the strict tier forever because of the missing hustle observation.

## Verification performed

| Check | Actual result |
| --- | --- |
| Module `fetch` from GitHub | Pass: 16,758 files, about 25 s, tree `843e0f77…` matched |
| Module `import` | Pass: 16,758 ok, no scheduled `002`/`004` game without a file |
| Module `build` with #670 v2 appearances | Pass: 432,275 rows; 355,965 played rows agree with #670 (none off by more than 60 s); 70 canonical appearances under 1 minute untracked; 37 play-in games untracked, as expected |
| Per-season sanity (per 48 minutes) | 4.2–4.3 mph, 3.3–3.7 miles, 78–82 touches, stable across seasons |
| `pytest tests/test_boxscore_tracking_mirror_672.py tests/test_boxscore_tracking.py` | 40 passed |
| `ruff check .`, `ruff format --check .`, `mypy src` (strict) | Pass |
| Independent review | See the PR |

## Blockers and remaining risks

- **Per-game hustle.** No mirror exists, and the ADR-0051 capture is blocked while `/stats/` times out.
- **2026–27.** The mirror holds 424 regular-season games so far. Adding them needs a later pin and a refreshed schedule.
- **Revisions.** Whether NBA revises tracking box scores after the fact is not established. The publisher's July 2026 fetch is the only vintage.

## Next actions

1. Merge #714 after its CI passes, then this PR after review and CI.
2. After the 2026-12-31 freeze: the criterion 3 ablation on the retrospective tier, under a new protocol issue.
