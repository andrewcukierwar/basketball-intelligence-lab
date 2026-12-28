# Historical transaction dates and G League / NCAA rookie priors: audit, pins and capture contract

**Date** 2026-12-16 · **Issue** [#674][issue] (optional M12 data upgrade; related #48, #170, #217, #546, #637, #666) · **Evidence class** Original engineering, **Documented** source metadata, **Inferred** where marked · **Authority** ADR-0051 and [ADR-0085](../DECISIONS.md#adr-0085--pre-nba-priors-ncaa-mirror-admission-g-league-maintainer-capture-and-the-pre-nba-clock-674). NBA data are attributed to NBA.com, and NCAA box scores to stats.ncaa.org via SportsDataverse.

#674 names two blind spots. Transactions are seen only after a player's first game with a new team, and late-draft, undrafted and two-way rookies have weak priors. This record does four things:

- It audits permitted sources and deterministic ID crosswalks for transactions, G League and NCAA logs.
- It measures how much of the transaction gap the existing #217 snapshot already closes.
- It pins and builds an NCAA season-line table keyed to NBA `player_id`.
- It specifies a maintainer-run G League capture.

No NBA host was contacted, and no feature was tested against an outcome.

## Verdict

| Question | Answer |
| --- | --- |
| Transactions | **Largely met by data on disk.** The #217 capture of the official `NBA_Player_Movement.json` (2015-07-01 to 2026-11-27) is already pinned and built (`roster-events-v2`). For 2015–16 to 2025–26, the built artifact puts a usable, unblocked arrival strictly before the first game for 83.5% of first appearances, 87.3% of in-season moves and 87.0% of offseason moves. The rest are blocked events, same-day moves that a date-only feed cannot time, and moves with no dated arrival (§2). |
| Transactions before 2015-07-01 (2014–15) | **No permitted source found.** SportsDataverse `espn_nba_transactions` holds only 2026–27, and it is ESPN-derived. |
| NCAA | **Pinned and built.** There are 60 SportsDataverse assets: stats.ncaa.org box scores for 2009–10 to 2025–26 plus the two identity crosswalks. An ID chain links 825 NBA players and 2,301 season lines. This module does no name matching, but the upstream ESPN→NBA crosswalk was itself name-matched (§3). Of 2018–19 to 2025–26 NBA debutants, 67%–88% have an NCAA line before their debut. |
| G League | **No permitted mirror.** Route: maintainer-run capture, `python -m bil.data.pre_nba_priors capture-gleague` (ADR-0051 guard), 22 requests for 2015–16 to 2025–26 (§4). **Not run: the `stats.nba.com/stats/` API refused every #673 PtShot request (2026-12-17 and 2026-12-20), so this route is Inferred to be blocked.** |
| Evaluation (criterion 3) | **Not run.** #666 is closed, and the maintainer decided on 2026-12-15 not to re-tune before the 2027-01-01 trial. |

## 1. Source audit (2026-12-16)

All requests went to GitHub. There were about 20 API calls (the paginated release tag listing and release inventories) and 63 asset downloads: the 60 pinned assets, downloaded once, hashed, cached locally and copied into the capture, plus 3 samples. One nba_api reference file was also fetched.

| Need | Candidate | Verdict |
| --- | --- | --- |
| Transaction dates | Official `NBA_Player_Movement.json` (#217 capture, SHA-256 `9de0625c…`) | **Use (already pinned).** Signing, Waive, Trade, AwardOnWaivers and ContractConverted rows, keyed by NBA player and team ID, with calendar dates and no clock. It has no G League assignments or recalls. |
| | SportsDataverse `espn_nba_transactions` | 2026–27 only, and ESPN-derived. Not used. |
| NCAA box scores | SportsDataverse `ncaa_mbb_player_box` (stats.ncaa.org, ending years 2010–2027) | **Use** 2010–2026. The 2010 file is partial (1,337 players). The 2027 asset is in progress. |
| | SportsDataverse `espn_mens_college_basketball_player_*` (ESPN) | Not needed. ESPN-derived (Disney terms), with only 2025–2026 season stats. |
| NCAA → ESPN ID | SportsDataverse `mbb_crosswalk` `mbb_player_crosswalk_{year}` | **Use.** It maps a season's stats.ncaa.org `ncaa_player_id` to `espn_athlete_id`. The publisher does not document how: `match_keys` is null on every row, and `match_method` appears to describe its Fox/Yahoo columns. The link was checked on 2018–19: 4,537 of 4,706 linked names agree exactly, and the rest are suffix or nickname variants. |
| ESPN → NBA ID | SportsDataverse `nba_crosswalk` `nba_player_crosswalk_{year}` (2002–2027) | **Use**, `exact_name` and `espn_id_carry` rows only. The publisher matched on name, game, team and jersey (`match_keys`). Its methods are `exact_name` (14,629 rows), `espn_id_carry` (156), `fuzzy_jw` (54, Jaro-Winkler) and `name_order` (19). The last two are excluded as fuzzier, along with `unmatched` rows. 20 ESPN IDs have such rows, and 18 of them lose every link. Nigel Hayes and Yao Ming still link through an accepted row. The ESPN→NBA link is therefore an upstream name match (**Inferred**), not an independent ID. |
| G League logs | SportsDataverse tags, Shufinskiy `nba_data` | None. No `gleague` or `LeagueID=20` release. |
| BartTorvik | barttorvik.com | Not audited. The site is not a GitHub mirror, so agent access would need a maintainer rights decision. |

## 2. Transactions: how much do the #217 snapshot and its build already give?

`python -m bil.data.transaction_coverage MOVEMENT ROSTER_EVENTS APPEARANCES` checks both inputs against the #217 digests. It takes every team change in the #670 appearance sidecar (canonical games, 2015–16 to 2025–26). An arrival for that player and team covers the change when:

- it is dated strictly before the first game and on or after the previous game;
- no waive falls between the arrival and the game;
- the player has no blocking event since his previous game.

In `roster-events-v2` a block, such as an arrival whose injury-report name is unverified, makes the player's membership unknown (`player_identity.blocked_players`). `ContractConverted` is not an arrival, because #217 treats it as no membership change. Output: `data/processed/pre-nba-674/transaction-coverage-v2.json`.

**Built artifact (`roster-events-v2`)**, which is what a consumer reads:

| Change | Changes | Covered | Blocked | Same-day only | No dated arrival |
| --- | --- | --- | --- | --- | --- |
| First appearance since 2013–14 (mostly rookies) | 1,128 | 942 (83.5%) | 87 | 33 | 66 |
| In-season team change | 848 | 740 (87.3%) | 16 | 87 (10.3%) | 5 |
| Offseason team change | 1,607 | 1,398 (87.0%) | 28 | 96 | 85 |

**Raw snapshot**, for comparison (no blocks): 90.2%, 89.2% and 88.3% covered. Same-day only: 66, 90 and 106.

The premise of #674's motivation, that a move is known only after the first game, does not hold for 2015–16 onward. The data on disk dates most moves strictly before the first game, at a next-Eastern-midnight, retrospective, capture-bound clock. Three residual gaps remain:

1. **Same-day transactions**, about 10% of in-season moves. A date-only historical feed cannot place them before tip. ADR-0051 authorizes daily pre-tip captures of the movement feed, which the #170 runner reads through `local_capture`, and those provide them prospectively.
2. **Blocked events.** 87 of the first appearances are blocked, mostly rookies whose report name is unverified. An approved alias-ledger extension (#217's mechanism) would unblock them.
3. **No coverage before 2015-07-01**, so 2014–15 stays uncovered.

Both audit choices err toward undercounting coverage. A waive from any team voids an earlier arrival, because roster-events waives carry no team. Only blocks dated from the previous game onward are counted, so the blocked count is a lower bound for a consumer calling `roster_at` without a recent snapshot.

Consumers wanting first-game eligibility should read `roster-events-v2` under its documented clock and blocking rule. No new transaction table was built, because a second copy of the same snapshot would add nothing.

## 3. NCAA season lines

**ID chain.** This module follows explicit ID columns and adds no name matching of its own:

1. stats.ncaa.org `player_id` → `mbb_player_crosswalk` (same season) → `espn_athlete_id`;
2. `espn_athlete_id` → `nba_player_crosswalk` (any year; `exact_name` and `espn_id_carry` rows) → NBA `player_id`.

The upstream crosswalks were themselves built by name matching (§1), so the chain is only as good as the publisher's matches.

**Rules.**
- NCAA ↔ ESPN must be one-to-one within a season.
- ESPN → NBA must be a function. An ESPN ID claimed by two NBA players is dropped, but one NBA player may have several ESPN IDs; 9 players have two.
- An NBA player with lines under two stats.ncaa.org IDs in the same season loses that season. There are none in the current build.
- The build fails on a duplicate (player, season, NCAA team) line.

**Surname check.** It only removes links: either last name must appear among the other name's tokens. It is not a wrong-person guard, because common surnames pass it. It removes none in the current build. A last-name-equality rule had removed 4 true links for one player, "David Jones" in NCAA (2020–21 to 2023–24) / "David Jones Garcia" in the NBA, so the token rule was chosen.

**Dropped rows.** 8.8% of box rows (170,235 of 1,941,521) have no stats.ncaa.org player ID. They cannot be linked and are dropped, so a season line can undercount a player's games.

**ESPN ID continuity is Inferred, and it holds only for recent cohorts.** For the 2019–20 rookies, all 85 NBA players reached through their NBA ESPN ID carry the same name in the college crosswalk. For older cohorts, ESPN's college IDs differ from the players' NBA IDs. For example, Frank Kaminsky is `56769` in college and `2579294` in the NBA. So the chain misses most players who left college before about 2016. This is the main coverage limit:

| NBA debut season (end) | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Debutants | 77 | 90 | 122 | 106 | 119 | 94 | 127 | 85 | 101 | 104 | 103 |
| With an NCAA line before debut | 18% | 26% | 34% | 67% | 77% | 80% | 80% | 88% | 80% | 81% | 88% |

Debut seasons come from the #670 table, so bubble-season debuts count in 2019–20. Debutants without a line include international and prep-to-pro players, players whose last college season is before 2010, and the legacy-ID cohorts. Closing the legacy gap would need a reviewed alias ledger (name plus college plus draft year), which is fuzzy matching. It is left as a proposal.

**Integrity.** No linked NCAA line ends on or after the player's first NBA game: 0 of 2,301 lines. That is the symptom a wrong link would most likely show.

**Build** (`data/processed/pre-nba-674/v1/`, mirror manifest `67474ebd…`). `ncaa_player_season.parquet` has one row per (NBA `player_id`, NCAA season, NCAA team). It carries games, first and last game dates, and season sums of minutes, offensive possessions, points, rebounds, assists, steals, blocks, turnovers, fouls, and FG/3P/FT/rim/mid makes and attempts.

**Clock.** `ncaa_rows_as_of(rows, origin)` keeps a season line only if its **last game** is strictly before the origin date. A season line therefore never includes a game on or after the origin. The rows are retrospective, but college box scores long precede any NBA origin that uses them.

## 4. G League capture contract

`capture-gleague` uses the shared `bil.data.maintainer_capture` helper from #673, with the same guard, receipts, resume rules and stop rules.

- **Requests.** `stats.nba.com/stats/leaguegamelog?LeagueID=20&PlayerOrTeam=P&Season=…&SeasonType=…`, one per season and season type (regular season, playoffs). That is 22 requests for 2015–16 to 2025–26. In-progress seasons are refused.
- **Validation equals the parser.** A payload counts as captured only if it has:
  - a non-empty `LeagueGameLog` with the required headers;
  - unique player-games;
  - positive player and team IDs;
  - non-negative, non-boolean counts;
  - minutes as `MM:SS` or a number.

  Any echoed `LeagueID`, `Season`, `SeasonType` or `PlayerOrTeam` must match the request. Every game ID must start with `20`, then the season-type digit (2 for regular season, 4 for playoffs), then the season's starting year, for example `20224…` for the 2024–25 regular season. NBA (`00`) and WNBA (`10`) IDs and wrong seasons are rejected. The prefix pattern is **Inferred** from NBA IDs, and the pilot confirms it.
- **Not established.** Whether stats.nba.com serves `LeagueID=20` logs to the ADR-0051 client is unknown. The official G League site uses `stats.gleague.nba.com`, which is not on the ADR-0051 allow-list, and adding it would need a maintainer decision. Showcase Cup games may sit under a season type not requested here. G League person IDs are **Inferred** to be NBA person IDs, and the build reports the overlap with NBA debuts.
- **Build and clock.** `gleague_player_game.parquet` has one row per (game, player), with minutes, counts and receipts. `gleague_rows_as_of` keeps games played strictly before the origin date. Given an origin instant, which must fall on the origin date or the next UTC day, it also requires `received_utc` before it. No back-captured row passes that test at a historical origin.

```sh
export BIL_MAINTAINER_CAPTURE=1
STORE="$PWD/data/raw/gleague-674"
# Pilot: 2025-26 regular season, one request. Stop and report on a 403, an empty log or an NBA game ID.
uv run python -m bil.data.pre_nba_priors capture-gleague "$STORE" --pilot --confirm-maintainer-run
uv run python -m bil.data.pre_nba_priors capture-gleague "$STORE" --confirm-maintainer-run
uv run python -m bil.data.pre_nba_priors build data/processed/pre-nba-674/v2 \
  --mirror data/raw/pre-nba-674/mirror-2026-12-16 --gleague-store "$STORE" \
  --appearances data/processed/appearance-670/v2/appearances.parquet
```

**Status (2026-12-20): Inferred blocked, not run.** Every `stats.nba.com/stats/leaguedashplayerptshot` request in the #673 pilot timed out, on 2026-12-17 and 2026-12-20. That held whatever headers were sent and whatever network was used, VPN exits included. The movement JSON on the same host still returns 200 to this machine, so the refusal is Inferred to be at the `/stats/` API. This capture uses the same `/stats/` API, so it was not attempted. The project does not route around the refusal. The collector stays in place in case access changes.

**Alternate routes (2026-12-20).**
- No GitHub or Kaggle copy of G League player game logs was found. SportsDataverse has none, and its raw store `hoopR-nba-stats-raw` holds NBA `leaguegamelog` files only.
- **ESPN**, probed with the maintainer's approval, 5 requests in total:
  - `site.api.espn.com/apis/site/v2/sports/basketball/nba-development/scoreboard` answers. It identifies the league as "NBA G League".
  - The `summary` endpoint for game 401481875 (2023-01-16) returned a full player box score for both teams. Its labels are MIN, PTS, FG, 3PT, FT, REB, AST, TO, STL, BLK, OREB, DREB, PF and +/-, keyed by ESPN athlete ID.
  - ESPN athlete IDs are the IDs in `nba_crosswalk`, so G Leaguers who reach the NBA would link through the existing chain (**Inferred**).
  - The scoreboards for 2016-11-20 and 2017-01-14 returned no games, and a date-range query was rejected with a 400. Coverage before 2022–23 is therefore unknown and may start later than 2016–17.
  - A fifth request, the scoreboard for 2023-01-16, listed 8 completed games including 401481875 and reported season 2023. ESPN therefore honors the date, and an empty day that reports the current season (2027) means ESPN has no data for that season.
- **stats.gleague.nba.com** is the official G League site. It is not on the ADR-0051 allow-list, and it serves the same `/stats/` API.
- **Sportradar's G League API** is paid.
- **Basketball-Reference** is excluded by ADR-0051.

**ESPN collector (2026-12-21).** The maintainer asked for it. `python -m bil.data.gleague_espn_674` is a maintainer-run capture under the same guard, receipts and resume and stop rules as the others. `site.api.espn.com` is already on the ADR-0051 allow-list for the #55 pregame capture.

- **Probe.** `probe` requests one scoreboard per season, on the third Saturday of January (2021-02-20 for the 2020–21 bubble). It then requests the box score of each covered season's earliest regular-season game on that day: at most 20 requests for 2016–17 to 2025–26. A season counts as covered when its day lists games and ESPN reports that season. `box_score_ok` shows whether that one game's box score has the expected columns; it rests on a single game. Minutes and +/- can be null, so consumers summing them must handle nulls.
- **Scoreboards.** Every day from 15 October to 30 April of each season, 198 or 199 per season. Unfinished events (postponed, cancelled, in progress) are skipped before any check. Validation: the league slug must be `nba-development`, and every completed event needs a numeric ID and a timezone-aware start on the requested Eastern day or the next one, since late Pacific tips fall past midnight Eastern. Duplicates within a day are rejected; a game listed on two days is merged. A validator turns any malformed payload into a logged rejection, never a crash.
- **Box scores.** One `summary` request per completed regular-season or playoff game listed on a captured scoreboard. Preseason is excluded. Validation:
  - the header ID equals the event and the league is the G League;
  - the game is completed, with exactly two teams that match the box score;
  - the column keys are exactly the 14 expected;
  - each player has whole-number stats, makes no greater than attempts, threes no greater than field goals, and a unique athlete ID.

  Players marked did-not-play are skipped. Minutes and +/- may be blank (`--`) and are then null.
- **Single free throw.** ESPN points often exceed 2PT + 3PT + FTM. In the probe game, 12 of 21 players exceed it. That fits the G League's one-free-throw rule, under which one free throw is worth the value of the shot (**Inferred**). The build stores `ft_points` (points minus field-goal points) and reports how many rows fall outside one to three points per made free throw. Rebound mismatches (OREB + DREB ≠ REB) are reported too, not raised.
- **Budget.** About 2,000 scoreboards plus roughly 7,500 box scores for 10 seasons, about 6–7 hours at the 2.5 s default spacing. `capture` loops: each pass adds the box scores of games found so far. A new pass starts only if the previous one finished and listed games not requested before. A request that keeps failing is tried once per pass, and again only on a later invocation. The loop stops at `--max-requests` or after 5 consecutive failures (exit status 2). Reruns resume.
- **Build.** `gleague_espn_player_game.parquet` has one row per (event, athlete) with ESPN team and athlete IDs, Eastern `game_date`, season and season type, the counts, `ft_points` and receipts. `nba_player_id` comes from the pinned `nba_crosswalk` (`exact_name` and `espn_id_carry` rows), and is null for players who never reached the NBA. `coverage.json` reports, per season and season type, games built, completed games listed, player-games and NBA-linked athletes, plus the consistency counts.
- **Clock.** `rows_as_of` keeps games played strictly before the origin date. With an origin instant, which must fall on the origin date or the next UTC day, it also needs `received_utc` before it. Back-captured rows are retrospective tier.

```sh
cd "/Volumes/Mini SSD/code/basketball-intelligence-lab"
export BIL_MAINTAINER_CAPTURE=1
DATA="$PWD/data"
uv run python -m bil.data.gleague_espn_674 probe "$DATA/raw/gleague-espn-674" --confirm-maintainer-run
uv run python -m bil.data.gleague_espn_674 capture "$DATA/raw/gleague-espn-674" --first-season FIRST --max-requests 12000 --confirm-maintainer-run
uv run python -m bil.data.gleague_espn_674 build "$DATA/processed/gleague-espn-674/v1" --store "$DATA/raw/gleague-espn-674" --mirror "$DATA/raw/pre-nba-674/mirror-2026-12-16"
```

`FIRST` is the earliest season the probe marks covered. Stop and report if the probe returns errors.

**First full run (2026-12-21, maintainer, `--first-season 2017`).**
- **Requests:** 6,025, with 3,977 of 3,984 box scores valid on the first pass. ESPN has no data for 2016–17 and 2017–18, as the probe found.
- **Failures:**
  - 3 were HTTP 504s, which a rerun retries.
  - 3 games list an ESPN placeholder row: no athlete id, no name and an all-zero line. The parser now skips exactly that shape (PR for this note); an id-less row with a name or any recorded stat still fails its game.
  - Game `401712535` lists Darius Brown II at 0-5 FG but **0-65** 3PT. That is an ESPN data error, and the game stays refused and excluded.
- **Preview build of the first pass** (before the rerun):
  - 4,036 of 4,043 completed games and 79,423 player-games, for 2018–19 to 2025–26.
  - 42%–65% of each season's athletes link to an NBA ID. That is expected (**Inferred**), because most G League players never reach the NBA.

**Rerun and final build (2026-12-21).**
- The rerun made 7 requests: 6 succeeded and `401712535` was refused again.
- `data/processed/gleague-espn-674/v1` (parquet `158f133c…`) holds **4,042 of 4,043** completed games and **79,572** player-games, 2018–19 to 2025–26. Every season is complete except 2024–25 regular season (526 of 527), which is short only the refused game.
- Consistency:
  - 0 rebound mismatches.
  - 4 rows have free-throw points outside the single-free-throw range. Those rows are kept and reported.

## 5. Next steps

- **Criterion 3.** Evaluating cold-start, rookie and post-trade slices on #637 dev folds needs a protocol and a new issue after the trial freeze. The rookie prior should be trained on 2018–19+ debut cohorts, where the NCAA chain covers 67%–88%, with missingness as an explicit state. Post-trade eligibility is already available through `roster-events-v2`, subject to its blocking rule.
- **Rights confirmation.** The maintainer should confirm two terms questions: the stats.ncaa.org terms for the mirrored box scores, and the ESPN-derived IDs in both crosswalks (the Disney terms caution, as in #671). ADR-0085 records the admission pending that.
- **Same-day moves.** These are prospective only, through the existing intraday movement captures.
- **Legacy NCAA IDs.** A reviewed alias ledger for pre-2016 college players is a proposal and needs its own decision.

[issue]: https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/674

## Partial G League recovery (#1003)

The archived request for season **ending** 2022 was for 2021–22. The following optional offline build preserves v2 and requires a fresh output directory.

```sh
.venv/bin/python -m bil.data.pre_nba_priors build data/processed/pre-nba-674/v3 --mirror data/raw/pre-nba-674/mirror-2026-12-16 --gleague-store data/raw/gleague-nba-674 --appearances data/processed/appearance-670/v2/appearances.parquet --recover-2021-22
```

The strict parser still rejects the original log. Recovery accepts only the pinned rejected object and excludes five entire games with incomplete team minutes. The separate replacement path prefers an accepted observation, checks the five affected IDs and team minutes, and does not establish season completeness. Check coverage before consuming any replacement.

Keep the Parquet files with their `coverage.json`. Its `recovery_2021_22` section identifies excluded players, games, minutes and raw digest. V3 is a partial historical research artifact. APEX still consumes v2. See the [historical audit](../agent-runs/2026-12-27-m15-historical-gaps.md).

### Optional v4 supplement

```sh
.venv/bin/python -m bil.data.pre_nba_priors build data/processed/pre-nba-674/v4 --mirror data/raw/pre-nba-674/mirror-2026-12-16 --gleague-store data/raw/gleague-nba-674 --appearances data/processed/appearance-670/v2/appearances.parquet --recover-2021-22 --espn-replacements data/processed/gleague-espn-674/v1/gleague_espn_player_game.parquet
```

The pinned ESPN archive supplies **all** minutes and counting stats for five games. NBA identities, team and game IDs come from the original log. Publication of an accepted official replacement takes precedence over ESPN. The two sources disagree on 19 scoring lines. Of 96 player-game matches, 48 agree with an ESPN crosswalk NBA ID and **48 are inferred** from unique same-event, date, team side and name matches including a specific Cam/Cameron McGriff alias. Refer to `espn_links` for each decision. Rows carry the ESPN digest and later observation and receipt times. Never substitute this build for a frozen input. The 458 official-log games are not a claim of full schedule coverage.
