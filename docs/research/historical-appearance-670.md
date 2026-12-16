# Historical appearance sidecar, 2013–14 to 2025–26 (#670)

[#670](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/670) restores the players the canonical box logs leave out. The canonical BIL `player_game_logs` keep only players who entered a game. On historical folds that makes injured or inactive players, healthy scratches (DNP-CD) and players not on the roster indistinguishable. This record covers the sources, the classification, the build and its audit.

Evidence labels follow the [project plan](../PROJECT_PLAN.md) §2.

## Status

- **Built (2026-12-16).** 13 seasons (ending years 2014–2026), 17,077 games and 713,057 rows. For every season, every canonical box-log row is `played` in the sidecar, with 0 silent drops. See [Audit](#audit).
- **Not fed** to #644, #544, #489 or #667. A consumer needs its own protocol. The sidecar is postgame evidence: it describes a game after it ends and must never be a pregame feature for that game.

## Sources

All three are SportsDataverse GitHub release mirrors of stats.nba.com data. They are keyed by NBA `game_id` and `person_id`, so no name crosswalk is needed. No NBA host was contacted (ADR-0051, ADR-0083).

| Release | Upstream | Used for | Evidence |
| --- | --- | --- | --- |
| `nba_stats_player_boxscores` (`player_boxscores_{Y}`) | `boxscoretraditionalv3`, verbatim | Every player on the game's active list: minutes, official `comment` (`DNP`/`DND`/`NWT` plus a reason) and `position` | **Documented** (writer code and raw samples, `rights-sdv`). From 2017–18 on, `position` holds G/F/C for exactly the five starters. Before that it is the roster position on 6–13 players per team-game, so it is not a starter flag (all four early-season probes). |
| `nba_stats_game_rosters` (`game_rosters_{Y}`) | `boxscoresummaryv2` `InactivePlayers`, or v3 `inactives` where v2 is blank | The official inactive list, without a reason | **Documented.** The release text says "who actually dressed", but the writer code maps the inactive list, and v2 and v3 give identical IDs on game 0022500001. In every season the rows are disjoint from the box. |
| `nba_stats_game_lineups` (`nba_lineups_{Y}`, 2013–14 to 2016–17 only) | Lineup stints from play-by-play | Starters where the box has no starter flag: the first stint of period 1 | **Documented** (`starters-early`). There are exactly 5 per team-game in every game of all six seasons tested. Agreement with the official box flag is 33,090/33,090 rows in 2017–18 and 34,815/34,815 in 2023–24. |

The files are pinned by release asset ID, size and SHA-256 in `bil.data.historical_appearance.PINS`. The publisher rewrites assets in place (`--clobber`: mass rewrites on 2026-08-13 and 2026-09-30), so an unpinned re-download can change. The capture is stored in `data/raw/appearance-670/sdv-v2` (private).

ESPN's player box (`espn_nba_player_boxscores`) was used for corroboration only. **Documented** (all 13 season probes and `espn-reasons`): ESPN's `did_not_play` rows correspond to the NBA box's DNP/DND/NWT rows, not to the inactive list. Its name join reaches at most 0.11% of inactive-list players (0 of 11,015 in 2024–25). ESPN therefore cannot supply inactive reasons.

## Classification

Each (game, team, player) in a regular-season, play-in or playoff game (`game_id` prefixes 002, 005 and 004) gets exactly one row. The in-season tournament final (`006`), preseason and All-Star games are out of scope, as they are in the canonical logs.

| Listing | Rule | `status` | Legacy `contract_status` |
| --- | --- | --- | --- |
| `box_played` | Box row without a comment, and either a canonical row or positive minutes | `played` | `played` |
| `box_zero_minutes` | Box row without a comment, `0:00`, and no canonical row | `unknown` | `unknown` |
| `box_dnp` / `box_dnd` / `box_nwt` / `box_inactive` | Box comment. The reason decides (below). | `dnp_cd`, `inactive_injured` or `unknown` | `dnp` for DNP; `inactive` for DND, NWT and Inactive |
| `inactive_list` | On the official inactive list | `unknown` | `inactive` |
| `absent` | In the team's season pool, on neither list, and the team has an inactive list for that game | `not_on_roster` | `unknown` |
| `absent_unverified` | As `absent`, but the team has no inactive list for that game | `unknown` | `unknown` |

**Reasons (Original rule, audited on every distinct comment).** The text after the code is matched against explicit non-medical categories:

| Category | Matches | Status |
| --- | --- | --- |
| `coach_decision` | "Coach's Decision" in any spelling | `dnp_cd` |
| `g_league` | G League, two-way, D-League, NBDL, on assignment | `unknown` |
| `suspension` | Suspension, suspended | `unknown` |
| `transaction` | Trade, acquired, player transaction or signing, just signed | `unknown` |
| `personal` | Personal, family, bereavement | `unknown` |
| `rest` | Rest, load management, planned recovery day, maintenance | `unknown` |
| `health_safety_protocols` | Health and Safety Protocols (2020–22) | `unknown` |
| `ineligible` | Ineligible | `unknown` |
| `not_with_team` | Not With Team | `unknown` |
| `other` | Travel, training | `unknown` |
| `unspecified` | An empty reason | `unknown` |

Any other non-empty reason is `medical`, giving `inactive_injured`. Medical rows also carry the #489 severity tier. Reasons before 2017–18 are free text (`DND - Sprained Left Ankle`, 505 distinct comments in 2015–16 alone). From 2017–18 they are standard (`DND - Injury/Illness`). Variants handled include underscores (`DND_LEAGUE_SUSPENSION`), a repeated code (`NWT - NWT - Suspension`) and `Inactive - Injury/Illness`.

**Starters.** `started` comes from the box `position` from 2017–18 on, and from the first period-1 lineup stint before then (`starter_source` records which). The build fails unless every team-game has exactly five starters, all of whom played. Non-box rows have `started = false`.

**Minutes.** `minutes` is the canonical log's value when that row exists, and the parsed box minutes otherwise. The box prints `M:SS`, including a `:60` rounding artifact (`12:60` = 13 minutes, 55–79 rows per season). Sub-second appearances print `0:00` in the box but have positive canonical minutes (0–6 per season). They are `played`, because the canonical row exists.

**`not_on_roster` (Inferred).** The pool for a team-season is every player listed for that team, in the box or on the inactive list, in any in-scope game of that season. `not_on_roster` means only that the player was on neither official list for that game. The league's roster rules give him no other place on a team's game roster. He may still have been under contract on the two-way list, on assignment, on the suspended list or unsigned (`semantics-nba`, citing the CBA mirror and Coon's FAQ). The real-world spot-checks are below.

**What the sidecar cannot say.**
- The inactive list carries no reason. Injured, G League and healthy inactives are all `unknown` (legacy `inactive`).
- The #669 ledger covers only 2022–23 to 2024–25. There, 87.7% of inactive-list rows have a row in the latest pre-tip report, mostly `Out`. But the report-to-reason rule is not clean, so it is not merged here: 9,260 rows are G League tier, and the residual of 541 healthy scratches is small (`ledger-join`).
- A team-game with no inactive rows may have had no inactives or a missing capture. The asset cannot tell these apart, so absence there is `absent_unverified`.
- The publisher documents missing inactive captures for 2024–25 and 2025–26 (hoopR-nba-stats-raw#20).

## Audit

Build `data/processed/appearance-670/v1` (private): `appearances.parquet` SHA-256 `ea22578e…116d` (713,057 rows), capture manifest from `sdv-v2`. The figures are **Documented** from the build manifest.

| Season | Games (reg/PO/PI) | Team-games with inactive list | Canonical rows | Played | Silent drops | dnp_cd | inactive_injured | not_on_roster | unknown | Starters |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| 2013–14 | 1230/89/0 | 2,562/2,638 | 27,524 | 27,524 | 0 | 4,724 | 1,301 | 10,524 | 5,600 | PBP stint |
| 2014–15 | 1230/81/0 | 2,575/2,622 | 27,634 | 27,634 | 0 | 4,730 | 1,029 | 13,370 | 5,713 | PBP stint |
| 2015–16 | 1230/86/0 | 2,626/2,632 | 27,978 | 27,978 | 0 | 4,535 | 1,027 | 7,971 | 5,615 | PBP stint |
| 2016–17 | 1230/79/0 | 2,617/2,618 | 27,876 | 27,876 | 0 | 4,823 | 752 | 9,062 | 5,630 | PBP stint |
| 2017–18 | 1230/82/0 | 2,624/2,624 | 27,836 | 27,836 | 0 | 4,462 | 703 | 11,950 | 10,144 | box |
| 2018–19 | 1230/82/0 | 2,617/2,624 | 27,862 | 27,862 | 0 | 4,447 | 550 | 14,693 | 10,067 | box |
| 2019–20 | 1059/83/1 | 2,283/2,286 | 24,105 | 24,105 | 0 | 3,896 | 627 | 8,942 | 9,328 | box |
| 2020–21 | 1080/85/6 | 2,341/2,342 | 25,054 | 25,054 | 0 | 5,326 | 980 | 11,461 | 7,381 | box |
| 2021–22 | 1230/87/6 | 2,617/2,646 | 28,049 | 28,049 | 0 | 5,152 | 578 | 22,501 | 11,285 | box |
| 2022–23 | 1230/84/6 | 2,590/2,640 | 27,739 | 27,739 | 0 | 5,741 | 488 | 12,012 | 9,978 | box |
| 2023–24 | 1230/82/6 | 2,585/2,636 | 28,206 | 28,206 | 0 | 5,738 | 783 | 14,249 | 11,607 | box |
| 2024–25 | 1230/84/6 | 2,560/2,640 | 28,240 | 28,240 | 0 | 5,454 | 1,243 | 13,849 | 11,718 | box |
| 2025–26 | 1230/85/6 | 2,561/2,642 | 28,698 | 28,698 | 0 | 4,839 | 1,114 | 14,652 | 11,912 | box |

- **Totals:**
  - status: `played` 356,801, `not_on_roster` 165,236, `unknown` 115,978, `dnp_cd` 63,867 and `inactive_injured` 11,175;
  - listing: 111,549 `inactive_list`, 2,996 `absent_unverified` and 3 `box_zero_minutes`;
  - legacy `contract_status`: `played` 356,801, `dnp` 63,994, `inactive` 124,027 and `unknown` 168,235.
- **Coverage.** The box and the canonical logs hold the same 002/004/005 games in every season, with none missing either way. The canonical logs also hold preseason and All-Star games, which are out of scope.
- **Played reconciliation.** Box rows with positive minutes and no canonical row: 0 in every season. Canonical rows with a DNP comment: 0. Canonical rows on another team or missing from the box: 0.
- **2021–22** has the most `not_on_roster` rows (22,501), from the December 2021 hardship and 10-day signings. That season had 196 team-games with more than 18 listed players and 97 players listed for more than one team.
- **ESPN corroboration (every season, team-game level).**
  - Starter counts agree in 99.3–100% of matched team-games. The rare gaps are ESPN duplicate rows, and a 2017–18 ESPN game with 8 starters.
  - Thirty sampled starter sets per season match by name in all seasons, apart from `Butler`/`Butler III` in 2018–19.
  - DNP counts agree in 98.3–99.7% of team-games.
  - Positive-minute counts differ only because ESPN rounds sub-minute players down to 0.
- **Rest of phase 2.** The independent re-derivation and the real-world roster checks are summarised in the [handoff](../agent-runs/2026-12-16-issue-670.md).

## Runbook

```sh
M="$PWD"; R="$M/data/raw"
uv run python -m bil.data.historical_appearance capture "$R/appearance-670/<new-capture>"
uv run python -m bil.data.historical_appearance build "$R/appearance-670/<capture>" \
  "$M/data/processed/appearance-670/<new>" \
  --log 2014="$R/2013-14/issue-98-v1/player_game_logs.parquet" \
  --log 2015="$R/2014-15/issue-98-v1/player_game_logs.parquet" \
  --log 2016="$R/2015-16/issue-98-v1/player_game_logs.parquet" \
  --log 2017="$R/2016-17/issue-96-v1/player_game_logs.parquet" \
  --log 2018="$R/2017-18/issue-25-v1/player_game_logs.parquet" \
  --log 2019="$R/2018-19/issue-25-v1/player_game_logs.parquet" \
  --log 2020="$R/2019-20/issue-25-v1/player_game_logs.parquet" \
  --log 2021="$R/2020-21/issue-25-v1/player_game_logs.parquet" \
  --log 2022="$R/2021-22/issue-25-v1/player_game_logs.parquet" \
  --log 2023="$R/2022-23/issue-5-v2/player_game_logs.parquet" \
  --log 2024="$R/2023-24/issue-52-v1/player_game_logs.parquet" \
  --log 2025="$R/2024-25/issue-52-v1/player_game_logs.parquet" \
  --log 2026="$R/2025-26/issue-133-r3-v1/player_game_logs.parquet"
```

Capture refuses an existing directory and fails on any byte that differs from its pin. Build refuses an existing output and re-verifies every pin. It records each canonical log's SHA-256 in `manifest.json`, writes read-only files and fails closed on these checks:
- duplicate listings;
- a box/inactive overlap;
- a game without exactly two teams;
- an inactive team outside the game;
- a game missing from either source;
- a canonical row missing, on another team or carrying a DNP comment;
- a team-game without exactly five starters;
- a starter who did not play.

## Limitations

- The inactive list has no reason. See [What the sidecar cannot say](#classification).
- `not_on_roster` is defined against the official game lists, not against contracts or the two-way and suspended lists.
- The season pool is retrospective. It only enumerates candidates and is never availability evidence: a player is `not_on_roster` for a game only because he is on neither list for that game.
- The 2013–14 to 2016–17 reasons are free text. Six ambiguous ones (`Recovery`, `Rest/Rehab`) stay `medical`.
- Rights: NBA data compiled by SportsDataverse under CC BY 4.0, which grants no rights to the underlying NBA data. Use is private, noncommercial research with no redistribution.
