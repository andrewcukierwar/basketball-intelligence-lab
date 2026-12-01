# Mirror captures and the prospective roster census

**Issue** [#256][issue] · **Evidence class** Original engineering, **Experimental** · **Authority** ADR-0048 (maintainer approval of weekly mirror captures, subject to permitted private research use, and prioritization of a prospective roster census) · Implements the capture plan of the [#216 audit §6](defensive-tracking-refresh-audit.md#6-immutable-capture-plan-proposal-not-enabled) and the roster proposal of [#217](player-age-roster-inputs.md#capture-cadence-and-failure-handling-proposal-not-enabled). NBA game data are attributed to NBA.com.

Code: `bil.data.mirror_capture` (capture), `bil.data.roster_census` (census). Tests: `tests/test_mirror_capture.py`, `tests/test_roster_census.py`. Scheduler files: `scripts/launchd/`, `scripts/install_mirror_capture_launchd.sh`. **No launchd job has been loaded or installed.**

## Verdicts

| Question | Verdict |
| --- | --- |
| Is private research capture of each mirror permitted? | **Yes, with conditions** (§1). The falsification clause of #256 is not triggered. |
| Does the capture command meet the acceptance criteria? | **Yes** (§2), verified on fixtures and by one live capture (§5). |
| Can a roster capture be a #170 `RosterSnapshot`? | **Yes** (§3). It is a census of the mirror's state, with `effective_at = available_at =` retrieval time. |
| Does a census repair the blocked-roster problem? | **Partly.** It supersedes a block only if the census agrees with that event and the event predates the mirror's `updated_at`. Events in the lag window, later blocks and disagreements become per-player unknowns whose teams leave `RosterAt.teams` (§4). |
| Cadence | Tracking and Shufinskiy tree **weekly** (approved minimum). Roster census **weekly** by default (ADR-0048). A daily roster trial is an option that needs a maintainer decision (§6). |

## 1. Permitted use (checked 2026-11-30)

No request was made to any NBA host. Evidence below came from GitHub's license and README endpoints.

| Mirror | License (GitHub-detected `LICENSE` file) | README | What this capture fetches | Conclusion |
| --- | --- | --- | --- | --- |
| [`sportsdataverse/sportsdataverse-data`](https://github.com/sportsdataverse/sportsdataverse-data) | **MIT** (copyright 2023 SportsDataverse). The README also shows a **CC BY 4.0** badge, which conflicts with the file; both permit use with attribution. | A "release store": the `load_*()` functions of the SportsDataverse packages read these GitHub release assets by design, and the README documents a producer pipeline for every release (`hoopR-nba-stats-data` for the NBA Stats releases, run daily late October to late June). The README text read contains no restriction on research use. | Release inventories (JSON) and four current-season Parquet assets from the public release download URLs | **Permitted** for private noncommercial research. Keep MIT and attribution notices if any derived work is ever distributed. |
| [`shufinskiy/nba_data`](https://github.com/shufinskiy/nba_data) | **Apache-2.0** | States the dataset exists so "researchers spend their time studying data, not collecting it." It lists upstream sources (stats.nba.com, data.nba.com, pbpstats.com) and says nothing on data rights. | **Only the Git tree listing** (names, sizes, blob IDs, two requests). No archive is downloaded by this job. | **Permitted.** The capture is metadata about a public repository. Any later download of the archives is separately governed by the existing [pinned-archive ledger](../data-sources.md). |

**Upstream rights are unchanged.** All values are NBA.com statistics. A mirror's software license does not extend NBA rights. The project terms stay: private noncommercial research, NBA.com attribution, no redistribution, rows stay under `data/`. See the [#37 ledger](nba-defensive-tracking-audit.md#publication-timing-and-rights) and [data sources](../data-sources.md). These are the reasons the approval is "subject to permitted private research use": the license check is necessary, not sufficient.

**Access conduct.** `www.nba.com/robots.txt` disallows `ClaudeBot`, `Claude-Web` and `anthropic-ai`. The capture code refuses any URL, including a redirect target, outside `github.com`, `api.github.com`, `raw.githubusercontent.com` and `*.githubusercontent.com` (test `test_nba_hosts_and_foreign_redirects_are_refused`). It sends a descriptive user agent, waits at least 2 seconds between requests, uses no token, no retries and no parallelism.

**Limits that remain.** The CC BY versus MIT inconsistency is a mirror documentation defect, not a barrier. SportsDataverse could change terms: each receipt records the retrieval time, and the license check should be repeated if the mirror's license file changes (its blob SHA at this check was `cf89e5c55bb9`; Shufinskiy's `261eeb9e9f8b`).

## 2. Capture command

```sh
uv run python -m bil.data.mirror_capture STORE [--groups tracking,roster,shufinskiy] [--season-end-year 2027]
```

`STORE` is a private directory under `data/raw/mirror-captures/`. Exit code 0 is a complete capture, 2 means at least one failure was recorded (the receipt is still written).

| Group | Requests | Stored |
| --- | --- | --- |
| `tracking` | 3 inventories + 3 assets (4 assets in April to June when the playoffs hustle file exists) | `game_matchups_<Y>.parquet`, `leaguehustlestatsplayer_regular-season_totals_<Y>.parquet`, `player_tracking_defense_<Y>.parquet`, and their release inventories |
| `roster` | 1 inventory + 1 asset | `rosters_<Y>.parquet` and the `nba_stats_rosters` inventory |
| `shufinskiy` | 2 | repository root tree and the `datasets` tree |

A full run is **10 requests** (about 25 seconds). `<Y>` is the season ending year (2027 for 2026–27).

**Layout.**

```text
STORE/
  objects/<sha256[:2]>/<sha256>.<parquet|json>   immutable, read-only, one copy per digest
  captures/<UTC ts>-<groups>-p<pid>/manifest.json  one read-only receipt per run (never rewritten)
  request-log.tsv                                append-only: UTC, host, key, kind, URL, status, bytes
  redirect-log.tsv                               append-only: every redirect target followed
```

**Receipt** (`schema_version` 1, `version` `mirror-capture-issue-256-v1`, attribution `NBA.com`, evidence tier `prospective_capture`). The asset fields extend the [#217 manifest](player-age-roster-inputs.md#artifacts) (`path`, `sha256`, `size_bytes`, `retrieved_at`, `kind`, source URL) with `key`, `release_asset_id`, `release_updated_at` (publisher), `release_digest` (GitHub's published SHA-256), `rows`, `schema_sha256` and `columns`. Plus `captured_at`, `request_count`, `flags` and `failures`. It does not use `load_capture` because that loader rejects unknown kinds and expects assets beside the manifest; `load_mirror_capture` applies the same checks (every object present, size and SHA-256 equal, path inside the store, path content-addressed).

**Semantics.**

- **Immutable and idempotent.** An object is written only if its digest is absent. If it exists, the stored bytes are re-verified against the address and a mismatch raises. Every run writes a new receipt, even with identical bytes, because a later identical observation is itself evidence (it is what lets a census be re-dated). Receipt names include the groups and process ID, so two jobs firing in the same second keep separate receipts; an identical name refuses. Stale `.tmp-*` and `.staging-*` leftovers older than an hour are removed at the start of a run. Earlier receipts and objects are never touched (`test_rerun_is_idempotent_and_never_rewrites_earlier_captures`).
- **Comparison baseline.** Each key is compared with the newest earlier receipt **of the same season that held that key**, so the roster job and the tracking job do not mask each other's changes. Comparison reads manifests only.
- **Flags, not aborts** (differs from the #216 proposal, which aborted on a size or schema change; ADR-0048 and #256 supersede that): `row_count_fell`, `size_fell` and `schema_changed` (with added, removed and retyped columns) are **warnings**. `size_changed`, `release_asset_replaced`, `bytes_unchanged`, `new_asset` and `first_capture` are informational. Also warnings: `release_digest_mismatch` (downloaded bytes differ from the digest GitHub published, meaning the asset was replaced mid-run), `inventory_size_mismatch`, `unreadable_parquet`, `asset_not_captured` (present in the previous receipt, missing now) and `tree_truncated`. Row counts come from Parquet metadata and column lists from `DESCRIBE`: no values are read.
- **Failures are gaps.** A non-200 response, an asset missing from its inventory, or an unparsable inventory is recorded in `failures` and the rest of the run continues. A gap is never back-filled, so a missed week widens the first-visibility lag exactly as the #216 plan says.
- **No baseline schema yet.** The first capture has nothing to compare with (`first_capture`). A 2025–26 schema baseline was not downloaded here.

## 3. Roster census

`build_roster_census(store, capture)` turns the `roster` asset of a verified receipt into a `RosterSnapshot` (the [#170](../../src/bil/models/availability_minutes.py) contract):

| Field | Value |
| --- | --- |
| `effective_at`, `available_at` | The asset's `retrieved_at`. An explicit `effective_at` is accepted only if it is not earlier (`CensusError` otherwise); timezone-naive times are refused. `available_at` is never earlier than retrieval. |
| `sha256` | Digest of the stored Parquet, so every origin built from it carries a pin to immutable bytes. |
| `members` | `Member(player_id, team_id, report_name)`; `report_name` uses `report_name()` of the #217 adapter (`Last[ Suffix], First`). |
| `complete_teams` | Teams with at least 13 members. **Empty** if the mirror's `updated_at` is unknown or more than 36 hours before retrieval (`stale_mirror`), because the bytes then describe an earlier instant than the clock we stamp on them. Also empty if any row has no team. Teams holding an unplaceable row (no player ID, unprovable name, duplicate ID) are excluded. The 13-member and 36-hour thresholds are implementer proposals, **Inferred** from the roster sizes observed (17 to 20 per team). |
| `updated_at`, `unknown_teams` | Publisher upload time of the roster asset (a malformed value raises `CensusError`), and the teams with an unplaceable row. The `season` column must equal the receipt's `season_end_year`, or the census is refused. |
| `unknown_players` | Players with no provable report spelling (`report_name` is None) or more than one row. They are **not** members. Consumers must treat them as unknown. |

Source quirks, measured on the first capture (§5): one row per player, no dates, the current team only. A traded player appears once. The `season_type` column of the 2026–27 file holds team IDs, so it is ignored. `census_series(store)` builds one census per verified receipt, oldest first, and lists rejected captures with reasons; `latest_census(series, origin)` picks the newest census known and effective no later than the origin.

**Limit and what is not established.** The snapshot is dated at retrieval, as the #170 contract requires, but its bytes reflect the mirror at its asset `updated_at`, up to 36 hours earlier (23 hours at the first capture). **Not established:** that `updated_at` is the upload time rather than a later metadata change; and the producer's scrape of the NBA endpoint may itself have happened earlier than the upload, and the NBA endpoint may lag its own transactions. The true as-of time of the content is therefore **unknown but no later than `updated_at`**. Section 4 treats everything after `updated_at` as unknown, not as superseded. A census is accurate to the mirror's refresh interval plus these unmeasured lags, never to the retrieval second.

## 4. Combining a census with #217 events and `blocked_players`

`roster_from_census(census, build, origin)` is the supported path. Every event known and effective by `origin` is classified against the census's `updated_at` (U) and `effective_at` (E, the retrieval time):

| Event | Treatment |
| --- | --- |
| Effective after E, clean | Applied by `roster_at`. |
| Effective after E, blocking | Player unknown (`blocked_players(build, origin, U)`). |
| Effective in (U, E], blocking or clean | Player **unknown**: neither the bytes nor `roster_at` (which applies only events after E) reflect it. |
| Effective at or before U, clean | Reflected in the bytes. |
| Effective at or before U, blocking | A later eligible, unambiguous clean movement can supersede the block if the census agrees with that movement. Otherwise require agreement with the block itself. Players with unresolved blocks remain unknown. |

Unknown players leave both the snapshot and the events (removing them from the events alone is unsafe, per #217). Their census team, and the destination team of each of their events, also leave `RosterAt.teams`, so the #170 forecast cannot treat the team as fully known and redistribute the missing player's minutes. The census's own unknown teams are already outside `complete_teams`. The result is `(RosterAt, unknown_players)`. Never read an unknown player's absence as "not on the roster".

Tests: `test_a_census_supersedes_earlier_blocks_but_not_later_ones` (agreeing block superseded, later block unknown, `teams` asserted), `test_events_inside_the_mirror_lag_window_make_players_unknown` (live-like clocks, clean and blocked events in the window), `test_block_superseded_only_when_the_census_agrees`, `test_unknown_and_identity_less_rows_remove_their_teams`. Without a census, `blocked_players(build, origin)` names every earlier block. A fresher census narrows the blocking window to events since its `updated_at`, which is what the #217 usability note asked for, but it does not make the roster fully known.

A census whose roster asset is missing or stale, or an origin earlier than every census, yields no roster (`latest_census` returns None, `roster_at` raises "no eligible roster snapshot"). Historical origins before the first capture have no census, as stated in #217. The first usable origin is retrieval time 2026-11-30T15:00:29Z.

Census on the first capture after these rules: 26 complete teams (the 4 unknown players sit on teams that are now excluded), flags `fewer_than_30_complete_teams` and `unknown_players_present`.

## 5. Manual capture, 2026-11-30

One capture into `data/raw/mirror-captures/store-v1/` (private, not committed), receipt `captures/20261130T150012Z/manifest.json`, manifest SHA-256 `bef6d465b4122e7ce30d5e586116781f4cce969daeb3fd55d14832e248887b6a`.

| Key | Rows | Bytes | Publisher `updated_at` (UTC) | SHA-256 (prefix) |
| --- | --- | --- | --- | --- |
| `matchups` | 56,966 | 1,441,231 | 2026-11-29 16:00:39 | `11157535138e` |
| `hustle` | 477 | 30,976 | 2026-11-29 15:22:04 | `2be49a0d9c29` |
| `rim` | 484 | 18,666 | 2026-11-29 15:19:05 | `4501797f3630` |
| `roster` | 529 | 29,111 | 2026-11-29 16:02:30 | `e24014a76305` |
| inventories (4), Shufinskiy trees (2) | 34 to 871 entries; 9 and 518 tree entries | 3.3 MB total store | n/a | in the receipt |

- **Outcome:** 10 requests, all 200, 0 failures, flags `first_capture` only.
- **Integrity checks only:** the four assets have the same SHA-256 and size as the copies pinned from the 2026-11-29 captures, so the mirror had **not** refreshed in the 23 hours before this capture (it was taken before the usual refresh window, §6). No tracking or roster value was analysed.
- **Census:** 529 rows, 525 members, 26 complete teams, 4 unknown players (4 names with no provable report spelling, no duplicate IDs), mirror lag 22.97 hours. Flag `unknown_players_present`. `effective_at = available_at = 2026-11-30T15:00:29.228807Z`.

## 6. Cadence and scheduler wiring

**Evidence on mirror refresh frequency** (Documented from release metadata; each row is one observed refresh of the roster or tracking assets):

| Observation | Source | What it shows |
| --- | --- | --- |
| Publisher README: NBA Stats releases are produced "daily, late Oct–late Jun" by `hoopR-nba-stats-data`. | README, 2026-11-30 | Publisher-stated daily cadence (**Documented**). |
| Tracking assets replaced 2026-11-23 15:19–15:22Z (matchups 19:01Z) and again 2026-11-29 15:19–16:00Z, new asset ID and size each time. | #216 inventories | Refresh in the 15–19Z window on both days. |
| `rosters_2027.parquet` `updated_at` 2026-11-29 16:02Z. | #217 listing | Same window. |
| Unchanged between 2026-11-29 16:02Z and capture at 2026-11-30 15:00Z. | this capture | Consistent with one refresh per day, after 15Z. |
| Metadata probe 2026-11-30 16:10Z: hustle asset replaced 15:20:35Z (ID 813231175) and rim 15:18:31Z (ID 813223600). Matchups (16:00:39Z on 11-29) and roster (16:02:30Z on 11-29) **not** replaced yet. | `refresh-probes.tsv` (4 inventory requests) | Hustle and rim refreshed on consecutive days (11-29, 11-30). Matchups and roster were not seen refreshing daily: they may refresh later in the day, on a different schedule, or only on change. |

The mirror refreshes **at most once per day**. Daily refresh is **observed for hustle and rim** (consecutive days, 15:18–15:22Z) and publisher-stated. It is **not observed for the roster file or matchups**: the roster file was unchanged 24 hours after its last update when probed at 16:10Z. Nothing supports faster than daily.

**Proposal** (maintainer to approve; nothing installed):

| Job | Label | Schedule (local, Eastern) | Command | Requests per run |
| --- | --- | --- | --- | --- |
| Roster census | `com.basketball-intelligence-lab.mirror-roster` | **weekly, Monday 15:35** (the ADR-0048 approval) | `--groups roster` | 2 |
| Tracking and Shufinskiy tree | `com.basketball-intelligence-lab.mirror-tracking` | **weekly, Monday 15:50** | `--groups tracking,shufinskiy` | 8 |

By default the rendered plists omit `--season-end-year`, so each run derives the season from its own date (October rollover) and no reinstall is needed at a season change. Passing `--season-end-year` to the install script pins it explicitly.

**Options needing a maintainer decision (not in the plists):**

- **Daily roster trial (14 days).** Not justified yet: #256 allows more than weekly only if the mirror is observed to refresh that often, and the roster file was not. The trial would itself be the measurement (2 requests a day; identical bytes cost only a receipt). Remove the `Weekday` key from the roster plist to run it daily. Keep it only if the receipts show roster refreshes more often than weekly. The case for it: #217 measured 32% and 68% of in-season origins unusable at a 7 or 30 day census age, and §4 shows a census always leaves lag-window unknowns.
- **Daily tracking.** Hustle and rim are observed to refresh daily, which would shorten the first-visibility lag of the strict as-of tier from at most 7 days to at most 1 day at 8 requests a day. Matchups are not observed daily. ADR-0048 approved weekly.
- **Alongside #55.** The injury-report job `com.basketball-intelligence-lab.availability` fires at minute `:05` hourly from 09:05 to 22:05 local. These jobs fire Mondays at `:35` and `:50`, which are not its `:05` slots, and they are separate labels, separate logs and a separate store, so a failure cannot fail an injury capture (the isolation #217 asked for). They reuse its conventions: `~/Library/Application Support/Basketball Intelligence Lab/<job>/` support directory, a runtime copy of the source on `PYTHONPATH`, the `box-shadow-44` virtualenv (Python 3.14, DuckDB 2.0.1), `ProcessType Background`, stdout and stderr logs. The runtime copy holds only three files (`bil/__init__.py`, `bil/data/__init__.py`, `bil/data/mirror_capture.py`); the census code is analysis-side and not part of the job. Checked once by hand: those three files ran `python -B -m bil.data.mirror_capture` from a bare directory (first-draft version of the module; re-check at install).
- **Sleep and the volume.** A missed `StartCalendarInterval` fires on wake. The store lives on the external SSD: if the volume is unmounted the command exits with "parent directory is missing" instead of creating a stray tree, and the gap shows in the stderr log and the next receipt's timestamps.
- **Failure handling.** Per-asset HTTP failures become recorded gaps and a non-zero exit (2). Flags never fail a run. A maintainer should read warnings weekly: `uv run python -m bil.data.roster_census STORE` summarizes the census series; receipts carry the flags.

**To install (maintainer, after review):**

```sh
scripts/install_mirror_capture_launchd.sh --store "/Volumes/Mini SSD/code/basketball-intelligence-lab/data/raw/mirror-captures/store-v1"            # dry run: renders and lints
scripts/install_mirror_capture_launchd.sh --store "…/store-v1" --install                                                                         # copies runtime, writes the plists, launchctl bootstrap
```

The default is a dry run that renders both plists into a temporary directory and runs `plutil -lint`. Unload with `launchctl bootout gui/$(id -u)/<label>`.

## 7. Falsification and limits

- **#256 falsification:** a mirror whose terms or behavior do not support permitted private research capture must not be scheduled. Both repository licenses permit the use, no restriction was found in the files read, and behavior is a once-a-day replacement of public release assets. Not triggered. It would trigger if either license file changed, the release store were made private or a mirror started rate-limiting automated clients; the capture records every non-200.
- **Not established:** that the mirror's `updated_at` equals the NBA's own publication time; the first-publication time of any tracking game (only the first capture containing it, as the #216 revision rule says); whether the NBA corrects tracking values after publication; whether SportsDataverse reprocesses a season.
- **Roster limits.** One row per player with no dates; the census cannot show a mid-day move; Exhibit 10 and two-way players are in the file but are not distinguishable from standard contracts; players with unprovable names are unknown, not guessed. A census is not an injury or availability signal.
- **Leakage.** No EPM output was read. The 2026–27 tracking and roster files were read only for row counts, column lists, digests and team/ID structure (integrity checks); no tracking or roster values were analysed or modelled. The capture makes no use of box scores. Strict as-of use of a tracking capture still follows the #216 revision rule (first capture containing a game).

## Approval requested

Maintainer: (1) install the two weekly jobs as rendered (Monday 15:35 roster, 15:50 tracking and Shufinskiy tree); (2) decide whether to run the 14-day daily roster trial and whether to move tracking to daily (§6 options); (3) accept the census contract of §3–4, including that lag-window events leave players and teams unknown.

## Reproduce

```sh
uv run pytest tests/test_mirror_capture.py tests/test_roster_census.py -q
uv run python -m bil.data.mirror_capture "$PWD/data/raw/mirror-captures/store-v1"      # one capture (10 requests)
uv run python -m bil.data.roster_census "$PWD/data/raw/mirror-captures/store-v1"       # census series
```

## Network requests made in this run

| Host | Requests | Purpose |
| --- | --- | --- |
| `api.github.com` | 6 | the capture's four release inventories and two Shufinskiy trees |
| `github.com` | 4 | the capture's four release assets (redirect targets are logged from now on in `redirect-log.tsv`; the first capture predates that log) |
| `api.github.com` | 4 | license, README (two repositories each); **these four were made with `gh api` and were not logged** |
| `api.github.com` | 4 | metadata-only refresh probe at 16:10Z |
| NBA hosts | 0 | none |

Capture requests are in `request-log.tsv`; the probe is in `data/raw/mirror-captures/refresh-probes.tsv`.

[issue]: https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/256
