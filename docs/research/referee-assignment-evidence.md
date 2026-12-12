# Referee history and pregame assignment evidence (#563)

**Verdict (falsification outcome):** pregame referee assignments are **not qualified** by the
evidence available offline. No timestamped pregame assignment receipt exists in the pinned
local data, and the public assignment source was not fetched or cleared for collection in
this run (the maintainer is checking it independently). What the pinned archives do qualify
is a **retrospective diagnostic**: officials credited on final-feed events, recoverable for
2025–26 from both Bentes and its upstream CDN feed (and, upstream, several earlier seasons).
That diagnostic must never be presented as the pregame crew. The new module
`bil.data.official_assignments` implements the receipt contract, point-in-time lookup and
postgame reconciliation so a future maintainer-run capture can be admitted — or rejected —
against explicit gates.

## 1. Evidence layers that must not be conflated

| Layer | When it exists | Timing evidence | Permitted use here |
| --- | --- | --- | --- |
| **Assignment** | Crew published by the league before the game | Source publication timestamp plus our capture timestamp | The only layer the pregame lookup accepts (`assignment` records), and only when both times are ≤ the forecast origin |
| **Substitution** | A named replacement for an assigned official, published before the game (contract definition; real notice format unverified) | Same pair of timestamps; carries `replaces_official_id` | Replaces that member in the effective crew once visible; without a target it is reported but does not alter the crew |
| **Alternate** | Official listed as alternate, not assigned to work the game | Same pair of timestamps | Reported separately, never counted in the crew |
| **Observed event official** | ID credited on foul/turnover/violation events in the final feed | Event time only (game clock); feed capture is postgame | Retrospective diagnostics and postgame audit (`ObservedOfficialSet`, `reconcile_after_game`) only |

An observed set is structurally incomplete as crew evidence even when it has three IDs: in
2025–26 Bentes regular-season events an official ID appears on only 66,401 of 622,187 rows
(10.7%; fouls 50,169 of 50,189, turnovers 14,211 of 35,695, plus a minority of violations),
so a crew member credited with no such event would be invisible. Four observed IDs likewise
prove nothing about the pregame list — see §3.

## 2. Assignment-source audit: gate before any collection

No live page was fetched for this issue. The table is the audit the maintainer must complete
before any capture is attempted; every row is currently **unknown**, which blocks collection.

| Question for [NBA referee assignments](https://official.nba.com/referee-assignments/) | Why it gates admission |
| --- | --- |
| Rights: terms, robots, retention and redistribution of page bytes (private research under `data/` vs publication of aggregates) | Determines whether raw captures may be stored at all, and where |
| Retention: are past dates reachable, or does the page show only the current slate? Do substitutions remain visible? | A current-only page with no archive cannot supply historical point-in-time evidence after the fact |
| Timestamps: is a publication/update time shown, with what granularity and timezone? | A date-only page cannot prove the crew was knowable before a forecast origin; the contract would need a new, explicit basis (compare the dated-movement rule in `player_identity.py`) rather than silently treating capture time as publication time |
| Stable IDs: are officials identified by numeric IDs, names only, or both? Is there an official roster giving the ID↔name crosswalk? | Names alone make identity resolution fragile (initials, name changes); unresolved/conflict handling in the module assumes IDs plus a curated crosswalk |
| Game linkage: NBA game ID, or matchup/date only? | Matchup+date linkage needs an unambiguous crosswalk to scheduled games, with ambiguous matches quarantined |
| Roles and revisions: crew chief/referee/umpire/alternate labels? How and when are changes published? | The receipt contract distinguishes assignment/substitution/alternate; the source must be able to feed those kinds without invention |
| Cadence: when is the slate published relative to tip-offs? | Decides whether a tip−30m origin can ever see the crew; measured in the pilot (§5), not assumed |

Historical alternatives considered offline, none qualified as pregame evidence:

- **NBA Last Two Minute reports archive** — selected postgame officiating adjudications (repo
  audit in `machine-only-possession-source-audit.md`); by construction not full pregame crews.
- **Official scorer report PDFs** — postgame publications (same repo audit sampled one);
  any officials listed are observed after the game.
- **Basketball-Reference boxscores** — postgame officials lists; the repo audit credits
  Sportradar lineage. Observed, not pregame; rights/retention not audited here.
- **CDN liveData / Bentes / Shufinskiy archives** — final event feeds carrying `officialId`.
  This is the observed layer quantified in §3. The `nbastatsv3` archives inspected locally
  have no official column at all (2025 file header checked), so V3 is not a carrier.

## 3. Pinned archived event official IDs, inspected closely

All reads were offline from the maintainer's private data root; extracted CSVs went to a
temporary directory outside the repository. File naming below uses the season *ending* year
for Bentes (`pbp_regular_2026` = 2025–26) and the season *starting* year for CDN archives
(`cdnnba_2025` = 2025–26).

### Bentes files (parquet, `official_id` DOUBLE)

| File | Rows | Games | Positive-ID events | Distinct IDs/game |
| --- | --- | ---: | ---: | --- |
| `pbp_regular_2025.parquet` (2024–25), SHA-256 `c8514240…98e6` | 592,259 | 1,230 | **0** (column all null) | 0 in all games |
| `pbp_regular_2026.parquet` (2025–26), SHA-256 `b89e4fb2…608c0e` | 622,187 | 1,230 | 66,401 | **exactly 3 in all 1,230 games**; 84 distinct IDs |
| `pbp_playoffs_2026.parquet` (2025–26), SHA-256 `9c0bcbed…646e` | 43,289 | 85 | 5,012 | 3 in 79 games, **4 in 6 games** |

The six four-ID playoff games are `0042500122`, `0042500155`, `0042500165`, `0042500173`,
`0042500176`, `0042500207`. In five of them the fourth ID carries exactly **one** credited
event (e.g. `1628159` with one event at `number_event` 445 in `0042500122`). The exception,
`0042500173`, has `1627524` credited three times across the whole game alongside the other
three. Single-event fourth IDs are indistinguishable offline from scorer misattribution.

### Upstream CDN archives qualify the "absent through 2024–25" reading

The absence is a property of the Bentes parquet, not of the upstream feed. The pinned
Shufinskiy CDN archives (`cdnnba_<start-year>`, rights ref `nba-stats-private-noncommercial-pilot`
in the local snapshot manifest) carry a populated `officialId` in every regular-season file
inspected:

| CDN file | Rows | Games | Positive events | Games by distinct-ID count |
| --- | ---: | ---: | ---: | --- |
| `cdnnba_2020` (2020–21) | 605,198 | 1,080 | 59,294 | 2 IDs: 10; 3 IDs: 1,070 |
| `cdnnba_2021` | 691,875 | 1,230 | 68,328 | 2: 8; 3: 1,222 |
| `cdnnba_2022` | 679,732 | 1,230 | 69,028 | 2: 3; 3: 1,227 |
| `cdnnba_2023` | 674,937 | 1,230 | 64,213 | 2: 1; 3: 1,229 |
| `cdnnba_2024` | 686,008 | 1,230 | 63,331 | 2: 1 (`0022400150`); 3: 1,229 |
| `cdnnba_2025` (2025–26) | 708,268 | 1,230 | 66,403 | 3: 1,230 |

Bentes-vs-CDN reconciliation for 2025–26: per-game official **sets are identical in all
1,230 regular-season and all 85 playoff games**; positive-event counts differ by one event
in two regular games (`0022500109`, `0022501009`: CDN 52 vs Bentes 51). So Bentes preserves
the CDN field in its 2026 file and drops it in earlier files. The correct era statement is:
*observed IDs are retrospectively recoverable from pinned CDN archives at least back to
2020–21; the Bentes parquet only carries them from 2025–26.* None of this is pregame evidence.

### Anomalous IDs recur and stay unresolved

- `11629177` (eight digits): 12 credited events in one 2024–25 CDN game (`0022400280`) and
  11 in one 2025–26 game (`0022500621`, confirmed in both CDN and Bentes). A feed-consistent
  identifier used in a single whole game each season — but no pinned file gives it a name.
- `196295108`: 19 events in one 2024–25 CDN game (`0022400087`, full-game span).
- `623127`: 13 events in `0022501106` (2025–26), its only game that season.
- `196700040`, `196700065`, `196700069`, `196700070`: see the December snapshot below.

No pinned local file contains an official name crosswalk: CDN actions carry `officialId`
only, and Bentes event rows name players, not referees. Recurring low-frequency IDs (e.g.
`1641518`, three games in 2025–26) still span whole games, consistent with infrequently
used crew members rather than mid-game substitutes. The module therefore flags IDs above
10,000,000 with `magnitude_outlier_vs_pinned_feeds` as a review cue only: **not rejected,
not renamed, still unresolved** without a verified crosswalk entry. Magnitude alone cannot
distinguish a genuine new ID block from a placeholder or feed error — `623127` is below the
threshold yet equally unexplained, and ordinary-looking IDs without crosswalk entries are
equally unresolved.

### December 11 snapshot (current season, 2026–27)

The December 11 `postgame_github` capture (`20261211T083005Z`, observed
2026-12-11T08:30:05Z) re-observed the Bentes `pbp_regular_2027` object first captured
December 10 (HTTP 304, not modified): SHA-256 `3f125235…8142`, 6,383,662 bytes. Its content:

- 175,900 rows, **342 games** (2026-10-20 to 2026-12-08) — exactly the scheduled regular-season
  games through Dec 8 in the pinned `nba_schedule_2027.parquet`;
- 20,302 positive-ID events, 87 distinct IDs, range 1,146–196,700,070;
- **338 games with three IDs and four games with four IDs**, namely:

| Game | The four observed IDs (credited events) | Pattern |
| --- | --- | --- |
| `0022600087` (2026-10-21) | 1162 (34), 203592 (20), `196700065` (16, events 9–332), 1641518 (9, events 354–568) | 1967… ID stops mid-game; a regular-block ID starts just after |
| `0022600122` (2026-10-26) | 201639 (16), 202041 (15), `196700040` (13, events 33–399), 1630888 (8, events 440–542) | Same truncated-then-replaced pattern |
| `0022600126` (2026-10-26) | 1162 (34), 202026 (15), `196700069` (3, events 33–50), 1630879 (19, events 142–540) | Same pattern |
| `0022600146` (2026-10-29) | 201246 (21), 204059 (20), `196700070` (7, events 43–219), 1630880 (7, events 308–590) | Same pattern |

Two further facts prevent a tidy placeholder story: the replacement IDs (`1641518`,
`1630888`, `1630879`, `1630880`) all appear as ordinary full-game crew members in other
games of the same file, and `196700040` also appears with a full-game span (22 events,
events 90–578) in the three-ID game `0022600188`. Offline, in-game replacement and a
mid-game feed-ID correction are both consistent with the pattern and cannot be separated.
Either way they are a constructive proof of the central rule: **the final observed set is
not the pregame crew**, because at least one of {assigned crew, who started the game, who
finished it} differs in these four games. Postgame revision risk within this window is
otherwise low: observed sets for games common to the Dec 2, Dec 8 and Dec 11 Bentes
snapshots are unchanged (303 and 336 common games, zero set differences).

### Coverage by era and clock

- **Observed (retrospective):** 2025–26 regular 1,230/1,230 scheduled games and playoffs
  85/85 in both Bentes and CDN; 2026–27 342/342 scheduled regular games through Dec 8 in
  the Dec 11 snapshot. CDN regular files 2020–21…2024–25 likewise cover every scheduled
  regular game with at least two IDs (one two-ID game each in 2023–24/2024–25).
- **Pregame assignment (the layer a forecast needs):** zero captured receipts locally, so
  coverage is *missing*, not a measured zero from an attempted capture.
- **By clock:** the pinned schedule files carry game dates but no tip-off clock, so
  tip-lead coverage cannot be computed from them. `coverage_report` requires explicit
  `ScheduledGame.tip_at` values and reports assigned/incomplete/unresolved/missing by
  season era at each lead (default 24h, 1h, 30m); the pilot in §5 supplies the real clocks.

## 4. Contract implemented (`bil.data.official_assignments`)

- `AssignmentRecord`: game ID (canonical 10-digit; CDN integer and Bentes string forms both
  accepted), positive official ID (integral Parquet DOUBLEs accepted), kind
  (`assignment`/`substitution`/`alternate`), optional verbatim role, `replaces_official_id`
  (substitutions only), revision ≥ 1, source name + SHA-256 of source bytes, and aware
  `published_at` ≤ `captured_at`. Bad clocks, digests, kinds or IDs fail closed.
- `IdentityCrosswalk`: built only from curated `(official_id, display_name)` rows. Blank
  names never verify; conflicting names resolve to `conflict` with no name; absent IDs
  resolve to `unresolved`. This is the sole source of names in lookup results.
- `lookup_pregame_crew`: visible only if `published_at ≤ origin` **and**
  `captured_at ≤ origin`; the highest visible revision per kind wins; visible substitutions
  with a target replace that member; alternates never join the crew. Statuses are
  `assigned` (full-size crew, every identity verified), `unresolved_identity`,
  `incomplete_crew`, `missing_crew`. Origins at/after a supplied scheduled tip are refused.
  Future receipts contribute nothing to a result — not even their IDs (tested). Passing an
  `ObservedOfficialSet` raises `TypeError`.
- `build_observed_officials`: aggregates final-feed rows (`game_id`/`official_id` or CDN
  `gameId`/`officialId`) into per-game sets; null/zero means "no official credited", while
  fractional/negative/non-numeric IDs are quarantined and counted, never attributed.
- `reconcile_after_game`: postgame-only comparison of a frozen lookup against the observed
  set (`match`/`crew_mismatch`/`missing_assignment`/`missing_observed`); a missing
  assignment is reported, never backfilled from observed IDs.
- `coverage_report` and `receipt_manifest`: deterministic era×lead coverage counts and a
  content-digested receipt (`official-assignments-issue-563-v1`) over assignment records only.

Tests (`tests/test_official_assignments.py`, 13 cases) demonstrate, on permitted fixtures:
a visible assignment, a revision superseding only once published **and** captured, a
substitution replacing a member, an alternate staying out of the crew, unresolved identity,
incomplete and missing crews (including a published-but-uncaptured crew that must not
leak), observed-set rejection at the lookup boundary, postgame reconciliation, and
coverage counts that move with the lead clock across two season eras.

## 5. Maintainer-run capture plan (only if the §2 audit passes)

1. **Audit first.** Record answers to every §2 row from the live page and its terms. If the
   page is current-slate-only, name-only without a roster crosswalk, or timestamp-free,
   stop: the falsification branch applies and officials remain retrospective diagnostics.
   A timestamp-free (date-only) source additionally needs a new explicit known-time basis
   approved in the contract before any record is built — capture time must not be relabelled
   as publication time.
2. **Manual pilot, no collector installation.** For at least 14 days, save the raw page
   bytes manually at fixed clocks (the existing pregame job's 16:00Z/21:30Z pattern is a
   reasonable cadence to copy), recording `observed_utc`, byte SHA-256 and the publication
   timestamp exactly as displayed, with a new immutable receipt per capture (never overwrite;
   a substitution day must produce revision 2, not edit revision 1).
3. **Measure before promoting.** Build `AssignmentRecord`s through the module; report with
   `coverage_report` the tip-lead distribution of first visibility, plus unresolved-identity
   rate, substitution/alternate frequency and revision frequency. Agree promotion thresholds
   (e.g. required assigned share at the forecast origin) *before* inspecting pilot outcomes.
4. **Automate only after rights + pilot pass**, writing to the existing local-capture object
   store format (per-run manifest with URL, SHA-256, observed time), and pin the resulting
   receipt digest in downstream forecast manifests. Paid access is not part of this plan.

## 6. Limitations

- Assignment-source rights, retention, timestamps and stable IDs are **unverified**; this
  issue intentionally collected nothing new and the maintainer owns that check.
- Observed-ID identity is unresolved for every official: no pinned name crosswalk exists,
  and the >10M anomaly flag (`11629177`, `196295108`, `1967000xx`) explains nothing by itself.
- Whether the Dec 11 four-ID games reflect in-game replacement or feed-ID correction — and
  whether any of their `1967000xx` officials was the genuine pregame assignee — cannot be
  determined from pinned data; both readings forbid inferring the pregame crew from events.
- Bentes/CDN agreement is shared upstream lineage (both derive from the CDN feed), so the
  2025–26 set comparison verifies archiving, not external truth. Two regular games differ
  by one credited event between the two pinned copies.
- Pregame coverage by tip-lead clock is unmeasured until the pilot supplies tip clocks and
  publication timestamps; pinned schedules have dates only.
