# Pre-1996 historical box-score source and rights audit (1946–47 to 1995–96)

[#492](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/492) requires a permitted, non-Basketball-Reference-scraped game-level box archive before 1996–97, or an explicit bound at the verified availability boundary. This audit records what was checked on 2026-12-10, what is pinned today, and what still needs the maintainer.

## Verdict

| Segment | Status |
| --- | --- |
| 1993–94 to 1995–96 | **Pinned and ingested** from two SportsDataverse GitHub mirrors (NBA-native and ESPN), SHA-256 verified, canonicalized under `data/processed/historical-box/` (`bil.data.historical_box`). Regular seasons are complete in the NBA-native files (1,107 / 1,107 / 1,189 games). |
| 1946–47 to 1992–93 | **No free permitted game-level mirror exists.** The route of record is a maintainer-run capture of the official NBA Stats `LeagueGameLog` endpoints under ADR-0051 (script authored, not run by agents). Fallbacks: season-grain `LeagueDash*` aggregates, or a maintainer-account Kaggle dataset (Eoin Moore / Wyatt Walsh), or a commercial/licensed dataset. See §2.1 and §7. |
| ABA 1967–68 to 1975–76 | **Out of scope for every NBA route** (NBA Stats excludes ABA stats). Separate league for recording and identity; needs its own permitted source decision. |

No Basketball-Reference/Sports Reference page was fetched for this audit, and no BRef-derived dataset is used anywhere below (ADR-0051).

## 1. Rights framework (ADR-0051)

ADR-0051 authorizes user-operated local capture into private storage with SHA-256 receipts and zero redistribution, and excludes scraping sites that prohibit automated crawling (Basketball-Reference named explicitly). Agents author and offline-test collector scripts; the maintainer installs and runs them locally. `www.nba.com/robots.txt` disallows Claude agents and the `stats.nba.com` policy is unverified in the project ledger, so **agents do not capture NBA hosts** (the four agent probes in §2.1 timed out and produced no data; they were diagnostics, not captures, and are not repeated).

Per-source posture established in `docs/data-sources.md` and rechecked here against GitHub APIs on 2026-12-10:

| Source | Upstream origin | Repo license | Route under ADR-0051 | Redistribution |
| --- | --- | --- | --- | --- |
| SportsDataverse `sportsdataverse-data` (ESPN + NBA-Stats boxes) | ESPN; stats.nba.com | CC-BY-4.0 (API-detected; ledger also records MIT — discrepancy unresolved) | Maintainer-local GitHub mirror capture (mirror-capture precedent); this audit's agent capture follows the established pilot practice for GitHub mirrors | None. Repo license does not clear upstream ESPN/NBA rights (Disney terms limit automated extraction; ledger caution at `data-sources.md:35` is unreconciled with ADR-0051's SportsDataverse bullet — flagged, use stays private/noncommercial) |
| Shufinskiy `nba_data` | stats.nba.com, data.nba.com, pbpstats.com | Apache-2.0 | Agent capture from GitHub mirror (pilot precedent) | None (project policy) |
| Bill Mill `llimllib/nba_data` | stats.nba.com 1996–97+ | none (API `license: null`, no LICENSE file) | Public archive for bounded research (ADR-0050) | None |
| Bentes `ramirobentes/nba_data` | unidentified endpoint | none | Maintainer-local GitHub mirror (corroboration) | None |
| Official NBA Stats (`stats.nba.com`) | NBA itself | n/a (`nba_api` client MIT) | **Maintainer-run only** (`scripts/capture_era1_nba_stats.py`) | None |
| Kaggle Eoin Moore / Wyatt Walsh | nba.com JSON / stats.nba.com via `nba_api` | Kaggle CC0 / CC-BY-SA labels (packaging only) | Maintainer's own signed-in account only; agents cannot use signed-in downloads | None (downstream copies must not rely on the Kaggle label for NBA rights) |

## 2. Candidate sources

### 2.1 Official NBA Stats traditional boxes — route of record for 1946–93 (maintainer-run)

The NBA Stats FAQ states base stats and digitized box scores go back to the inaugural 1946–47 season, advanced stats only to 1996–97, and ABA stats are not included. `LeagueGameLog` (player and team grains) is documented with a fixed 26–29-column header set in every era; unrecorded stats return as 0, which the era null-map in `scripts/capture_era1_nba_stats.py` converts to NULL (rebounds 1950–51, minutes 1951–52, OREB/DREB/STL/BLK 1973–74, player TOV 1977–78, 3PT 1979–80).

Local evidence is honestly negative: four polite agent probes (1946–47, 1973–74, 1993–94) all timed out with zero bytes in the agent environment — the documented failure mode of this endpoint family from flagged IPs, and consistent with the ledger's record of agent-environment NBA blocks. **The maintainer pilot is therefore the first real test.** Preregistered pilot (6 requests: P+T grains × Regular Season × {1946–47, 1973–74, 1993–94}, via `scripts/capture_era1_nba_stats.py --pilot-only` on the Mac mini):

1. Row counts match schedule expectations (1946–47 ≈ 662 team-games; 1973–74 = 1,394; 1993–94 = 2,214) and `Counter`/date-chunked variants agree.
2. Player rows cross-foot to team rows per game on era-valid columns; the zero-column pattern matches §3 exactly (including team-vs-player TOV in 1973–74 and PLUS_MINUS nonzero share — if PLUS_MINUS is placeholder-zero pre-1996, Era 1 records it unavailable).
3. Season totals reconcile to `LeagueDash*` Base aggregates for the same seasons.

If the pilot returns empty/header-only rows pre-1996, Era 1 game grain is falsified for this route and the fallback is season-grain aggregates plus the pinned 1993–96 tail — explicitly, not silently.

### 2.2 SportsDataverse NBA-native player boxes — pinned (1993–94 to 1995–96)

Release `nba_stats_player_boxscores` (`boxscoretraditionalv3`), files `player_boxscores_1994/1995/1996.parquet`, captured under `data/raw/historical-box/nba-native-sdv-v1/` with GitHub release SHA-256 digests verified against downloaded bytes (asset ids in `bil.data.historical_box.NBA_NATIVE_PINS`). Native `person_id` and NBA `game_id`; `season_type_id` 2 = regular, 4 = playoffs; played appearances only.

| Ending year | Season | Regular games | Playoff games | Rows | Athletes | Athletes also in Bill Mill 1996–2001 ids |
| --- | --- | --- | --- | --- | --- | --- |
| 1994 | 1993–94 | 1,107 / 1,107 | 77 | 24,067 | 403 | 283 |
| 1995 | 1994–95 | 1,107 / 1,107 | 73 | 23,880 | 407 | 320 |
| 1996 | 1995–96 | 1,189 / 1,189 | 68 | 25,271 | 429 | 368 |

`plus_minus_points` is 0 on every row in all three files, so canonical `plus_minus` is NULL (raw kept). This source proves `person_id` continuity into the 1996–97 Bill Mill files for boundary players (e.g. Jordan 893, Malone 252 are in both id spaces by construction — the overlap counts above are the measured version).

### 2.3 SportsDataverse ESPN player/team boxes — pinned corroboration (1993–94 to 1995–96)

Releases `espn_nba_player_boxscores` / `espn_nba_team_boxscores`, ending years 1994–2027 contiguous (verified via API inventory); captured under `data/raw/historical-box/espn-sdv-v1/` plus the pinned `swar/nba_api` player index used for the ESPN→NBA crosswalk (§4). Canonicalized with source keys preserved; DNP rows kept with NULL stats; whole-minute DOUBLE minutes.

Measured defects (reconciliation in `data/processed/historical-box/espn-sdv-v1/report.json`):

- 1993–94 regular season is 5 games short (1,102 / 1,107; DAL 77, UTAH 79). 1995–96 regular is also 5 short (1,184 / 1,189); 1994–95 regular is complete. **Playoffs are also short**: ESPN holds 72 vs 73 native games in 1994–95 and 67 vs 68 in 1995–96 (1993–94 playoffs complete at 77/77). The NBA-native files (§2.2) contain the missing games.
- 1994–95: all 34 team-games with a points mismatch vs `team_box` are Minnesota, driven by 35 Darrick Martin rows with NULL minutes and zeroed counting stats from 1995-02-14. Those player rows understate MIN team totals; every other stat/season reconciles exactly (0 mismatches in 1993–94 and 1995–96 after comparing rebounds to team OREB+DREB, because `team_box.total_rebounds` itself disagrees with its own OREB+DREB split in these files). Since #506 these 34 team-games are flagged explicitly per game (`defect_team_games` in the regenerated ESPN `report.json`), not only counted in aggregate.
- `team_box_1996` omits Vancouver entirely (28 teams); the player file has VAN (78 games).
- `plus_minus` is the placeholder string `'0'` on every played row (1994–1996) → canonical NULL.
- Cross-source totals agree with the defect accounting, decomposed by season type (re-verified read-only against the pinned processed files for #492): native minus ESPN points = **+971 (1993–94) = +971 regular (the 5 missing regular games) + 0 playoffs**; **+468 (1994–95) = +254 regular (all Minnesota/Darrick Martin, above) + 214 playoffs (the one missing ESPN playoff game: HOU 113 / ORL 101, native game `0049400073`)**; **+1,137 (1995–96) = +949 regular (5 missing regular games) + 188 playoffs (the missing SEA 101 / SAC 87 game, native game `0049500026`)**. The 1993–94 "+971 (≈5 games)" shorthand and the 1995–96 "+949 regular" attribution were corrected on #492 review — the playoff shortfalls above are part of both the game counts and the points.

ESPN PBP and standings in the same repo start at ending year 2002 and do not reach pre-1996.

**Labelled gaps (explicitly unmeasured, #492 tractable-scope repair).** (i) **ABA/NBA `person_id` continuity is out of scope and unmeasured**: every NBA route above excludes ABA by construction, so cross-league identity continuity (contract §7 canaries Erving/Barry) is **untested** — no ABA source is pinned and no continuity claim is made. (ii) **Team ratings and schedules were not audited as their own sources**: game counts in §2.2–2.3 are derived from the box files themselves, and the season-grain `LeagueDash*` reach before 1996 is **unverified** until the maintainer pilot (§2.1 check 3) runs — neither is cited here as an available pre-1996 source. (iii) **Team TOV in 1973–74 is still to verify** in that pilot (the capture script assumes team TOV recorded from 1973–74 while player TOV starts 1977–78; §2.1 check 2 must confirm the team-grain zero pattern before the era null-map is trusted there).

### 2.4 Sources floored at 1996–97 (verified, therefore Era-2 only)

Bill Mill team/player game logs (publisher documents stats.nba.com from 1996–97; partitions before `season=1997` return 403), Shufinskiy `nbastats`/`nbastatsv3`/`shotdetail` (1996–97 at the pinned revision), Bentes lineup/PBP/possessions (earliest ending year 1997), SDV `nba_stats_player_game_logs` (1996–97). Their 1996 boundary is a publisher/builder choice, not an endpoint limit — §2.1 is the same harvest extended by the maintainer.

### 2.5 Signed-in datasets (maintainer-account only, not captured)

Eoin Moore's Kaggle "Historical NBA Data and Player Box Scores" (publisher claims 1946–47+, pipeline code verified to parse nba.com game JSON with `personId`; minutes parsed as `MM.SS` float — needs quality checks) and Wyatt Walsh's Kaggle NBA database (stats.nba.com via `nba_api`, >95% box coverage claimed). Both require the maintainer's Kaggle account; neither was downloaded. If the §2.1 pilot fails, pinning one of these (version + SHA-256, private store) is the fallback; their CC0/CC-BY-SA labels are not relied on for underlying NBA rights.

### 2.6 Excluded

- **BRef-derived datasets** (e.g. Kaggle `sumitrodatta/nba-aba-baa-stats`, `deocheng/nba-data-1946-2026`, The Pudding `nba-player-data`): publisher-stated Basketball-Reference sourcing — excluded by ADR-0051 regardless of coverage. Several are season-grain only in any case.
- **RealGM**: terms forbid automated extraction; season grain only.
- **LandOfBasketball**: fan HTML compilation with no downloadable dataset, license, or provenance statement found — inadmissible as surveyed.
- **hoopR `bref_*`/`realgm_*` wrappers** and generic BRef scrapers: excluded routes.

## 3. Column availability by season (NBA lineage)

Official recording start years (NBA Stats FAQ; BAA 1946–49 is claimed as NBA history): FG/FGA/FT/FTA/AST/PF/PTS 1946–47; REB total 1950–51; MIN 1951–52; GS 1970–71; STL/BLK/OREB/DREB 1973–74; individual TOV 1977–78; 3PM/3PA 1979–80. Plus/minus is lineage-dependent (official advanced/PBP lineage 1996–97; Pollack tracked it from 1993–94/1994 in unofficial feeds) — the contract (§[tiered-historical-impact-contract.md](tiered-historical-impact-contract.md)) treats it as unavailable pre-1996 unless a source proves otherwise per season. Corrections to #492's text: rebounds start 1950–51 (not 1951–52, which is minutes), and DREB starts with OREB in 1973–74. The ABA recorded STL/BLK/TOV("Errors")/OREB/DREB/3PT from 1967–68, incompletely in early years — a further reason ABA rows need a league key, never a merged column rule.

Resulting Era-1 column eras: 1946–50 FG/FT/AST/PF/PTS only · 1950–51 +REB · 1951–52 +MIN (first per-minute rates) · 1973–74 +STL/BLK/OREB/DREB · 1977–78 +TOV · 1979–80 +3PT.

## 4. Identity continuity

The canonical key is NBA `person_id`, assigned retroactively to 1946 players (verified in the pinned index: George Mikan = 600012, not 76851). ESPN `athlete_id` resolves through `bil.data.historical_box.build_crosswalk`: exact normalized-name match, ambiguous duplicates disambiguated only by membership in the Bill Mill 1996–2001 id set, middle-initial-dropped variant; weaker matches stay NULL. Measured on the pinned tail (1993–96: 582 distinct athletes across 1,246 athlete-seasons): the published crosswalk carries exactly one row per athlete (582 rows since #506; `crosswalk_athlete_seasons` in `report.json` keeps the 1,246 count, so joins on `athlete_id` cannot fan out). Distinct-athlete outcomes: 544 exact-single, 10 exact-overlap-resolved, 1 name-variant, 3 name-variant-overlap-resolved, 2 ambiguous-unresolved, 2 conflict-quarantined by the global 1-to-1 pass (one person claimed by two ESPN athlete ids), and 20 unresolved (nicknames such as Tyrone "Muggsy" Bogues, name changes). Unresolved/conflicted athletes keep `person_id` NULL and cannot join cross-era by construction.

Team ids follow the franchise through relocation (SEA→OKC 1610612760, VAN→MEM …2763, Royals→SAC …2758). The Charlotte case is now decided for the pinned tail (#492): 1988–2002 Charlotte rows were emitted under …2740 at playing time, while current NBA attribution moves that history to the 2004 Bobcats franchise …2766 — and the SDV native files already emit …2766 for all of 1993–96 Charlotte (CHH). The `team_season_dim` built for 1993–96 (`bil.data.historical_box_era1`, artifact `era1-hardening-v1`) therefore maps source …2766 → franchise …2766 in 1993–96, and any pre-1993 rows emitted under …2740 map to franchise …2766 through that decision row (one franchise, two historical source ids). Defunct-franchise team ids must still be captured from NBA inactive-franchise data at Era-1 ingest build, not hardcoded. Hardcoded modern gates that break pre-1996 (30-team rosters, birth ≥ 1950 in the age ledger, season-from-game-id for YY ≥ 90) are catalogued in the contract; they are not touched by this audit.

## 5. What is pinned today

- `data/raw/historical-box/nba-native-sdv-v1/` — 3 NBA-native files + manifest (SHA-256, sizes, asset ids 743104005/743104182/743104338).
- `data/raw/historical-box/espn-sdv-v1/` — 6 ESPN files + pinned player index (`nba_api_players_data.py`, SHA-256 `656d7162…9502`, 374,253 B) + manifest.
- `data/processed/historical-box/{nba-native-sdv-v1,espn-sdv-v1}/` — canonical parquets + `report.json` reconciliation/crosswalk reports. All under `data/` (gitignored, private); this doc carries only aggregate counts.
- `data/processed/historical-box/era1-hardening-v1/` (**new, #492**; built read-only by `bil.data.historical_box_era1` from the two pinned processed files above, which are byte-unchanged) — `team_season_dim.parquet` (83 team-seasons: 27/27/29), `game_crosswalk.parquet` (7,242 native team-games matched to ESPN on exact player stat lines; native `game_date`/opponent backfilled only where matched, unmatched flagged never guessed), and `report.json` (per-season/type reconciliation: matched-games points diffs are 0 except 1994–95 regular +254, the Martin defect). Aggregate counts are reproduced in [issue-492-tractable-scope.md](issue-492-tractable-scope.md).

## 6. Falsification and next steps

1. **Maintainer pilot (§2.1)** decides whether 1946–93 game grain exists via the official route. Pass → full capture (~200 requests) and canonical ingest with the era null-map. Fail → Era 1 is bounded to season grain (LeagueDash Base) for 1946–93 plus the pinned 1993–96 game-level tail, and the exact dataset required for game grain (licensed NBA/Sports Reference bulk, or a maintainer Kaggle pin) is recorded here as the procurement decision.
2. The ABA needs a separate permitted-source decision; nothing in §2 supplies it.
3. Known local-code gates to relax for Era 1 (30-team rosters, age-ledger birth floor, game-id season parsing) are implementation work for the ingest PR that follows a successful pilot, per the contract in ADR-0069.

## 7. Verification

```sh
uv run python -m bil.data.historical_box capture data/raw/historical-box/espn-sdv-v1
uv run python -m bil.data.historical_box canonicalize data/raw/historical-box/espn-sdv-v1 \
  data/processed/historical-box/espn-sdv-v1 --overlap-logs data/raw/1996-97/snapshot-v1/player_game_logs.parquet \
  data/raw/1997-98/snapshot-v1/player_game_logs.parquet data/raw/1998-99/snapshot-v1/player_game_logs.parquet \
  data/raw/1999-00/snapshot-v1/player_game_logs.parquet data/raw/2000-01/snapshot-v1/player_game_logs.parquet \
  data/raw/2001-02/batch4-v1/player_game_logs.parquet
uv run pytest tests/test_historical_box.py tests/test_capture_era1.py -q
```

NBA source data are attributed to **NBA.com** (traditional boxes) and **ESPN via SportsDataverse**. Raw files remain in private noncommercial research storage; nothing is redistributed.
