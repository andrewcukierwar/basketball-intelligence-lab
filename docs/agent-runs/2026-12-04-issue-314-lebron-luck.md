# Agent run: LEBRON luck-adjusted possession outcomes (#314)

- **Date:** 2026-12-04
- **Status:** Awaiting review
- **Related issues:** #46, #314; feeds #317 and #318
- **Branch / commit / PR:** `claude/issue-314-lebron-luck`. The PR is linked from #314.

## Objective and authorized scope

The maintainer asked for the open LEBRON issues to be worked autonomously, one by one, with subagents used only for independent review. #314 asks for luck-adjusted points per canonical possession for variants A, B, C and N, on a season clock and a strict as-of clock. It also asks for synthetic tests, magnitudes by season and team, and a content-addressed manifest.

## Work completed

- **`src/bil/models/lebron/luck.py`:**
  - Verified inputs, plus the attempt classes from the source play-by-play (V2 "3PT", V3 `shotValue`).
  - Ownership rules, box-log p̂ on both clocks, and per-possession adjusted points.
  - Per-season invariants, diagnostics and a `--summary` mode.
- **`tests/test_lebron_luck.py`:** S6's worked-example arithmetic, padding, classification, synthetic ownership and as-of strictness.
- **Docs:**
  - `docs/research/lebron-luck-adjustment.md` and its JSON summary (aggregate only).
  - Amended spec §3.1 and §4: p̂ now comes from box logs, and the prior-season padding rule is stated.
- **Private build:** `data/processed/lebron-luck-v3/`, 19 seasons, 4,038,031 rows and 1,719,943 attempts, manifest SHA-256 `f2290c68…d791`.

## Key decisions and discoveries

- **Ownership:**
  - `score_allocation` reproduces `model_points` exactly, so makes follow it.
  - Event ranges overlap at boundaries, so misses need the offense-team condition. With it, the range rule matched every allocated make on 2018–19.
- **Free throws:** technical and flagrant FTs are never allocated, so they are excluded. Classification uses the description text.
- **Silver 2025–26:** contains 1,140 V3 team `Heave` events with no shooter. They are not adjusted.
- **p̂ source:** pinned box logs rather than pilot events. They cover non-accepted games and the prior seasons the cohort lacks. This is a recorded change to spec §4.
- **Level shift:** season-clock adjustments average about −1 per 100. Review showed the cause is mostly outcome-dependent selection: dropped `multiple_lineups` possessions shoot 27–32% from three. Period-end heaves account for only about 0.3 of the 1.0-point gap. The shift varies across teams (SD 0.27–0.51 per 100), so the note no longer calls it uniform, and it proposes a model-row p̂ sensitivity for #318.
- **Coverage:** only 51–56% of owned FTs and 87–90% of owned 3PA fall in model rows. The note and JSON now report this.
- **Attempt-level output:** `<season>.attempts.parquet` ties each adjusted attempt to its event, shooter, teams and possession (acceptance criterion 3).
- **Falsification:** possession-level variants correlate at 0.989 or higher. They still go to #318.
- **Determinism:** unordered float sums differed at 1e-15 between runs, so the per-possession sum is now ordered by event sequence. A full replay was byte-identical for all 19 files.

## Verification performed

| Check | Actual result |
| --- | --- |
| `pytest -q`, `ruff check`, `ruff format --check`, `mypy src` | 1094 passed, 3 skipped; ruff and mypy pass |
| `pytest tests/test_lebron_luck.py` | 6 passed |
| Full build, all 19 seasons | Pass: every pin, the class and score agreement, ownership counts and the points identity |
| Full replay into `/tmp` | Byte-identical, 19 of 19 |
| Independent review (fresh Opus, high effort) | Round 1: three blockers (wrong level-shift cause, unreported coverage, no attempt-level output). All fixed in the follow-up commit, along with new tests for the opponent direction, the game-type filter and cumulation, plus a timestamp-free manifest. |

## Blockers and remaining risks

- Unowned attempts number 17–100 per season and are left unadjusted.
- The level shift has to be absorbed by the #317 fit's intercept, or its centering.

## Next actions

- #315, offensive roles, is unblocked and can run in parallel.
- #317 joins `adj_*` onto rows by `game_id`, `stream_revision` and `possession_seq`. Variant A uses the shooter column for the offense fit and the team column for the defense fit.
