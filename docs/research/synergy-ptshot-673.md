# Season-level Synergy play types and closest-defender shot tables: audit, pin and capture contract

**Date** 2026-12-16 · **Issue** [#673][issue] (optional M12 data upgrade; related #48, #546, #547, #666) · **Evidence class** Original engineering, **Documented** source metadata · **Authority** ADR-0051 (open GitHub mirrors; maintainer-run capture of official NBA Stats tracking and shot tables). NBA data are attributed to NBA.com.

The project has season tracking dashboards (`player_tracking_*`), but no play-type profile and no shot-difficulty split. This record does four things. It audits the permitted mirrors for Synergy play types (`synergyplaytypes`) and the player shot dashboards (`leaguedashplayerptshot`). It pins the mirror copy of the first. It specifies a capture of the second that the maintainer runs. It defines the clock for both. No NBA host was contacted, and no feature was tested against an outcome.

## Verdict

| Question | Answer |
| --- | --- |
| Synergy play types in a permitted mirror? | **Yes.** SportsDataverse `nba_stats_synergy` holds 2015–16 to 2025–26 at player grain. 198 regular-season `totals` assets are pinned and captured. |
| `LeagueDashPlayerPtShot` in a permitted mirror? | **No.** Route: maintainer-run capture, `python -m bil.data.synergy_ptshot capture-ptshot` (ADR-0051 guard). It takes 220 requests for 2015–16 to 2025–26 (20 per season). **The 2026-12-17 maintainer pilot timed out because the `/stats/` API refuses these requests (§5), so no PtShot data exist.** |
| Join to canonical `player_id` | Synergy: **4,774 of 4,774** player-seasons after three verified alias rows (§2). |
| Coverage | Synergy players account for 96.7%–98.6% of regular-season minutes each season. A few high-minute players are missing entirely (§2). |
| Clock | **Lag-1 only.** A season's rows are usable at origins in a later season. All rows are a retrospective tier. |
| #666 test (criterion 3) | **Not run.** #666 is closed, and the maintainer decided on 2026-12-15 not to re-tune before the 2027-01-01 trial. |

## 1. Mirror audit (2026-12-16)

All requests went to GitHub (`api.github.com`, `github.com`, `raw.githubusercontent.com`). There were about 15 API calls (the release tag listing and release inventories). Downloads were three build scripts from `hoopR-nba-stats-data`, three nba_api reference files, three sample assets, and the pinned assets themselves: 198 to hash the pins and 198 for the capture.

| Source | What it holds | Verdict |
| --- | --- | --- |
| SportsDataverse `nba_stats_synergy` (published 2026-09-02, 830 assets) | `{season_type}_{play_type}_{offensive,defensive}_{pergame,totals}_{season}.parquet`, ending years 2016–2026, plus 2027 assets that are being refreshed (the 2027 isolation asset was rewritten 2026-12-16). The build script (`synergy_cli.py`) compiles stats.nba.com `synergyplaytypes` payloads that `hoopR-nba-stats-raw` archived, with "24 headers, one row per player". It is player grain, keyed by NBA `player_id` and `team_id`. | **Use.** Regular-season totals for 2016–2026 are pinned. |
| SportsDataverse `nba_stats_leaguedash` (871 assets) | `player_tracking_{catchshoot,pullupshot,drives,…}` and `player_stats_*`. No `ptshot`, closest-defender, shot-clock, dribble or touch-time table. Its scraper (`scrape/leaguedash.py`) has no PtShot variant. | No PtShot |
| SportsDataverse `nba_stats_shot_quality`, `nba_shot_value`, `nba_playtype` | `shot_quality` covers only 2026 and 2027. `nba_shot_value` and `nba_playtype` are SportsDataverse-modelled products (cards, xFG), not NBA tables. | Not used (not official tables; modelled outputs would need their own admission) |
| Shufinskiy `nba_data` | Per the #672 audit: `nbastats`, `nbastatsv3`, `cdnnba`, `datanba`, `pbpstats`, `shotdetail`, `matchups` | No PtShot |

**Endpoint reference (Documented).** The nba_api definition of `LeagueDashPlayerPtShot` (MIT, `swar/nba_api` `master`) lists 35 query parameters and the `LeagueDashPTShots` result set: `PLAYER_ID`, `PLAYER_LAST_TEAM_ID`, `GP`, `G`, FGM/FGA, and 2- and 3-point makes and attempts. Its shot-clock values are `24-22`, `22-18 Very Early`, `18-15 Early`, `15-7 Average`, `7-4 Late`, `4-0 Very Late` and `ShotClock Off`. The closest-defender, dribble and touch-time strings are **Inferred** from the NBA.com filter labels (`0-2 Feet - Very Tight` … `6+ Feet - Wide Open`, `0 Dribbles` … `7+ Dribbles`, `Touch < 2 Seconds` … `Touch 6+ Seconds`). The pilot confirms them, and two guards catch a wrong string (§3).

## 2. Synergy pin and build

`SYNERGY_PINS` (`bil.data.synergy_pins_673`) holds the SHA-256, size and release asset ID of 198 assets: 11 seasons × (11 offensive + 7 defensive play types), regular season, `totals`. The 2027 in-season assets are excluded, because the publisher rewrites them. `capture-synergy` downloads only pinned bytes into a new read-only directory with a manifest. A later download that differs means the mirror changed, and a deliberate repin is needed.

The capture is at `data/raw/synergy-673/mirror-2026-12-16/` (manifest SHA-256 `c176f905…`). Build `data/processed/synergy-673/v1/`:

- `synergy_player_team_season.parquet`: 64,128 rows, one per (season, player, team, side, play type). It carries the native counts (`gp`, `poss`, `pts`, `fgm`, `fga`, `fgmx`), the native rates and `source_player_id`.
- `synergy_player_profile.parquet`: 4,774 rows, one per (season, player). For each side and play type it has possessions, points and share. Share is the play type's possessions over the player's possessions across that side's listed play types. Traded players' team rows are summed.
- `coverage.json`, which records the canonical join and the minutes coverage.

**Identity.** Three Synergy rows carry a non-NBA ID. Milos Teodosic is `267634` in 2017–18 and 2018–19, where the NBA ID is `1628462`. Mike James is `2229` in 2020–21, where the NBA ID is `1628455`. Each was checked against the NBA Stats `player_bio` name and team for the season and against the #670 appearance table. `SYNERGY_ID_ALIASES` maps exactly these (season, source ID, team) keys and keeps `source_player_id`. After the aliases, every player-season joins to a canonical player with a regular-season appearance.

**Missingness (Documented here; cause not established).** The endpoint lists only players with possessions in a play type, so a missing play type is **missing, not zero**, and shares cover listed play types only. Besides that filter, a few high-minute players have no rows at all: Thaddeus Young in 2016–17 to 2021–22, Cedi Osman in 2018–19 to 2021–22, and Thon Maker in 2017–18. At most two players with over 1,000 minutes are missing per season. Players in the profile account for this share of regular-season minutes:

| Season (end) | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Players listed | 396 | 390 | 423 | 430 | 438 | 446 | 477 | 448 | 441 | 441 | 444 |
| Minutes share | 98.0% | 97.1% | 97.1% | 97.3% | 98.0% | 97.6% | 98.3% | 98.6% | 97.5% | 97.2% | 96.7% |
| Players over 1,000 min missing | 0 | 1 | 2 | 2 | 2 | 2 | 1 | 0 | 0 | 0 | 0 |

Whether the gaps come from the upstream endpoint or the mirror's archive is **not established**. A consumer must treat a missing profile as missing and must not impute it as an average role.

## 3. PtShot capture contract

`capture-ptshot` reuses the ADR-0051 client and store through the new shared helper `bil.data.maintainer_capture`. That helper is the #672 capture loop, generalized to a list of keyed requests. `local_capture.py` is unchanged.

- **Guard.** It refuses unless `BIL_MAINTAINER_CAPTURE=1` is set and `--confirm-maintainer-run` is passed. `run_capture` applies the guard itself, so a programmatic caller cannot skip it. Request metadata may not overwrite receipt fields.
- **Requests.** Per season and season type, there is one overall request plus one per range: closest defender (4), shot clock (7, including `ShotClock Off`), dribbles (5) and touch time (3), for 20 in all. Every request sends all 35 parameters, empty unless set, at `PerMode=Totals`. The default is the regular season for 2015–16 to 2025–26, which is 220 requests, about 10 minutes at the default 2.5 s spacing. `--season-types regular-season,playoffs` doubles that. In-progress seasons are refused, because they are not lag-1 priors.
- **Validation equals the parser.** A payload counts as captured only if it has a non-empty `LeagueDashPTShots` set with the required headers, unique positive player IDs and finite non-negative counts. If the response echoes `parameters`, the range, season and season type must equal the request. An echo mismatch catches a range string the server rewrote.
- **Partition check at build.** Each dimension partitions the tracked shots. The build raises in three cases. A range's league FGA reaches the overall FGA, which means the server ignored the filter, even when the dimension is incomplete. A range table has no overall table to check it against. Or a complete dimension sums to more than 1.02 × the overall FGA. A ratio below 1 (untracked shots) is reported in `coverage.json`.
- **Store, resume and stop rules.** These are the same as #672. Bytes are immutable by SHA-256 and invalid bytes are kept. Each attempt is logged with `observed_utc` and `received_utc`. A rerun skips captured keys and tries never-attempted keys first. A run stops at `--max-requests` (default 500) or after 5 consecutive failures, which exits with status 2.

The build writes `ptshot_player_season.parquet`: one row per (season, season type, dimension, range, player) with GP, G and FG/2P/3P makes and attempts, plus the receipt fields.

## 4. Clock

`prior_season_rows(rows, origin_date, origin_utc=None)`:

- **Lag-1 (always).** It keeps `season_end < origin_season_end(origin_date)`. Seasons turn over on 1 August, except that origins from 2020-08-01 to 2020-10-11 belong to 2019–20, the bubble restart whose Finals ended 2020-10-11 (`LATE_SEASON_LAST_GAME`). A season's totals never feed an origin inside that season, including its playoffs. The 1 August turnover is later than the 1 July boundary some M12 code uses. It is conservative, because a July origin does not yet see the season just finished, and the 2020–21 Finals ran to 2021-07-20.
- **Strict tier (`origin_utc`).** It also needs a `received_utc` earlier than the origin. Mirror rows have no receipt, and every PtShot back-capture is received in December 2026 or later, so no historical origin has strict rows.
- **Retrospective tier (no `origin_utc`).** Values as served at capture, after any NBA revision. Synergy reclassifies possessions after the fact, and whether it does so after season end is **not established**. A study may use this tier only if its protocol names it, as with the existing lagged tracking dashboards.
- **Build integrity.** The build refuses Synergy IDs that have no canonical appearance, so a repin that brings a new non-NBA ID fails until the alias table is extended. Rows are ordered by every column, so a rebuild is byte-identical (checked). Manifests, coverage records and tables are read-only (0444). The Synergy download refuses non-GitHub URLs and redirects.

## 5. Maintainer run

```sh
export BIL_MAINTAINER_CAPTURE=1
STORE="$PWD/data/raw/ptshot-673"
# 1. Pilot: 2025-26 overall + 4 closest-defender ranges (5 requests). Check the manifest, then build.
uv run python -m bil.data.synergy_ptshot capture-ptshot "$STORE" --pilot --confirm-maintainer-run
uv run python -m bil.data.synergy_ptshot build data/interim/ptshot-673-pilot --ptshot-store "$STORE"
# 2. Full back-capture (resumes; 215 more requests).
uv run python -m bil.data.synergy_ptshot capture-ptshot "$STORE" --confirm-maintainer-run
# 3. Combined build into a new directory.
uv run python -m bil.data.synergy_ptshot build data/processed/synergy-ptshot-673/v1 \
  --synergy data/raw/synergy-673/mirror-2026-12-16 --ptshot-store "$STORE" \
  --appearances data/processed/appearance-670/v2/appearances.parquet
```

Stop and report if the pilot returns 403s, timeouts or validation failures. A failure would be an echo mismatch or an empty rowSet, which would mean a range string is wrong. If the pilot build's `close_def` ratio is near 1.0, the strings are right. The client sends the ADR-0051 movement-capture headers, and whether this endpoint needs more is **not established**.

**Pilot result (2026-12-17): blocked.** The maintainer ran the 5-request pilot on the Mac mini, and every request timed out (`The read operation timed out`). The run stopped on `consecutive_failures` with no bytes received. The failed attempts are logged in `data/raw/ptshot-673/`.

Two manual `curl` probes of the overall 2025–26 URL followed:
- **Probe A** used the client's headers.
- **Probe B** used the client's headers plus `x-nba-stats-origin`, `x-nba-stats-token`, keep-alive and no-cache, with numeric parameters set to 0.

Both failed with `Recv failure: Operation timed out` after about 20 s, with HTTP status 000. Header choice therefore makes no difference. The only earlier NBA capture from this machine, the #170 postgame run on 2026-12-02, got `403 Forbidden` from `cdn.nba.com`.

**Inferred:** the refusal is specific to the `/stats/` API, not to this network. The same host serves the #55 movement JSON (`stats.nba.com/js/data/playermovement/…`) to this machine with HTTP 200 twice a day, as recently as 2026-12-20. Reruns on 2026-12-20, including through commercial VPN exits, also timed out (`Errno 60`) or failed DNS (`Errno 8`). The project treats the `/stats/` route as unavailable and does not route around the refusal. The capture code stays in place in case access changes.

## 6. Closest-defender splits from GitHub copies (2026-12-20)

With the `/stats/` route unavailable, the maintainer admitted a second route on 2026-12-20 (ADR-0089). `python -m bil.data.closest_defender_673` reads two GitHub repositories, each pinned to one commit. Every file is pinned by size and SHA-256 in `bil.data.closest_defender_pins_673`.

| Source | Content | License |
| --- | --- | --- |
| `gabriel1200/site_Data` at `9fd8ff56` | The four closest-defender bands (`very_tight`, `tight`, `open`, `wide_open`) per player-season, regular season and playoffs, 2013–14 to 2025–26: 104 CSVs with NBA player IDs and FG, 2PT and 3PT makes and attempts | **None.** Admitted by the maintainer for private, noncommercial research (ADR-0089) |
| `sportsdataverse/hoopR-nba-stats-raw` at `7f342b77` | The publisher's raw `leaguedashplayerptshot` totals without filters: 26 JSON payloads for the same seasons | CC-BY-4.0 |

The SportsDataverse payloads cannot supply the bands: every `CloseDefDistRange`, `ShotClockRange`, `DribbleRange` and `TouchTimeRange` parameter is null. They serve as an independent overall table that the bands must partition.

**Checks.**
- Every file must match its pin.
- Every CSV row needs a positive, unique player ID, whole non-negative counts, 2PT + 3PT = FG and makes no greater than attempts.
- Every JSON payload must echo the expected season, season type, `Totals` and `LeagueID=00`. Every other echoed parameter must be null, empty or 0, so the payload carries no filter.
- The #673 partition check runs league-wide.
- A new per-player check raises when a player's bands exceed his overall FGA by more than 2% plus one shot, or when he has bands but no overall row.
- Every player-season must have a canonical #670 appearance of the same season type. Playoff rows are checked against playoff appearances, because six players appear only in the playoffs, such as Ty Lawson in 2017–18. The build fails if the appearance table lacks a season.

**Results** (build `data/processed/closest-defender-673/v2`, capture manifest `76f7c080…`, parquet `90d35cc4…`):
- 46,040 rows. A rebuild is byte-identical.
- The bands sum to between 0.9972 (2025–26) and 1.0000 of overall regular-season FGA, and no player exceeds the per-player tolerance; the build would fail if one did.
- In 2025–26 the bands fall short of the overall total for 129 of 582 players. Both copies were taken late in the season at different times, which is **Inferred** to explain it.
- All 6,908 regular-season player-seasons join to the #670 canonical table. The listed players account for at least 99.99% of regular-season minutes in every season, with no player above 1,000 minutes missing.

**Still missing:** the shot-clock and touch-time splits. Neither copy has them. Dribble splits were found later in the same repository (§6a). 2026–27 is out of scope because it is in progress.

**Clock.** The rows are lag-1 and retrospective tier. They carry no receipts, so `prior_season_rows` with an `origin_utc` admits none.

**Forward sources (proposals).** SportsDataverse `nba_stats_game_report_shots` (CC-BY-4.0) carries, for every 2026–27 shot, the closest defender, contest distance and height, shot clock, release time and NBA's expected FG%. `nba_stats_shot_quality` has season averages of defender distance and pressure for qualified shooters in 2025–26 and 2026–27. A dated daily copy of the first, through the #256 mirror collector, would supply these splits prospectively. It should wait until after the freeze.

## 6a. Dribble splits from the same copy (2026-12-21)

A later search (an outside model's survey, verified here) found `dribbleshot.csv` and `dribbleshot_ps.csv` at the root of `gabriel1200/site_Data` at the same pinned commit `9fd8ff56`. The repository's own `dribble.py` shows how they were made. Each file is the `leaguedashplayerptshot` season `Totals` per player for each `DribbleRange` (0, 1, 2, 3–6 and 7+ dribbles), with no other filter, for the regular season and playoffs respectively. The two files stack all seasons, with `dribbles` and `year` columns. The maintainer asked for the build on 2026-12-21, which the ADR-0089 amendment records.

`python -m bil.data.dribble_splits_673 capture|build` pins the two files by size and SHA-256 and reuses the 26 SportsDataverse overall payloads that §6 already pins. It downloads only from GitHub and runs the §6 checks:
- league partition;
- per-player partition, with the 2% + 1 shot tolerance;
- unique positive IDs, whole counts and the shot identity;
- a canonical #670 appearance of the same season type for every player-season.

It also requires all five bins in every season and season type, and refuses a season whose bins cover less than 95% of the overall FGA.

**Results** (capture `data/raw/dribble-splits-673/github-2026-12-21`, build `data/processed/dribble-splits-673/v3`, parquet `57e699d8…`, unchanged across rebuilds):
- 42,150 rows: 2013–14 to 2025–26, regular season and playoffs. The 2026–27 rows in the files are a partial season and are dropped.
- The bins sum to exactly the overall FGA in 23 of 26 season types, every regular season and playoffs from 2013–14 to 2023–24 plus the 2024–25 playoffs, and every player in them matches exactly. The 2025–26 playoffs are 1.0003, with 4 players one shot over their overall.
- **Two regular seasons are short.** 2024–25 covers 0.9909 of overall FGA, with 193 players short; 2025–26 covers 0.9631, with 439 players short, 3 absent and 10 one or two shots over. The highest GP is 81 against 82 in the overall table, and most players are one or two games short. The copies were therefore taken one or two game days before those seasons ended (**Inferred**). Over-counts stay within the 2% + 1 shot tolerance; `coverage.json` counts them in `players_over_overall`. Each row carries `season_fga_ratio_to_overall`, so users can weight or exclude these seasons. Bin shares are barely affected.
- All 6,905 regular-season player-seasons join to the #670 canonical table, and no player with more than 1,000 minutes is missing.

**Same clock as §6:** lag-1, retrospective tier, no receipts.

**Other files, not admitted:**
- `dribbleshots.csv` and `jumpdribble.csv` are catch-and-shoot and jump-shot variants by `dribble.py`'s own code.
- `player_tracking/touches.csv` is the touches dashboard, not touch-time shooting splits.

Neither shot-clock nor touch-time splits exist in any copy found.

**Verified for later, not built:** `hoopR-nba-stats-raw` at the same pin has per-game `boxscoredefensivev2` folders for 2016–17 to 2026–27 (plus 1996–97 to 2005–06) and `gamerotation` for every season from 1995–96. It has no per-game hustle. Both are CC-BY-4.0 candidates for after the freeze.

## 7. Use and next steps

- **Acceptance criterion 3.** It needs a protocol and a new issue, because #666 is closed and re-tuning before the trial is off the table. The issue proposes role archetypes from the profile shares (priors, defensive context, vacancy redistribution) and a shot-difficulty prior for #546 and #547. Use development folds on the retrospective tier, with the missing-profile rule above.
- **In-season play types.** SportsDataverse is refreshing the 2026–27 assets during the season. A dated daily capture through the #256 mirror collector would start a strict as-of tier for in-season profiles. That is a proposal, and it should wait until after the 2026-12-31 freeze.

[issue]: https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/673
