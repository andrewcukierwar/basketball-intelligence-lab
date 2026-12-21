# Historical official NBA injury reports (#669)

[#669](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/669) backfills the league's official pregame injury reports (Out, Doubtful, Questionable, Probable and Available, with the printed reason) for 2021–22 through 2025–26 and 2026–27 to date. They are stored as immutable raw PDFs and parsed into a pinned ledger, keeping the report's publication clock next to each game's tip. This record covers the sources, the parser changes older reports need, the ledger contract and the build's audit.

Evidence labels follow the [project plan](../PROJECT_PLAN.md) §2.

## Status

- **Complete (2026-12-17).** The store holds 34,438 raw PDFs: 12,168 from the mirror (2022-10-18 to 2025-04-13) and 22,270 from the maintainer-run official fetch of 2026-12-16 and 2026-12-17. The other 30 planned URLs were never published. All 34,438 PDFs parse, with no malformed report. See [Audit of the build](#audit-of-the-build).
- Coverage runs from the 2021–22 opener through 2026-11-27, including the play-in and playoffs. From 2026-11-28, #55's live snapshots take over.
- Not yet fed to #644, #544 or #667. Each needs its own protocol.

## Sources

| Source | Role | Coverage | Evidence |
| --- | --- | --- | --- |
| Official PDFs, `ak-static.cms.nba.com/referee/injury/` | Primary bytes | Everything not covered by the mirror | Maintainer-run fetch only (ADR-0051, ADR-0082). Agents never request NBA hosts. |
| [`akng8/nba-injury-scraper`](https://github.com/akng8/nba-injury-scraper) @ `02cfe44` | Raw bytes via an open GitHub mirror | 12,168 PDFs: all 24 hourly slots on 501 of 509 dates, 2022-10-18 to 2025-04-13 | **Documented:** 10,906 files are byte-identical (SHA-256) to an independent manifest. The other 1,262 (overnight slots) are not in that manifest. The repository has no license, so use is private and noncommercial, with no redistribution. |
| [`yangzhou-tysportsanalytics/nba-point-in-time-availability-benchmark`](https://github.com/yangzhou-tysportsanalytics/nba-point-in-time-availability-benchmark) @ `e967da0`, `league/public/sources*.csv` | URL plan and SHA-256 oracle | 25,271 official URLs with byte counts and SHA-256: regular season 2021-10-18 to 2026-04-12, plus a late-evening window | MIT code. The CSVs list the official URLs only, not the documents. |
| SportsDataverse `nba_stats_injury_report` release (CC BY 4.0) | Independent parsed rows for corroboration | 2018–19 to 2026–27, slots with changed rows only | ADR-0051 mirror. Not a raw-bytes source. |

**Documented** (package sources, archived reports and our own parse of all 12,168 PDFs): until the morning of 2025-12-22 the league published hourly and named files by hour only. `Injury-Report_2023-01-10_05PM.pdf` prints `05:30 PM`. From 2025-12-22 09:00 ET reports are published every 15 minutes and named with the minute (`_05_15PM`). The parse of all 12,168 PDFs found every printed clock on :30. One archived 2025-12-21 file prints 05:45 PM, so the ledger always uses the printed clock. The bucket answers an unpublished slot with S3 `403 AccessDenied`, according to package documentation. **Inferred:** the 2023-24 player participation policy changed rest rules but not report timing.

**Documented** (the official fetch):
- Hourly-named files from 2025-12-19 to 2025-12-22 08:00 already print the :45 report (61 files). The quarter-hour cadence began before the file names changed.
- On 2026-10-30 the first report is the 4:00 PM ET file, which prints 4:05 PM: the 28 slots from 9:00 AM to 3:45 PM were never published.
- Two 2026-04-30 playoff slots were never published.
- A few 2026 reports print a clock 1–14 minutes after their slot. On the 2021-11-07 fall-back day, `Injury-Report_2021-11-07_01AM.pdf` prints 01:00 (EDT), 30 minutes before its slot.

The ledger always uses the printed clock.

Other routes checked by the #669 research swarm and not used:

- Internet Archive copies: about 2,000 to 5,000 PDFs per season, a sparse lower bound.
- The seasonal index pages: daily rolling lists, not cumulative.
- Parsed-only datasets (The Injury Report CSV, Stat Surge): one report per day, without raw bytes.

## Parser

The live parser `bil.data.availability_report` stays unchanged and strict, because the #55/#170 path and `m12_rehearsal` depend on it. `bil.data.injury_history` reuses its row model and adds what older files need. All of these are **Documented** on the full 34,438-PDF corpus:

- **Rotated pages.** Through 2023-05-02 the league's iTextSharp writer drew the table on a portrait page with `/Rotate 90` (8,851 reports). The page is mapped back to reading order (`orient`). A page-count glyph drawn at the origin is dropped. Header labels are widened 1.5 pt, because those files print cells about 1 pt left of their label.
- **Printed game times.** These are kept per game. Times print without AM/PM. 12:xx is noon (weekend, holiday and international games), and 1:00–11:59 are read as PM. From 2025–26 the league schedules 11:00 PM ET tips: all 18 games printed `11:00` tipped at 23:00 ET, and all 25 printed `12:xx` at noon.
- **Single-team matchups.** Some reports print only one team of a game, with no block for the other, not even `NOT YET SUBMITTED`. That happened in 9,489 game rows. The report is kept, the game gets `teams_listed = 1`, and the unlisted team stays **unknown**, never "no injuries". The live parser rejected these reports until #709; it now keeps them too and leaves the unlisted team without a submission (unknown).
- **Layout quirks.** Dates may be listed out of order (47 reports; for example, the 2022-12-31 reports list 1 January first). A blank Game Time after a new date is a merged cell, so the previous time carries over.
- **Reason reconstruction.** Four repairs, each counted per report in `reports` so a consumer can audit or exclude them:
  - `page_continuations` (15,298): a two-line reason split by a page break. The tail prints alone at the top of the next page and is joined to the previous page's last player in the same team block.
  - `offset_reasons` (1,418): on rotated pages, an over-long reason printed in a smaller font sits 4 pt above its player row.
  - `three_line_reasons` (2,138): outer lines 14 pt above and below a player row that holds the middle line.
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

**Hindsight fields (Original).** Some columns come from the final schedule, not from the report:
- `game_id`, `season_type`, `join_status` and `espn_tip_utc`;
- `unscheduled`, which encodes a later postponement.

For a game whose tip moved, `published_before_tip` is measured against the printed tip, not the real one. A forecasting consumer may use only `publication_utc`, the printed fields and the parsed statuses at or before its origin. It treats the schedule joins as labels for keys and evaluation, never as features.

**Identity (Inferred).** Printed names are resolved only within the reported team's pool for that season and the adjacent ones. The pool is built from SDV season rosters, box-score appearance logs and dated roster events, using the ADR-0051 alias ledger and #170's name key. If the exact key fails, a suffix- and punctuation-folded key must hit exactly one player on the team (`team_folded`, for example `Butler, Jimmy` → `Jimmy Butler III`). A league-wide fallback must also be unique, and these rows are flagged `league`. The pools were collected after the fact. They are an identity crosswalk only: being in a pool never means a player was available, and players absent from a report stay unknown.

## Audit of the build

The build is `data/processed/injury-ledger-669/full-v6` (private), from store receipts SHA-256 `e8079e40…`. Its `players.parquet` SHA-256 is `c06982e8…` and its `games.parquet` SHA-256 is `c1f7daad…`. The figures are **Documented**:

| Season | Reports | Player rows | Joined to `player_id` | Distinct unmatched names | Game dates with a pre-tip report | Scheduled games with a pre-tip report |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2021–22 | 4,441 | 305,367 | 97.33% | 102 | 213 / 213 | 1,323 / 1,323 |
| 2022–23 | 4,822 | 312,179 | 98.83% | 19 | 212 / 212 | 1,320 / 1,320 |
| 2023–24 | 4,802 | 346,558 | 98.51% | 23 | 208 / 208 | 1,318 / 1,319 |
| 2024–25 | 4,822 | 370,857 | 98.56% | 62 | 214 / 214 | 1,321 / 1,321 |
| 2025–26 | 13,359 | 971,815 | 98.26% | 71 | 212 / 212 | 1,322 / 1,322 |
| 2026–27 (to 2026-11-27) | 2,192 | 192,125 | 99.12% | 4 | 37 / 37 | 281 / 281 |

The game counts are against the pinned SDV schedule: regular season, NBA Cup final, play-in and playoffs. The one gap is BOS@NYK on 2023-10-25 (`0022300065`). None of that day's 31 reports lists the game. The 5:30 PM PDF was checked directly and has no BOS or NYK line, so the omission is in the source.

- 0 malformed reports out of 34,438. 0 SHA-256 mismatches: 14,365 official downloads are byte-identical to the independent manifest.
- **Join rate.** Every season meets the ≥ 95% target. 2021–22 is lowest (97.33%), with 8,158 player rows lacking a `player_id`: 6,826 unmatched names and 1,332 rows with no team. **Inferred:** the unmatched names are mostly two-way players absent from every BIL roster source (`Smith, Chris`, `Ayayi, Joel`, `Garrett, Marcus`), plus December 2021 hardship signings.
- **Team blocks.** None of the 872,230 team blocks on a scheduled game is `invalid` (875,385 team blocks in all).
- **Unscheduled games.** 3,155 team blocks (107 `invalid`) belong to 27 report games with no schedule match. Most were postponed and moved to another date in the pinned schedule:
  - December 2021 COVID postponements;
  - GSW@UTA on 2024-01-17;
  - the January 2025 Los Angeles wildfires;
  - MIL@NOP on 2025-01-22;
  - the January 2026 winter-storm games (for example DAL@MIL, moved to 2026-03-31).

  Three are All-Star events printed as `UNK@UNK`. One GSW@HOU entry on 2024-12-04, in a single report, has no match.
- **Printed vs ESPN tips.** They agree within 30 minutes for 6,877 of 6,891 game–tip pairs. The 14 others cover 13 games:
  - Five are games the January 2026 storms moved to a new time. Earlier reports print the original time, and ORL@SAS printed two different times.
  - Eight are one-off gaps from 2022–2025.
- **Unmatched names.** These are two-way and G League players who appear in no BIL roster, box or movement source (for example `Bates, Tamar`, `Djurisic, Nikola`, `Nowell, Markquis`), plus nickname changes (`Carrington, Carlton` against `Bub Carrington`).
- **Severity tiers** over 2,498,901 player rows:

  | Tier | Rows |
  | --- | ---: |
  | `minor_soft_tissue` | 895,044 |
  | `unknown` | 653,548 |
  | `g_league_two_way` | 643,564 |
  | `major_surgery_return` | 191,489 |
  | `illness` | 73,196 |
  | `personal_suspension` | 29,881 |
  | `rest_load_mgmt` | 12,179 |

**Corroboration (Documented).** The ledger was compared with the SportsDataverse parse (`nba_stats_injury_report` release; the 2023–2025 files were retrieved 2026-12-15 and the 2022, 2026 and 2027 files 2026-12-17). The two share 11,898 reports and 1,117,634 player rows, joined on report time, team and printed name.

| Season | Rows | Status agreement | Reason exact | Reason, ignoring hyphenation |
| --- | ---: | ---: | ---: | ---: |
| 2021–22 | 176,695 | 100% | 99.61% | 99.63% |
| 2022–23 | 164,547 | 100% | 99.89% | 99.92% |
| 2023–24 | 182,028 | 100% | 99.60% | 99.94% |
| 2024–25 | 194,686 | 100% | 99.77% | 99.98% |
| 2025–26 | 334,641 | 100% | 99.96% | 99.96% |
| 2026–27 | 65,037 | 100% | 99.99% | 99.99% |

- The hyphen-only differences are SportsDataverse rows that keep a line-end break (`Non- displaced`) where the ledger rejoins it.
- Most remaining differences are reasons that lose inter-word spaces (see [Limitations](#limitations)).
- In the first build, reason agreement was 82.5%.

Phase-2 verification (independent spot-checks of 70 random reports, the SportsDataverse comparison and code review) is recorded in the [2026-12-15 handoff](../agent-runs/2026-12-15-issue-669.md). The full build is recorded in the [2026-12-17 handoff](../agent-runs/2026-12-17-issue-669-full-ledger.md).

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

From 2026-11-28 on, #55 snapshots already exist. The maintainer ran the fetch on 2026-12-16 and 2026-12-17: 22,270 stored, 30 never published and 0 failures. A run stops by itself after ten consecutive failures. A slot that answers `AccessDenied` counts as never published only when the answer comes at least two hours after its clock; earlier answers are retried on the next run.

## Limitations

- Mirror bytes are verified against an independent manifest, not against the NBA directly. The 1,262 overnight mirror files have no second source.
- `printed_publication_clock` assumes a report was public at its printed time. The publication lag is unmeasured historically; #55 measures it going forward.
- Reasons extracted from squeezed small-font cells can lose inter-word spaces (`ConcussionProtocol`, `Health and SafetyProtocols`). This affects 1,068 player rows (18 distinct reasons). The ledger keeps the extracted text rather than guess at the spaces. Status is unaffected. A severity keyword fused to another word (`BackSoreness`) falls to `unknown`, never to a different tier.
- On the three autumn fall-back days, a printed `01:30 AM` clock is ambiguous. It is read as the first occurrence (EDT, `fold=0`), which affects at most one overnight report per day.
- Player pools come from retrospective rosters. A wrong join is possible where two players on the same team fold to the same key; the resolver then fails closed.
- Rights: these are NBA documents used for private, noncommercial research with no redistribution. The NBA terms (2026-07-13) contain no explicit automated-access clause. `ak-static`'s robots.txt sets `Crawl-delay: 1` and has no rule for `/referee/injury/`. `www.nba.com` disallows Claude agents, which is why agents never fetch.
