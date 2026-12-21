# Agent run: #674 ESPN G League collector

- **Date:** 2026-12-21
- **Status:** Awaiting maintainer probe and capture. Code, tests and docs are done.
- **Related issues:** #674 (G League part of criterion 2), #673 (the `/stats/` refusal), #55 (existing ESPN capture)
- **Branch / commit / PR:** `claude/issue-674-gleague-espn`

## Objective and authorized scope

The official G League route (`stats.nba.com/stats/leaguegamelog?LeagueID=20`) is refused. On 2026-12-20 the maintainer approved test requests to ESPN's site API, and on 2026-12-21 asked for a collector ("Yes"). Agents do not run the capture.

## Work completed

- **`src/bil/data/gleague_espn_674.py`:**
  - `probe`: one scoreboard per season, to find where ESPN coverage starts, plus one box score per covered season to confirm the columns.
  - `capture`: daily scoreboards from 15 October to 30 April, then box scores of the completed regular-season and playoff games they list, in passes within one request budget.
  - `build`: a 0444 parquet per (event, athlete), with `nba_player_id` from the pinned `nba_crosswalk` and a `coverage.json`.
  - `rows_as_of`: the as-of reader.
- **Tests:** `tests/test_gleague_espn_674.py`, 25 offline tests on synthetic payloads.
- **Docs:** §4 of the #674 record, an ADR-0085 amendment and the `docs/data-sources.md` row.

## Key decisions and discoveries

- **The date parameter works.** One more agent request (the scoreboard for 2023-01-16, the fifth in all) confirmed that ESPN honors `dates`: it listed 8 games and reported season 2023. An empty day that reports the current season means no data for that season. The probe uses this.
- **Single free throw.** ESPN points exceed 2PT + 3PT + FTM for 12 of 21 players in the probe game, which fits the G League one-free-throw rule (**Inferred**). The build stores `ft_points` and reports, without raising, rows outside one to three points per make. Rebound mismatches are reported the same way.
- **Scoreboard day.** A game may start on the requested Eastern day or the next one, to cover late Pacific tips. Duplicates within one day are rejected, and a game listed on two days is merged.
- **Guard.** `capture_all` requires the confirmation argument, so a caller cannot skip it with only the environment flag set.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q tests/test_gleague_espn_674.py` | 25 passed |
| Independent review (fresh Claude Opus subagent) | Two blockers, both fixed with tests. (1) The pass loop re-queued permanently failing requests until the budget ran out; a new pass now needs newly listed games. (2) Some malformed payloads raised past the validators and crashed every rerun on the same key; validators now catch every exception. Suggestions also taken: skip unfinished events before checks, allow blank minutes and +/-, add a box-score check to the probe, report listed games per season, and correct the doc wording. |
| Parsers run on the real probe payloads (scratch only, not committed) | The 2023-01-16 scoreboard gave 8 games and season 2023. Box score 401481875 gave 21 rows, 0 free-throw points out of range and 0 rebound mismatches. |
| ruff, `mypy` on the module | Clean |
| Live capture | Not run. It is maintainer-only. |

## Blockers and remaining risks

- ESPN coverage before 2022–23 is unknown, and the probe decides it.
- The ESPN API is undocumented and may change. The validators fail closed.
- The ESPN terms caution (Disney) applies: private, noncommercial use only.

## Next actions

1. Maintainer: run `probe`, then `capture --first-season <first covered>`, then `build`. The commands are in §4 of the record.
2. Report the probe output and the `coverage.json` consistency counts on #674.
