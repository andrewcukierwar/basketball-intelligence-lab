# Agent run: #673 dribble-count shot splits from the admitted GitHub copy

- **Date:** 2026-12-21
- **Status:** Awaiting review and CI
- **Related issues:** #673
- **Branch / commit / PR:** `claude/issue-673-dribble-splits`

## Objective and authorized scope

The maintainer pasted an outside model's survey of the #673 and #672 "nice to haves" and asked "Can you tackle this now". The survey's actionable item was `gabriel1200/site_Data` `dribbleshot.csv` and `dribbleshot_ps.csv`. Its other items were marked for later, or as unavailable or paid. Agents may contact GitHub only.

## Work completed

- `src/bil/data/dribble_splits_673.py`:
  - pins the two gabriel files and reuses the 26 SportsDataverse overall pins from `closest_defender_673`;
  - `capture` downloads from GitHub only;
  - `build` reuses the closest-defender checks and adds a bin-completeness check and a 0.95 per-season coverage floor.
  - The output has the closest-defender schema plus `season_fga_ratio_to_overall`.
- `tests/test_dribble_splits_673.py`: 16 tests.
- Docs:
  - §6a in the #673 record;
  - the ADR-0089 amendment;
  - the data-sources row.
- Private data:
  - capture `data/raw/dribble-splits-673/github-2026-12-21`;
  - builds `data/processed/dribble-splits-673/v1`–`v3`, all with the same parquet.

## Key decisions and discoveries

- **Verified survey claims.**
  - The file sizes and the 13 complete seasons are as stated.
  - `boxscoredefensivev2` and `gamerotation` exist in `hoopR-nba-stats-raw` at the pinned commit.
  - The CC-BY `leaguedashplayerptshot` folder has unfiltered totals only, so gabriel is the only dribble source.
- **2024–25 and 2025–26 regular-season copies are short.**
  - They cover 0.991 and 0.963 of the overall FGA.
  - The highest GP is 81 against 82, so they were taken one or two game days before season end (Inferred).
  - These rows are kept and flagged per row rather than dropped.
  - Every other season partitions exactly, except the 2025–26 playoffs (1.0003, 4 players one shot over).
- **Not admitted:** `dribbleshots.csv`, `jumpdribble.csv` (catch-and-shoot and jump-shot variants) and `touches.csv`.

## Verification performed

| Check | Actual result |
| --- | --- |
| Real capture (28 files, GitHub only) and build | Pass: 42,150 rows; 6,905 of 6,905 regular player-seasons joined; byte-identical rebuild `57e699d8…` |
| `pytest tests/test_dribble_splits_673.py tests/test_closest_defender_673.py` | 34 passed |
| `ruff check .`, `ruff format`, `mypy src` (strict) | Pass |
| Independent review | Claude Opus `Explore` subagent: no blockers; 7 non-blocking findings, all fixed |

## Blockers and remaining risks

- Shot-clock and touch-time splits: no copy exists.
- The partial 2024–25 and 2025–26 copies are discussed above.

## Next actions

- Merge after review and CI.
- After the freeze: per-game `boxscoredefensivev2` and `gamerotation` (CC-BY), and the 2026–27 `nba_stats_game_report_shots` daily capture.
