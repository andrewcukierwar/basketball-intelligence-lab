# Agent run: Synergy play types and closest-defender shot tables (#673)

- **Date:** 2026-12-16
- **Status:** The Synergy pin and build are complete. Code and docs are reviewed. The PtShot pilot (2026-12-17) timed out because the `/stats/` API refuses these requests, so the PtShot route is unavailable. On 2026-12-20 the maintainer admitted a GitHub copy of the closest-defender bands (ADR-0089), and those are built for 2013–14 to 2025–26. Shot-clock, dribble and touch-time splits remain missing.
- **Related issues:** #673 (related #48, #546, #547, #666, #672, #674)
- **Branch / commit / PR:** `claude/issue-673-synergy-ptshot`

## Objective and authorized scope

On 2026-12-16 the maintainer asked the lead session to tackle #673, an optional issue whose criteria apply "when authorized". The three acceptance criteria:

1. Check the SportsDataverse mirror for Synergy play types and `LeagueDashPlayerPtShot`, and otherwise write a maintainer-run capture under ADR-0051.
2. Store content-addressed, read-only artifacts with SHA-256 manifests, joined to canonical `player_id`.
3. Verify the lag-1 boundary and test incremental value in #666.

Constraints: agents never request NBA hosts (ADR-0051, robots.txt), and nothing changes before the 2027-01-01 trial freeze.

## Work completed

- **Audit (criterion 1).** SportsDataverse `nba_stats_synergy` carries player-grain Synergy play types for 2015–16 to 2025–26. No permitted mirror carries PtShot. See [the record](../research/synergy-ptshot-673.md#1-mirror-audit-2026-12-16).
- **`bil.data.maintainer_capture`.** The #672 guarded, resumable capture loop, generalized to a keyed request list. #674 reuses it.
- **`bil.data.synergy_ptshot`.**
  - Pins 198 regular-season `totals` assets in `synergy_pins_673` and downloads them from GitHub only.
  - Adds a maintainer-run PtShot capture: 20 requests per season, 220 for 2015–26.
  - Adds an offline build and the `prior_season_rows` clock.
- **Private data (criterion 2, Synergy).** Capture at `data/raw/synergy-673/mirror-2026-12-16/` (manifest `c176f905…`). Build at `data/processed/synergy-673/v1/`: 64,128 long rows and 4,774 profile rows, with a 100% canonical join after three verified alias rows. Rebuilds are byte-identical.
- **`bil.data.closest_defender_673` (2026-12-20).** Pins 104 `gabriel1200/site_Data` band CSVs and 26 SportsDataverse `hoopR-nba-stats-raw` overall payloads by commit, size and SHA-256 (`closest_defender_pins_673`). It downloads from `raw.githubusercontent.com` only. The build validates every row and checks the bands against the overall totals, league-wide and per player. Capture at `data/raw/closest-defender-673/github-2026-12-20/` (manifest `76f7c080…`). Build at `data/processed/closest-defender-673/v2/`: 46,040 rows, parquet `90d35cc4…`, all 6,908 regular-season player-seasons joined, playoff rows matched to playoff appearances, and at least 99.99% of minutes covered. The v1 directory holds the same parquet, built before the review tightened the join check. Rebuilds are byte-identical.
- **Tests.** `tests/test_synergy_ptshot.py`, `tests/test_maintainer_capture.py` and `tests/test_closest_defender_673.py`, all offline and synthetic.
- **Docs.** The research record and a `docs/data-sources.md` row.

## Key decisions and discoveries

- **Alternate Synergy IDs.** Two players carry non-NBA IDs: Teodosic (`267634`) and Mike James in 2020–21 (`2229`). An exact-key alias map fixes them, and the build refuses any new unknown ID.
- **Whole seasons missing.** Some high-minute players have no Synergy rows at all: Thaddeus Young 2016–17 to 2021–22, Cedi Osman 2018–19 to 2021–22, and Thon Maker 2017–18. The cause is not established. Treat them as missing, never as an average role.
- **PtShot range strings are Inferred.** The closest-defender, dribble and touch-time strings come from NBA.com filter labels. Two guards catch a wrong or ignored filter: the echoed parameters, and a build-time partition check.
- **Clock.** Lag-1 with a 1 August turnover, plus a bubble exception: origins from 2020-08-01 to 2020-10-11 belong to 2019–20. All rows are retrospective. No historical origin has strict rows.
- **No ADR for the original route.** ADR-0051 already covers SportsDataverse mirrors and maintainer-run NBA Stats tracking and shot tables.
- **ADR-0089 (2026-12-20).** The maintainer admitted the unlicensed `gabriel1200/site_Data` for private research. A search found no licensed copy of the bands. SportsDataverse's raw `leaguedashplayerptshot` captures are unfiltered, its `game_report_shots` covers only 2026–27, and its `shot_quality` covers only qualified shooters from 2025–26. The bands sum to 0.9972–1.0000 of the independent overall FGA.
- **Criterion 3 deferred.** #666 is closed, and the maintainer decided on 2026-12-15 not to re-tune before the trial.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q tests/test_synergy_ptshot.py tests/test_maintainer_capture.py tests/test_local_capture.py` | 40 passed |
| `uv run ruff check .`, `ruff format --check .` | Pass |
| `uv run mypy src/bil/data` | Pass. Full `mypy src` reports 7 pyarrow-stub errors, which also occur on `origin/main` in this environment (#715). |
| Independent review (fresh Claude Opus subagent, exact staged diff) | One blocker: the 1 August turnover leaked 2019–20 into its bubble playoffs. Ten suggestions, including partition-check gaps, guard placement, metadata collisions, redirects, ordering, file modes and the unknown-ID policy. All fixed with tests, except the #672 helper adoption, which becomes a follow-up. A re-review in the same context confirmed the blocker resolved with no new blockers. Its one further suggestion, an upper bound on `origin_utc`, was then fixed in the lead with a test and not re-reviewed. |
| `uv run pytest -q tests/test_closest_defender_673.py`; ruff; `mypy` on the new modules | 18 passed (this file only); clean |
| Independent review of the closest-defender diff (fresh Claude Opus subagent) | One blocker: the ID check skipped seasons missing from the appearance table. Fixed: appearances are now required, a missing season or season type fails the build, and playoff rows are checked against playoff appearances. Also fixed: every echoed filter parameter is checked, and the doc wording is tighter. |
| Live PtShot capture | **Agents did not run it**, because they may not request stats.nba.com. The maintainer pilot on 2026-12-17 timed out on 5 of 5 requests. Two manual `curl` probes, one with the client headers and one with full browser-style headers, also timed out (`Recv failure`). |

## Blockers and remaining risks

- **PtShot is blocked.** `stats.nba.com/stats/` timed out on every attempt, whatever headers or network were used, including VPN exits on 2026-12-20. The movement JSON on the same host still returns 200, so this is **Inferred** to be a refusal at the endpoint level. The project does not route around it. The range strings remain unverified.
- **Synergy revisions.** Whether Synergy totals are revised after season end is not established, so the data stays retrospective tier.
- **CI.** CI fails on unpinned mypy until #715 is resolved.

## Next actions

1. Shot-clock, dribble and touch-time splits: no route while the `/stats/` API refuses these requests. Proposal for after the freeze: dated daily copies of SportsDataverse `game_report_shots` ([§6](../research/synergy-ptshot-673.md#6-closest-defender-splits-from-github-copies-2026-12-20)).
2. After the trial freeze, consider a dated daily capture of the in-season 2027 Synergy assets through the #256 mirror collector.
3. Open a protocol issue for criterion 3 after the trial freeze. Synergy role archetypes can be evaluated now. A closest-defender shot-difficulty prior can be evaluated now from the ADR-0089 table.
