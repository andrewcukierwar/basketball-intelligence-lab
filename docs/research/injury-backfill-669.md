# Historical official NBA injury reports (#669)

[#669](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/669) backfills the league's official pregame injury reports (Out, Doubtful, Questionable, Probable and Available, with the printed reason) for 2021–22 through 2025–26 and 2026–27 to date. They are stored as immutable raw PDFs and parsed into a pinned ledger, keeping the report's publication clock next to each game's tip. This record covers the sources, the parser changes older reports need, the ledger contract and the build's audit.

Evidence labels follow the [project plan](../PROJECT_PLAN.md) §2.

## Status

- **Built (2026-12-15).** 12,168 raw PDFs from 2022-10-18 to 2025-04-13, every hourly slot, ingested and parsed with no malformed report. See [Audit of the build](#audit-of-the-build).
- **Awaiting the maintainer-run fetch** for 2021–22, 2025–26, Oct–Nov 2026 and all play-in and playoff dates: 22,300 planned URLs. See the [Runbook](#runbook).
- Not yet fed to #644, #544 or #667. Those need the complete fetch and their own protocols.

## Sources

| Source | Role | Coverage | Evidence |
| --- | --- | --- | --- |
| Official PDFs, `ak-static.cms.nba.com/referee/injury/` | Primary bytes | Everything not covered by the mirror | Maintainer-run fetch only (ADR-0051, ADR-0082). Agents never request NBA hosts. |
| [`akng8/nba-injury-scraper`](https://github.com/akng8/nba-injury-scraper) @ `02cfe44` | Raw bytes via an open GitHub mirror | 12,168 PDFs: all 24 hourly slots on 501 of 509 dates, 2022-10-18 to 2025-04-13 | **Documented:** 10,906 files are byte-identical (SHA-256) to an independent manifest. The other 1,262 (overnight slots) are not in that manifest. The repository has no license, so use is private and noncommercial, with no redistribution. |
| [`yangzhou-tysportsanalytics/nba-point-in-time-availability-benchmark`](https://github.com/yangzhou-tysportsanalytics/nba-point-in-time-availability-benchmark) @ `e967da0`, `league/public/sources*.csv` | URL plan and SHA-256 oracle | 25,271 official URLs with byte counts and SHA-256: regular season 2021-10-18 to 2026-04-12, plus a late-evening window | MIT code. The CSVs list the official URLs only, not the documents. |
| SportsDataverse `nba_stats_injury_report` release (CC BY 4.0) | Independent parsed rows for corroboration | 2018–19 to 2026–27, slots with changed rows only | ADR-0051 mirror. Not a raw-bytes source. |

**Documented** (package sources, archived reports and our own parse of all 12,168 PDFs): until the morning of 2025-12-22 the league published hourly and named files by hour only. `Injury-Report_2023-01-10_05PM.pdf` prints `05:30 PM`. From 2025-12-22 09:00 ET reports are published every 15 minutes and named with the minute (`_05_15PM`). The parse of all 12,168 PDFs found every printed clock on :30. One archived 2025-12-21 file prints 05:45 PM, so the ledger always uses the printed clock. The bucket answers an unpublished slot with S3 `403 AccessDenied`, according to package documentation. **Inferred:** the 2023-24 player participation policy changed rest rules but not report timing.

Other routes checked by the #669 research swarm and not used:

- Internet Archive copies: about 2,000 to 5,000 PDFs per season, a sparse lower bound.
- The seasonal index pages: daily rolling lists, not cumulative.
- Parsed-only datasets (The Injury Report CSV, Stat Surge): one report per day, without raw bytes.

## Parser

The live parser `bil.data.availability_report` stays unchanged and strict, because the #55/#170 path and `m12_rehearsal` depend on it. `bil.data.injury_history` reuses its row model and adds what older files need. All of these are **Documented** on the 12,168-PDF corpus:

- **Rotated pages.** Through about April 2023 the league's iTextSharp writer drew the table on a portrait page with `/Rotate 90` (4,077 reports). The page is mapped back to reading order (`orient`). A page-count glyph drawn at the origin is dropped. Header labels are widened 1.5 pt, because those files print cells about 1 pt left of their label.
- **Printed game times.** These are kept per game. Times print without AM/PM: 1:00–10:59 are read as PM, and 11:xx and 12:xx stay as printed.
- **Single-team matchups.** Some reports print only one team of a game, with no block for the other, not even `NOT YET SUBMITTED`. That happened in 2,148 game rows. The report is kept, the game gets `teams_listed = 1`, and the unlisted team stays **unknown**, never "no injuries". The live parser rejected these reports until #709; it now keeps them too and leaves the unlisted team without a submission (unknown).
- **Layout quirks.** Dates may be listed out of order (the 2022-12-31 reports list 1 January first). A blank Game Time after a new date is a merged cell, so the previous time carries over.
- **Reason reconstruction.** Four repairs, each counted per report in `reports` so a consumer can audit or exclude them:
  - `page_continuations` (5,429): a two-line reason split by a page break. The tail prints alone at the top of the next page and is joined to the previous page's last player in the same team block.
  - `offset_reasons` (231): on rotated pages, an over-long reason printed in a smaller font sits 4 pt above its player row.
  - `three_line_reasons` (635): outer lines 14 pt above and below a player row that holds the middle line.
  - Hyphens broken at a line end (`Two- Way`) are rejoined.

  A reason row moves only when exactly one player row claims it. Anything else still marks the team block `invalid` (`unattributed_reason_row`).
- **Clock check.** The printed clock is authoritative and must be within an hour of the file name's slot.

Two independent swarm agents developed the same rotation fix from Internet Archive samples. Their patched copies gave identical results to the live parser on 2023–24 and 2026–27 samples.

## Ledger contract

`python -m bil.data.injury_ledger build STORE OUT` writes four parquet tables, with all columns stored as VARCHAR, plus `manifest.json` holding their SHA-256s:

- `reports`: URL, source, SHA-256, `manifest_match`, file-name slot, `publication_et` (the printed clock), parse status.
- `games`: printed tip (`printed_tip_et`), ESPN scheduled tip, `published_before_tip`, `minutes_before_printed_tip`, `teams_listed`, and the NBA `game_id` matched on date, away and home tricodes in the pinned SDV schedule.
- `submissions`: one row per team block, with `reported`, `not_submitted` or `invalid` and the live parser's issue codes.
- `players`: printed name, status, reason, the #489 severity tier, and the resolved `player_id` with `match_scope`. Severity is classified on the reason after its `Injury/Illness - ` category prefix. Otherwise the word "Illness" would put every injury in the `illness` tier, as the first build did. The live classifier had the same defect until #710, which now strips the prefix inside `classify_injury_reason`.

**Clock (Original).** The historical files carry no observed capture clock. Their availability basis is therefore `printed_publication_clock`, unlike #55's `capture_bound`. A consumer picks, per game, the latest report whose `publication_et` is at or before its own forecast origin. Nothing in the build reads outcomes.

**Identity (Inferred).** Printed names are resolved only within the reported team's pool for that season and the adjacent ones. The pool is built from SDV season rosters, box-score appearance logs and dated roster events, using the ADR-0051 alias ledger and #170's name key. If the exact key fails, a suffix- and punctuation-folded key must hit exactly one player on the team (`team_folded`, for example `Butler, Jimmy` → `Jimmy Butler III`). A league-wide fallback must also be unique, and these rows are flagged `league`. The pools were collected after the fact. They are an identity crosswalk only: being in a pool never means a player was available, and players absent from a report stay unknown.

## Audit of the build

The build is `data/processed/injury-ledger-669/akng8-v4` (private), from store receipts SHA-256 `9d5ee8c1…`, with `players.parquet` SHA-256 `089aea1a…`. The figures are **Documented**:

| Season | Reports | Player rows | Joined to `player_id` | Distinct unmatched names | Games with a pre-tip report |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2022–23 | 4,101 | 304,031 | 98.79% | 19 | 1,230 / 1,230 listed |
| 2023–24 | 4,097 | 338,227 | 98.47% | 23 | 1,230 / 1,230 listed |
| 2024–25 | 3,970 | 356,186 | 98.68% | 39 | 1,211 / 1,211 listed |

- 0 malformed reports, 0 SHA-256 mismatches against the manifest.
- Every season meets the ≥ 95% join target.
- **Team blocks.** Of 348,978 team blocks, none on a scheduled game is `invalid`. The first build had 6,423 (1.8%) before the reason repairs above.
- **Unscheduled games.** 525 team blocks (107 of them `invalid`) belong to 9 report games with no schedule match. These are games postponed after the report was printed, for example GSW@UTA on 2024-01-17, after the death of Jazz assistant coach Dejan Milojević, and CHA@LAL in January 2025, during the Los Angeles wildfires. Their rows carry `join_status = unscheduled`.
- Printed tips agree with ESPN within 30 minutes for 3,669 of 3,675 games.
- **Unmatched names.** These are two-way and G League players who appear in no BIL roster, box or movement source (for example `Nowell, Markquis`, `Cazalon, Malcolm`), plus nickname changes (`Carrington, Carlton` against `Bub Carrington`).
- **Severity tiers** over 998,444 player rows:

  | Tier | Rows |
  | --- | ---: |
  | `minor_soft_tissue` | 367,491 |
  | `g_league_two_way` | 285,891 |
  | `unknown` | 228,098 |
  | `major_surgery_return` | 66,943 |
  | `illness` | 31,721 |
  | `personal_suspension` | 13,941 |
  | `rest_load_mgmt` | 4,359 |

- **Game-date coverage.** Against all scheduled dates, coverage is 75–77%. That is expected, because the mirror has no play-in or playoff dates; those are in the fetch plan.

**Corroboration (Documented).** The ledger was compared with the SportsDataverse parse of the same reports: 5,368 overlapping reports and 529,049 player rows joined on report time, team and printed name.

- Status agreement is 100%.
- Reason text agrees exactly on 99.75% of rows, and on 99.95% once hyphenation is ignored. The 1,061 hyphen-only differences are SportsDataverse rows that keep a line-end break (`Non- displaced`) where the ledger rejoins it.
- Most of the 280 remaining differences are cosmetic: squeezed small-font reasons lose some inter-word spaces (`ConcussionProtocol`), or spaces sit before punctuation. In a few three-line reasons, SportsDataverse has the words out of order.
- In the first build, reason agreement was 82.5%.

Phase-2 verification (independent spot-checks of 70 random reports, the SportsDataverse comparison and code review) is recorded in the [handoff](../agent-runs/2026-12-15-issue-669.md).

## Runbook

The maintainer runs these on this Mac. Paths are private and live under `data/`.

```sh
B="$PWD/data/raw/injury-backfill-669"
uv sync --locked --extra pilot --extra availability
# 1. Fetch (maintainer only). At most 2,000 HTTP requests per run (retries included), 2 s apart, resumable.
#    Hourly-equivalent :30 slots for every season come first.
uv run python -m bil.data.injury_backfill fetch "$B/plans/maintainer-plan-v1.json" "$B/store"
# 2. Rebuild the ledger into a NEW directory, then audit it.
uv run python -m bil.data.injury_ledger build "$B/store" data/processed/injury-ledger-669/<new> \
  --box-log 2022=data/raw/2021-22/issue-25-v1/player_game_logs.parquet ...   # see the handoff
uv run python -m bil.data.injury_ledger audit data/processed/injury-ledger-669/<new>
```

The plan (`maintainer-plan-v1.json`, 34,468 URLs) is the union of three sets:

- the two SHA-256 manifests
- the mirror listing
- every slot from 09:00 to 23:45 ET (the :30 slots only in the hourly era) on 240 play-in and playoff dates for 2021–22 to 2025–26 and on 37 dates from 2026-10-20 to 2026-11-27

From 2026-11-28 on, #55 snapshots already exist. 12,168 URLs are stored; 22,300 remain: 11,644 hourly-equivalent slots first, then 10,656 others. At the default cap that is about six runs for the hourly series and twelve in total. A run stops by itself after ten consecutive failures. A slot that answers `AccessDenied` counts as never published only when the answer comes at least two hours after its clock; earlier answers are retried on the next run.

## Limitations

- 2021–22 has no raw mirror. Until the fetch runs it has no ledger rows.
- Mirror bytes are verified against an independent manifest, not against the NBA directly. The 1,262 overnight mirror files have no second source.
- `printed_publication_clock` assumes a report was public at its printed time. The publication lag is unmeasured historically; #55 measures it going forward.
- Reasons extracted from squeezed small-font cells can lose inter-word spaces (`ConcussionProtocol`). Status is unaffected.
- On the three autumn fall-back days, a printed `01:30 AM` clock is ambiguous. It is read as the first occurrence (EDT, `fold=0`), which affects at most one overnight report per day.
- Player pools come from retrospective rosters. A wrong join is possible where two players on the same team fold to the same key; the resolver then fails closed.
- Rights: these are NBA documents used for private, noncommercial research with no redistribution. The NBA terms (2026-07-13) contain no explicit automated-access clause. `ak-static`'s robots.txt sets `Crawl-delay: 1` and has no rule for `/referee/injury/`. `www.nba.com` disallows Claude agents, which is why agents never fetch.
