# Per-game player tracking and hustle box scores: mirror audit and capture contract

**Date** 2026-12-16 · **Issue** [#672][issue] (optional M12 data upgrade; related #48, #216, #483, #486, #548, #666) · **Evidence class** Original engineering, **Documented** source metadata · **Authority** ADR-0051 (maintainer-run local capture of official NBA Stats tracking and hustle tables). NBA game data are attributed to NBA.com.

**Update 2026-12-21.** Per-game player **tracking** for 2013–14 to 2025–26 is now built from a CC-BY-4.0 GitHub mirror the original audit missed (§6, ADR-0090). Per-game **hustle** followed on 2026-12-25, when the same mirror added it (§7, ADR-0135).

All tracking and hustle data in the project used to be season totals (`LeagueDash*`, `LeagueHustleStatsPlayer`). They can only feed lag-1 prior-season features. This record does three things. It audits whether any permitted mirror archives these tables at player-game grain. It specifies a capture that the maintainer runs. It defines the clock under which the captured rows may be used. No capture has been run, no NBA host was contacted, and no tracking or hustle value was analysed.

## Verdict

| Question | Answer |
| --- | --- |
| Does a permitted mirror archive per-game player `BoxScorePlayerTrackV3` or `BoxScoreHustleV2`? | Tracking: **yes**, SportsDataverse `hoopR-nba-stats-raw` (found 2026-12-20; §6). Hustle: **no**. The original 2026-12-16 answer was "no" for both. |
| Route | Maintainer-run polite capture, `python -m bil.data.boxscore_tracking capture` (ADR-0051 guard). |
| Scope | 2020–21 to 2025–26 regular season and playoffs: 7,737 games and 15,474 requests (offline count from the pinned SportsDataverse schedules). Optional 2026–27 games to date. The pinned 2027 schedule lists 382 regular-season games dated through 2026-12-15, but 40 of them have no score yet, so a live run needs a refreshed schedule. |
| Usable tiers | The back-capture is a **retrospective, capture-bound** tier. Only a game captured soon after it is played can be used **strict as-of**. |
| #666 ablation | **Not run.** #666 is closed, and the maintainer decided on 2026-12-15 not to re-tune before the 2027-01-01 trial. The ablation needs the captured data and a new issue. |

## 1. Mirror audit (2026-12-16)

All requests went to GitHub (`api.github.com`, `github.com`, `raw.githubusercontent.com`), at least two seconds apart. They were about 25 API calls (release listings, trees and searches) and 10 file downloads: SportsDataverse's `package_function.json`, six nba_api reference files (one request returned 404), and one schema-check CSV per endpoint from the third-party repository below.

| Source | What it holds | Per-game player tracking or hustle? |
| --- | --- | --- |
| SportsDataverse `hoopR-nba-stats-raw` (not checked on 2026-12-16; see §6) | Raw NBA Stats JSON per endpoint, including `boxscoreplayertrackv3/<season>/<game_id>.json` for 1994–2027 folders. No `boxscorehustlev2` folder. | **Tracking yes**, hustle no |
| SportsDataverse `sportsdataverse-data` (495 release tags listed) | `nba_stats_hustle`: `leaguehustlestats{player,team}` season totals and per-game averages, 2016–2026. `nba_stats_leaguedash`: `player_tracking_*` season dashboards. `nba_tracking_value`: modelled player-season values. `nba_stats_player_boxscores`: per-game **traditional** V3 box columns only (39 columns checked on the local 2023 copy, no tracking fields; package function `load_nba_stats_player_boxscores()`). | **No** |
| Shufinskiy `nba_data` (`main` tree) | `nbastats`, `nbastatsv3`, `cdnnba`, `datanba`, `pbpstats`, `shotdetail`, `matchups` (plus WNBA) | **No** |
| GitHub repository search (`boxscorehustle`, `boxscoreplayertrack` and two broader queries) | No data repositories | — |
| GitHub code search (`deflections contestedShots2pt`, `reboundChancesTotal`) | `harman-dhami/Basketball-Prediction`: 6,757 hustle and 6,772 track CSVs, 2019–20 to 2025-03-27. One sample of each was opened: they are **team** rows (two per game), the repository has **no license**, and it was last pushed 2025-04-09. Other hits are single-game examples. | **No** (team grain, unlicensed, incomplete) |

**Endpoint reference (Documented).** The nba_api endpoint definitions and sample responses (MIT-licensed, `swar/nba_api` `master`) confirm three things. Each endpoint takes only `GameID`. The responses nest as `boxScorePlayerTrack` and `boxScoreHustle` → `homeTeam`/`awayTeam` → `players[]` → `statistics`. DNP players appear with `minutes` `"0:00"` and a comment. The test fixtures are synthetic and reproduce only this shape.

## 2. Capture contract

`bil.data.boxscore_tracking` reuses the ADR-0051 local-capture client and store (`bil.data.local_capture`). It does not modify that module, so no frozen or launchd runtime file changes.

- **Guard.** It refuses unless `BIL_MAINTAINER_CAPTURE=1` is set and `--confirm-maintainer-run` is passed. Agents must not run it.
- **Requests.** `https://stats.nba.com/stats/{boxscoreplayertrackv3,boxscorehustlev2}?GameID=<id>`, single-threaded. The default spacing is 2.5 s plus jitter, and spacing below 1 s is refused. 429 and 5xx responses are retried with backoff. Redirects off the ADR-0051 host allow-list are refused.
- **Stop rules.** A run stops after `--max-requests` attempts (default 2,500, about 1.9 hours) or after 5 consecutive failures, which signal a block or outage. The run exits with status 2 in that case. Pairs never attempted run before earlier failures, so a stretch of games with no tracking data cannot stall later runs.
- **Games.** The game list comes from local schedule files (`game_id`, `game_date`) with prefixes `002` and `004` by default. `--before <date>` keeps only games played strictly before that date. It does not ask any NBA host for the game list.
- **Store.** Response bytes are stored immutably by SHA-256, including bytes that fail validation, which are kept as evidence. Each run writes `captures/<UTC>/observations.jsonl` line by line. Each line has the URL, `observed_utc` (stamped before the request), `received_utc` (stamped after the bytes arrive), status, digest and game date. `manifest.json` follows with the counts and stop reason. It is also written when the run raises, with `stop_reason` `error: …`.
- **Validity.** A payload counts as captured only if the build parser accepts it: it parses, its `gameId` matches, both teams list players, and every player has every stat field, with numeric values. So every captured pair builds. An empty player list (tracking not posted) or a drifted schema is recorded as a failure and retried by a later run.
- **Resumable.** A rerun skips every `(endpoint, game)` pair with a valid observation in any earlier run. Failed attempts stay in their own run's log. A retry is a new, later observation, never a back-dated one.

## 3. Build and clock

`python -m bil.data.boxscore_tracking build STORE OUT` (offline) writes `player_game.parquet` and `coverage.json` into a new directory.

- One row per `(game_id, person_id)`, built from the **first** valid observation of each endpoint. Columns are prefixed `trk_` (track) and `hus_` (hustle), with the stat names in snake case (e.g. `trk_defended_at_rim_field_goals_attempted`, `hus_contested_shots_2pt`). Each row also has `team_id`, `opponent_team_id`, `is_home`, the per-endpoint `*_seconds` played and `*_comment`, plus each endpoint's `*_observed_utc`, `*_received_utc` and `*_sha256`. The parquet schema is declared in `output_schema()`, not inferred, so a column that is null in every row keeps its type.
- Percentages are not stored, because they can be derived from makes and attempts. DNP rows are kept with their `*_comment` and the seconds the API reports (`"0:00"` becomes 0, a blank becomes null). Filter on `*_seconds > 0` for players who appeared, because a DNP row's zeros are not observed activity. A player missing from one endpoint keeps nulls for it: **missing is never zero**.
- Coverage reports games per endpoint, games with both endpoints and player rows missing an endpoint.

`rows_as_of(rows, origin_date, origin_utc=None)` is the project clock:

- **Strictly-earlier date rule (always applied).** `game_date < origin_date`.
- **Strict as-of tier (`origin_utc` given, timezone-aware).** Both endpoint observations exist and were **received** before `origin_utc`. Every 2020–26 row is observed in December 2026 or later, so it fails this rule at every historical origin.
- **Retrospective tier (no `origin_utc`).** Values as served at capture time, after any NBA revision. The #216 audit found post-hoc revisions in matchup data (up to 8.8% of shared keys in the 2024–25 playoffs). Whether tracking and hustle box scores are revised is **not established**. A study may use this tier only if its protocol names it.

## 4. Maintainer run

```sh
export BIL_MAINTAINER_CAPTURE=1
STORE="$PWD/data/raw/boxscore-tracking-672"
SCHED=$(ls data/raw/m12-sdv/nba_schedule_202[1-6].parquet)
# 1. Pilot: 3 games, 6 requests. Check manifest counts, then run build into a scratch dir.
uv run python -m bil.data.boxscore_tracking capture "$STORE" --schedule $SCHED --pilot --confirm-maintainer-run
uv run python -m bil.data.boxscore_tracking build "$STORE" data/interim/boxscore-tracking-672-pilot
# 2. Back-capture in capped sessions (about 7 at the default cap). Each rerun resumes.
uv run python -m bil.data.boxscore_tracking capture "$STORE" --schedule $SCHED --confirm-maintainer-run
# 3. Optional 2026-27, using a refreshed schedule and only games already played.
uv run python -m bil.data.boxscore_tracking capture "$STORE" --schedule data/raw/m12-sdv/nba_schedule_2027.parquet --before "$(date +%F)" --confirm-maintainer-run
```

Stop and report if the pilot returns 403s, timeouts or empty player lists. The client sends the same headers as the ADR-0051 movement capture, and whether these endpoints need more is **not established**. Do not install a daily `launchd` job for this capture before the 2026-12-31 trial freeze. The burn-in (Dec 16–30) should not gain a new collector.

## 5. Use and next steps

- **Ablation (acceptance criterion 3).** This needs the captured data and a new protocol, because #666 is closed. The natural design is the issue's: earlier-only decayed or Kalman-filtered daily tracking and hustle rates, tested against box-only and prior-season-aggregate baselines. Run it on the retrospective tier for development folds, and name strict-tier evidence as prospective-only. It is not part of the 2027-01-01 trial.
- **Prospective value.** A strict as-of tier exists only from the first nightly capture onward. Starting it after the trial freeze would accumulate contemporaneous rows for an M12 v3 evaluation.

## 6. Tracking from the SportsDataverse raw mirror (2026-12-21)

**Evidence class:** Original engineering; source facts **Documented** from the pinned files.

`sportsdataverse/hoopR-nba-stats-raw` (CC-BY-4.0) stores the publisher's own captures of NBA Stats responses as JSON, one file per game for `boxscoreplayertrackv3`. These are the same V3 payloads the §2 collector would request: every one of the 16,758 files in scope passes `parse_players` unchanged. ADR-0090 admits the repository for this table.

- **Pin.** Commit `7f342b77cca796d5fa4c015cce4ceb1dd0e5c4de` (the commit #673 pins) and the tree `843e0f77…` of `nba_stats/json/boxscoreplayertrackv3`. Git object names are content hashes, so the tree pin fixes every file. The import also re-hashes each checked-out file as a git blob and refuses any that differs.
- **Scope.** Folders 2014–2026, game IDs `002` (regular season) and `004` (playoffs): 16,758 games. That is 1,230 regular-season games per season except 1,059 in 2019–20 and 1,080 in 2020–21, plus 79–89 playoff games per season. Play-in (`005`), Cup final (`006`), preseason and 2026–27 files are left out. Pre-2014 folders exist, but player tracking began in 2013–14.
- **Fetch.** `python -m bil.data.boxscore_tracking_mirror_672 fetch CLONE` makes a shallow, blob-filtered, sparse clone from GitHub, about 25 s and 520 MB. No NBA host is contacted.
- **Import.** `import CLONE STORE --schedule ...` writes the files into the §2 store as endpoint `track`, so a later maintainer hustle run reuses the store and does not re-request tracking. `game_date` comes from the local SportsDataverse schedules. Every mirror game has exactly one date, and every scheduled `002`/`004` game in the seasons has a file. `observed_utc` is the payload's `meta.time`, the publisher's fetch. All 16,758 fall between 2026-07-02 and 2026-07-23. `received_utc` is our fetch.
- **Build gate.** `build STORE OUT --appearances <#670 appearances.parquet>` compares every row with the canonical #670 appearances, keyed by game, player **and team**, because a player traded that day has an `absent` row for the old team. It refuses on any of the following:
  - a game missing from the appearances;
  - a tracked player with minutes but no canonical played row;
  - a time difference over 60 s;
  - a canonical played appearance of a minute or more with no tracked time.
- **Result** (`data/processed/boxscore-tracking-672/mirror-v1`, private):
  - 432,275 player rows across 16,758 games.
  - 355,965 played rows agree with #670, none off by more than 60 s.
  - 70 canonical played appearances of under a minute have zero tracked time.
  - The 37 appearance games with no tracking rows are the play-in games, which are out of scope.
  - Per-48-minute means are stable across seasons, as a sanity check: 4.2–4.3 mph, 3.3–3.7 miles and 78–82 touches.
- **Clock.** The rows are a **retrospective** tier: values as served in July 2026, after any revision. `rows_as_of(..., endpoints=["track"])` checks only tracking's `received_utc`, so track-only studies are not disqualified by the missing hustle observation. No historical origin passes the strict tier.

```sh
D="$PWD/data"
M="$D/raw/boxscore-tracking-672"
S=()
for y in $(seq 2014 2026); do S+=("$D/raw/m12-sdv/nba_schedule_$y.parquet"); done
uv run python -m bil.data.boxscore_tracking_mirror_672 fetch "$M/mirror-sdv-7f342b77"
uv run python -m bil.data.boxscore_tracking_mirror_672 import "$M/mirror-sdv-7f342b77" "$M/store" --schedule "${S[@]}"
uv run python -m bil.data.boxscore_tracking_mirror_672 build "$M/store" "$D/processed/boxscore-tracking-672/mirror-v1" --appearances "$D/processed/appearance-670/v2/appearances.parquet"
```

**Still open on 2026-12-21:** per-game hustle (now in §7), 2026–27 tracking (the mirror has 424 regular-season games so far, which a later pin can add), and the criterion 3 ablation, which waits until after the trial freeze.

## 7. Hustle from the same mirror (2026-12-25)

**Evidence class:** Original engineering; source facts **Documented** from the pinned files; zeros for missing rows are an assumption (**Inferred**).

On December 25, 2026 the mirror added `hustlestatsboxscore`, one file per game, and now adds each night's games. `bil.data.stats_mirror` reads it at commit `b45c20fc` into `hustle.parquet` (`data/raw/stats-mirror-946-v1`).
`bil.data.hustle_games_946` joins it to the box scores and to the tracking table: `data/processed/boxscore-tracking-672/mirror-v3`, 443,087 rows and 17,251 games, private. `mirror-v2` stays for the models that pin it.

- **Coverage:** every regular-season, playoff and play-in game of 2016-17 to 2025-26 and the Cup finals from 2023; 453 games of 2026-27; all 86 playoff games of 2016 and nine regular-season games of 2015-16. The NBA began in the 2016 playoffs.
- **Against the box scores:** of 272,718 rows, 14 differ by over a second in minutes and two in points. No row lacks a box score, and every row is in the table.
- **Against the NBA's own season totals**, player by player: from 2016-17 on, no category is off by more than 0.31% in a regular season or 1.2% in a playoffs (one charge of 83). The few games of 2015-16 fit worse, with up to 3.7% in the playoffs and 9% in
  the nine regular-season games. The manifest has the largest difference of each season.
- **Players without a row: zeros, by assumption.** 4.6% of players who played have no row: 59% of those under three minutes and 0.06% of those over 30. The table gives them zeros and marks them in `hus_no_row`.
  Only 0.1% of them blocked a shot (33% of listed players) and 2% had a steal (49%), so they had few events at most. It is not proven: 217 listed players have only zeros, so the feed does not simply leave out empty lines, and 15 players without a row did
  block a shot. The feed's team lines do not help, since they only add up the listed players, points included.
- **Not recorded is null.** Box outs, and loose balls by offense and defense, begin in 2017-18, but the feed says 0 before. In 2018-19, nine games lack contests, screens and box outs, two lack deflections and three loose balls. A category that is 0 for both teams
  together is null for that game. Loose balls and box outs have become rare enough for a true 0, so after 2018-19 they are null only if contests, deflections or screens are 0 too, which happened once. Charges are null only where contests are. Once a category had begun,
  under 1% of its values in a regular season are null, and 1.5% in the 2019 playoffs.
- **Counting changed over the years.** Per regular-season game, contested shots fall from 127 in 2016-17 to 76 this season, loose balls from 17 in 2017-18 to 7, and box outs from 58.5 in 2017-18 to 12.5. Compare players within a season only.
- **Clock:** a retrospective tier, as served in December 2026. `hus_received_utc` is null, so the strict rule of `rows_as_of` rejects these rows.

```sh
python -m bil.data.stats_mirror fetch CLONE hustlestatsboxscore --commit b45c20fc4df396cd168fcfb8cdaffebf6ebfd231
python -m bil.data.stats_mirror build CLONE hustle data/raw/stats-mirror-946-v1
python -m bil.data.hustle_games_946 data/raw/stats-mirror-946-v1 data/raw/stats-mirror-936-v2 data/raw/stats-mirror-936-v3 \
  data/processed/boxscore-tracking-672/mirror-v2/player_game.parquet data/processed/boxscore-tracking-672/mirror-v3
```

[issue]: https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/672
