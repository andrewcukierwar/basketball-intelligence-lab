# Direct NBA capture: feasibility and source crosswalk

**Issue:** [#214](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/214), tracked by #212. **Date:** 2026-11-29. **Evidence class:** Original engineering and Experimental. Each claim below is labelled **Documented** (a published source says it), **Inferred** (our reasoning from evidence) or **Experimental** (measured here on exposed data).

**Scope.** Can direct NBA feeds replace the `shufinskiy/nba_data` release cadence for V3 qualification under [ADR-0047](../DECISIONS.md#adr-0047--staged-qualification-of-in-season-v2-free-sources-by-season-type), and later for daily refresh (#167)? This document changes no protocol. The frozen [revision-4 protocol](v3-event-path-protocol-r4.md) and its Stage R are unchanged. The proposed alternative is a separate draft: [direct-capture qualification proposal](direct-capture-qualification-proposal.md) (DRAFT, NOT REGISTERED).

**Exposure.** No 2026–27 event, liveData, shot, box or corroboration value was read. For 2026–27 we read only HTTP status codes, response headers and GitHub release and workflow metadata. Every value comparison used the exposed 2025–26 season.

## Verdict

**Agent-driven direct capture: unavailable. An archive-independent qualification route: unavailable under the frozen adapter and unchanged limits. It is pending maintainer decisions on rights, robots and a liveData source.** Following #214's falsification clause, the existing Stage R is retained.

1. **NBA's crawler policy restricts Anthropic agents (Documented).**
   - `www.nba.com/robots.txt` has `Disallow: /` for the `anthropic-ai`, `ClaudeBot` and `Claude-Web` user agents.
     - Only a few team `/game/*` paths are allowed.
     - Captured on 2026-11-29 by a parallel audit, SHA-256 `d1520cdf…40dd67`, lines 187, 315 and 347.
   - `cdn.nba.com/robots.txt` returned HTTP 403.
   - `stats.nba.com/robots.txt` returned HTTP 404 to this agent, so its policy is unverified.
   - **Consequence.** We treat this as an access restriction. An agent must not capture from NBA hosts, whatever client it uses. Any direct route needs an explicit maintainer decision, such as maintainer-operated non-agent capture or a permitted mirror.
2. **liveData has no available route (Experimental, Documented).**
   - **Here.** `cdn.nba.com` returned HTTP 403 (Akamai "Access Denied") to an honest, non-browser client. That included the static schedule and robots.txt.
   - **Earlier.** The 2026-11-23 audit also got four 403s ([source validation](nba-source-validation.md)).
   - **Bill Mill's pipeline.** Its documentation says the CDN's live play-by-play is blocked by Akamai, even for a browser.
   - **No mirror.** We know of no mirror of the native liveData bytes. Bentes publishes processed tables derived from the CDN feed, and it is also corroboration source C2.
3. **The adapter does not reach the R2 floor without liveData (Experimental, from the revision-4 development record).**
   - For games without liveData, the `v3-native-1` fallback plus rule D3 accepted 1,141 games in 2023–24 and 1,130 in 2024–25 ([protocol §2](v3-event-path-protocol-r4.md#2-development-evidence-exposed-seasons); [V3-native slots](v3-native-slots-development.md)).
   - That is about 86–87% of each season's regular-season and playoff games (1,141 of 1,312 and 1,130 of 1,314), against R2's 97% (Inferred arithmetic). V3-native alone covers about 84% of the regular season.
   - **So a V3 + box route without liveData would fail R2** under the frozen adapter and unchanged limits.
4. **What does work: the crosswalk is exact for V3 and box (Experimental).**
   - Native `playbyplayv3` and `boxscoretraditionalv3` responses came from Bill Mill's raw per-game bundles. We converted them to archive form.
   - On three exposed 2025–26 games they reproduce the pinned Shufinskiy V3 rows exactly as text: 1,608 of 1,608 rows on each side, all 24 columns. The ordered row lists are identical too.
   - They also reproduce Bill Mill's player logs: 61 of 61 appearances. Minutes agree to within 0.5 s.
   - **The content is equivalent, but the frozen build cannot read it yet (Inferred, unverified end to end).**
     - `build_pilot` and `check_build` always call `pilot_sources.load_snapshot` and `pinned_season` ([§2.1](#21-the-frozen-build-path)).
     - So archive-form files from a direct route need either a change to frozen `pilot_sources.py`, or a separately registered, non-frozen build entry point.
     - Access is still the first blocker.
   - **A correction to the first draft.** It reported "1,530 of 1,530". The comparison was keyed on `(gameId, actionNumber)`. V3 reuses `actionNumber` for paired actions, such as a turnover and its steal: 78 keys cover 156 rows. So later rows overwrote earlier ones. The comparison is now keyed on `actionId`, and the figure above is the re-run.

## 1. Endpoints, terms, timing, limits, connectivity and cost

### 1.1 What the v3r4 build reads, and from where

**Only three inputs depend on the Shufinskiy archive:**
- `nbastatsv3`, which is V3 play-by-play;
- `cdnnba`, which is liveData play-by-play;
- `shotdetail`, which is shot chart detail.

The other inputs already come from other publishers, as the protocol pins them. The box logs and the corroboration files come from Bill Mill and Bentes (protocol §3.1). Replacing the archive therefore means replacing those three feeds (Documented in `pilot_sources.season_sources`).

### 1.2 Endpoints

The NBA publishes no API documentation for `stats.nba.com/stats/*` or `cdn.nba.com/static/json/*`. They are known from community clients ([`nba_api` v1.12.0](https://github.com/swar/nba_api/tree/v1.12.0), [pbpstats live loader](https://pbpstats.readthedocs.io/en/v1.2.2/_modules/pbpstats/data_loader/live/pbp_loader.html)), so they are undocumented and can change without notice (Inferred).

### 1.3 Terms (Documented, [NBA.com Terms of Use](https://www.nba.com/termsofuse), retrieved 2026-11-29)

Section 9 covers NBA Statistics:
- It allows use for legitimate news reporting or **private, non-commercial purposes**, with prominent attribution to NBA.com.
- It excludes use with a product or service that presents a live, near-live or archived play-by-play account.
- It excludes use with a website, product or service that features "a database … of comprehensive, regularly updated statistics", unless the NBA gives express prior consent.

Section 1 allows downloading displayed material to a single computer for personal, non-commercial use.

**Inferred.**
- A private, local research database is not obviously a "website, product or service". Even so, a daily-refreshed comprehensive store is closer to that exclusion than the pinned snapshots used today.
- The posture is the same as the project's existing private, non-commercial ledger ([data sources](../data-sources.md)).
- Wider use needs its own permission record.

### 1.4 Availability and finality

**Archive cadence (Documented, from GitHub commit metadata).**
- 2025–26 in-season commits were 2026-01-31, 02-25, 03-19, 04-25 (full regular season), 05-10 (partial playoffs) and 07-17 (full playoffs). The gaps were about 3 to 5 weeks.
- The first 2025–26 batch was 2025-11-13 (protocol §3.1).
- As of 2026-11-29 there is no 2026–27 NBA commit. The latest is `46488f0f` of 2026-11-06, which is WNBA only.

**liveData edit window (Experimental, exposed 2025–26, `cdnnba_2025` at `46488f0f`).**
- For each game we took the latest `edited` timestamp minus the latest `timeActual`, which is the last action.

  | Season type | Games | Median | p90 | Max | Games over 1 h | Games over 6 h |
  | --- | ---: | ---: | ---: | ---: | ---: | ---: |
  | Regular season | 1,230 | 0.17 h | 1.48 h | 2.04 h | 292 | 0 |
  | Playoffs (with liveData) | 60 | 0.07 h | 0.80 h | 1.79 h | 4 | 0 |

- The archive captured these games weeks after they ended, so every liveData edit made by then is visible. In this archive, edits stopped within about 2 hours of the final action (Inferred).
- **This is a lower bound, not a correction window.** It covers only liveData `edited` stamps. Corrections can reach the stats.nba.com feeds without one, and can come later.

**V3.** It carries no edit timestamps.
- Bill Mill fetched game `0022501200` on its game day, 2026-04-12 at 23:20 UTC. Its V3 rows equal the archive's later capture (Experimental, one game).
- **Bill Mill's refetch (Documented).** Bill Mill refetches the last two days' play-by-play on its two full daily runs, citing NBA corrections ([Bill Mill v2 notes](https://github.com/llimllib/nba_data/blob/1b057462bcbe/docs/v2.md)). That is a refetch policy. It does not document how late NBA corrections arrive.
- **Not measured.** No V3, box or stats correction window has been measured. Any two-day window below is an Inferred working assumption.

**Box logs (Documented by Bill Mill).** stats.nba.com team game logs list a game 2 to 4.5 hours after it ends. Over 2026-11-10 to 11-13, the last game of a night was in by 08:43 to 10:13 UTC.

### 1.5 Rate limits and connectivity

**This Mac Mini (Experimental, 2026-11-29).**
- No HTTP proxy is configured, so requests leave directly.
- **The client was honest and did not impersonate a browser.** It sent three headers only:
  - `User-Agent: bil-research-feasibility/0.1 (private noncommercial research; python-urllib)`;
  - `Accept: application/json, text/plain, */*`;
  - `Accept-Encoding: gzip`.
- Requests were spaced 2 s apart.

  | Host | Result |
  | --- | --- |
  | `stats.nba.com/stats/{playbyplayv3, boxscoretraditionalv3, shotchartdetail}` | Read timeout at 30 s, 3 of 3. This is consistent with stats.nba.com stalling non-browser clients (Inferred). |
  | `cdn.nba.com/static/json/{liveData/playbyplay, liveData/boxscore, staticData/scheduleLeagueV2}` and `/robots.txt` | HTTP 403 Akamai "Access Denied", 4 of 4 |
  | `www.nba.com/termsofuse` | HTTP 200 |

**Bill Mill's operation (Documented).**
- nba.com blocks cloud IPs such as Azure and GitHub Actions. Bill Mill routes stats.nba.com through a Tailscale exit node.
- It uses `nba_api`, whose default request headers mimic a browser (Inferred from the client).
- **So its bytes reach stats.nba.com by routing around nba.com's cloud-IP block, with browser-like headers.** That bears on whether it is a "permitted mirror" (approval item 3).
- stats.nba.com throttles after about 600 requests, so it fetches one game at a time, 2 s apart, and pauses 5, 10 and then 20 minutes when throttled.

**Not tested, by design.**
- Browser-like headers, browser automation and any HTML game page.
- Using them to get around a block would be escalation. The robots policy now rules out agent capture whatever the headers.

### 1.6 Resource cost (Inferred estimates)

| Item | Estimate |
| --- | --- |
| Requests | About 15 games a night at 5 requests per game (V3, box, liveData play-by-play, liveData box, shots) is about 75 requests. Refetching two days, the assumed correction window, makes about 225 a day, below the documented throttle of about 600. |
| Storage | Native V3 is 243–301 KB of JSON per game (Experimental, three games). The box is about 20 KB. The archive's liveData file is about 2.2× its V3 file. A season of raw JSON is about 1 GB uncompressed, and about 30 MB as xz, the archive's own ratio. |
| Compute | The existing `pilot build` per batch. This is negligible for the Mac Mini, as the full-season development builds were in #191. |

## 2. Source crosswalk and rehearsal

`scripts/direct_capture_crosswalk.py` converts native responses to the CSV-row form of the pinned archives and compares them field by field. It makes no network request. `tests/test_direct_capture_crosswalk.py` covers it with synthetic fixtures.

| Build input (consumer) | Archive file | Direct endpoint (native path) | Fields consumed | Transform | Rehearsal result |
| --- | --- | --- | --- | --- | --- |
| V3 actions (`pilot_v3_events.V3_FIELDS`, `pilot_inputs.v3_games`, cohort `gameId`) | `nbastatsv3_{Y}.tar.xz` | `stats.nba.com/stats/playbyplayv3?GameID=` (`game.actions[]`) | 14 adapter fields; also `actionId`, `actionNumber`, `period`, `score*` and `teamId`/`personId` for substitutions | Each value as text. `gameId` drops leading zeros. Column order as the archive. | **Direct: timeout.** Via Bill Mill raw bundle, keyed on `actionId`: **1,608 rows each side, 1,608 identical as exact text, 24 / 24 columns, ordered lists identical**, games `0022500001`, `0022500600` and `0022501200` (Experimental) |
| liveData actions (`LIVE_FIELDS`, `pilot_inputs.cross_feeds`) | `cdnnba_{Y}.tar.xz` | `cdn.nba.com/static/json/liveData/playbyplay/playbyplay_{id}.json` (`game.actions[]`) | 17 adapter fields (secondary players, jump-ball won, lost and recovered, `personIdsFilter`); also `orderNumber`, `scoreHome`/`scoreAway` and period-start substitutions | Lists joined with `", "`, booleans written `TRUE`/`FALSE`, missing keys empty (Inferred from archive values, not verified against native bytes) | **HTTP 403. No mirror.** Unverified. |
| Shots (`pilot_inputs.shot_rows`) | `shotdetail_{Y}.tar.xz` | `stats.nba.com/stats/shotchartdetail` (`resultSets[0]`) | `GAME_ID`, `TEAM_ID`, `GAME_EVENT_ID`, `LOC_X`, `LOC_Y`, `SHOT_DISTANCE` | Result-set rows unchanged | **Direct: timeout.** V3 as a substitute, below. |
| Team box (`pilot_inputs.box_scores`) | Bill Mill `team_game_logs` (already outside the archive) | `teamgamelogs` (league-wide); `boxscoretraditionalv3` lacks `game_date` | `game_id`, `game_date`, `team_id`, `opp_team_id`, `home`, `pts` | n/a | Unchanged: Stage R already uses Bill Mill |
| Player box | Bill Mill `player_game_logs` | `boxscoretraditionalv3` (`players[].statistics`) | `player_id`, `team_id`, `min`, `plus_minus`, `ftm`, `fta` | `MM:SS` to decimal minutes | Via Bill Mill bundle: **61 / 61 appearances**, all fields equal, at most 0.5 s minutes gap |
| Denominator (`scripts/v3_r4_cohort.py`) | Box-log `game_id`, `game_date` | `cdn.nba.com/static/json/staticData/scheduleLeagueV2.json` | game ID, date, status | n/a | **HTTP 403.** Box logs remain the denominator. |
| Corroboration C1 and C2 | Bill Mill `game_rotations`, Bentes `pbp` | n/a | as protocol §4 | n/a | Unchanged; latency in §4 |

**V3 as a substitute for shot detail (Experimental, full 2025–26 regular season).**
- **Coverage.** 219,158 shot rows match V3 field goals on game and event. Neither side repeats a key. Three rows are unmatched: one V3-only, in one game, and two shot-only, in two games.
- **Coordinates.** V3 `xLegacy`/`yLegacy` differ from `LOC_X`/`LOC_Y` on 9 and 10 rows.
- **Distance.** V3 `shotDistance` differs from `SHOT_DISTANCE` on 115,572 rows. `SHOT_DISTANCE` equals the whole feet of the legacy coordinates (`isqrt(x²+y²)//10`) on all 219,158 matched rows.
- **Conclusion.** Deriving the shot input from V3 is close but not exact. It would be a new input mapping that needs its own development evidence and registration.

**Missing source fields under available routes.**
- **liveData.** All 17 `LIVE_FIELDS`, plus `orderNumber` and the period-start substitutions.
- **Shots.** The native `shotchartdetail` result set.
- **Schedule.** `game_date` from the box endpoint; the league-wide game logs supply it.

**Access failures, exactly.** As in §1.5, with the request log in §5.

### 2.1 The frozen build path

Converted files are equal in content, but the frozen build does not accept them as is (Inferred from the code; not exercised end to end).
- **Where the check happens.** `pilot.build_pilot` always calls `pilot_sources.load_snapshot`, and `pilot_check.check_build` calls `pinned_season`.
  - `load_snapshot` requires every artifact to match a pinned `Source`, including its URI, publisher (`shufinskiy` for the archives), revision and digest.
  - `pinned_season` admits a V3-only season only if it is in `CONDITIONAL_YEARS`, which is `(2025,)` today. Stage R's pin commit adds 2026 for Shufinskiy archive pins.
- **So a direct route needs one of two code paths:**
  - **(a) A change to frozen `pilot_sources.py`.** New `Source` records with a direct-route publisher and URI. Before Stage R's run 9 this is a deviation from the frozen r4 protocol. Afterwards it is a new registration-level change.
  - **(b) A separately registered, non-frozen entry point.** A new snapshot module plus a copy of the build and check entry points that call the same frozen rebuild functions. Before use, it must reproduce the frozen build's outputs byte for byte on exposed seasons.
- **Either way.** It is registration-level code, reviewed before any 2026–27 read. The draft proposal assumes (b).

### 2.2 Lineage and independence (Inferred)

**The mirror route.**
- Bill Mill's `pipeline/rotations.py` builds `game_rotations`, corroboration source C1, from the same raw `playbyplayv3` + `boxscoretraditionalv3` bundles it publishes.
- The Bill Mill box logs, which are the denominator, come from the same publisher's `teamgamelogs` and `playergamelogs` requests.
- **If V3 and box come from the Bill Mill mirror,** then V3, box, denominator and C1 all come from one pipeline. C1 would then check a separate implementation over the identical bytes.

**CDN-captured liveData.** It would share its upstream with C2. Bentes's 2025–26+ columns derive from the CDN feed.

**What both routes stay.** ADR-0044 T2 (separate implementations, shared lineage), with weaker independence than Stage R, where the V3 bytes come from Shufinskiy.

## 3. Alternative registration (proposal only)

See the [draft proposal](direct-capture-qualification-proposal.md). In summary:

- **Frozen elements.** The `v3r4` adapter, R1–R8, the verdict script and the corroboration sources are all unchanged.
- **Gate 0.** The proposal cannot start until the maintainer approves a rights- and robots-compliant byte route for V3, liveData and shots.
- **Cohort options.** A direct-route cohort that is both archive-independent and disjoint from the frozen Stage R does not exist (Inferred).
  - Stage R's cohort is every 2026–27 regular-season game up to the first qualifying archive's cutoff, and that cutoff is not yet known.
  - Any games read before then may later fall inside Stage R's cohort.
  - The draft therefore gives two options:
    - **Option E** (recommended): disjoint by construction, on the games after Stage R's cutoff. It waits for Stage R's run 9, so it removes archive dependence for daily refresh rather than for first qualification.
    - **Option I**: archive-independent, but **an explicit deviation from frozen r4 §3.3**, which bars reading any other field of any 2026–27 file before Stage R's run 2. It would need maintainer approval as a deviation, reported with Stage R's result.

## 4. Corroboration latency and admission semantics

**Bill Mill (C1, box logs).**
- **Polling (Documented).** `update.yml` polls every 30 minutes from 19:05 to 11:35 UTC. It runs in full, refetching the last two days' play-by-play, at 12:43 and 16:43 UTC.
- **Observed 2026-11-29.**
  - The 10 latest runs, from 10:05 to 20:35 UTC, all succeeded.
  - The 2027 `game_rotations`, `team_game_logs` and `game_events` partitions all had `Last-Modified` 16:45:21 UTC, matching the 16:43 full run.
- **Inferred from Bill Mill's documentation, not measured.** A game on Eastern date D is published by about 08:45–10:15 UTC on D+1. Bill Mill refetches its play-by-play on the full runs of D+1 and D+2.
  - So Bill Mill's last refetch of D's games is probably the D+2 16:43 UTC run.
    - It is *assumed*, not shown, that NBA corrections have landed by then.
    - A correction that arrives later would reach BIL's 48-hour finality capture but not C1, and would show up as a C1 disagreement.
  - No correction window for V3, box or stats has been measured (§1.4).

**Bentes (C2).**
- **Cadence (Documented).** The README says the current season is updated once a day.
- **Observed.** All three 2027 assets were last replaced at 14:08 UTC on 2026-11-29. For each, `created_at` equals `updated_at`, so the assets are replaced in place and there is no version history.
- **Not measured.** Whether, and how soon, an update includes the previous night's games. Measuring it would mean reading 2026–27 values.
- **Inferred.** D's games appear at about 14:10 UTC on D+1 at the earliest, and conservatively on D+2.

**Proposed semantics (for approval; nothing is adopted).** The frozen §6 already forbids admitting a batch before C1 and C2 cover it.
- **`provisional`** (from D+1).
  - **Requirements.** The batch has a preliminary capture, made before the 48-hour finality capture of [proposal §3](direct-capture-qualification-proposal.md#3-sources-and-pins). It is pinned, and passes R1, R2, R3 and R4 plus box reconciliation.
    - R8 cannot apply yet: T2 needs C1 and C2, so every provisional game is at most T3.
  - **Status.** It is **not admitted**: it stays outside the conditional pipeline.
  - **Permitted uses.** Counts and statuses only: games captured, gates passed or failed, freshness. No view of any 2026–27 event, possession, lineup or row value.
  - **Never read by** #44, #167 outcomes or any model registration.
- **`qualified_daily`** (earliest on D+3, typically about 14:10–17:00 UTC).
  - **Requirements.**
    - **The finality capture.** Every game in the batch has its finality capture, the last one made at least 48 hours after the game's last action ([proposal §3](direct-capture-qualification-proposal.md#3-sources-and-pins)). The batch is built from those captures.
    - **The gates.** The batch passes every §6 batch gate, including C1, C2 and R8.
    - **The corroboration versions.**
      - The Bill Mill (C1) version comes from a full run (12:43 or 16:43 UTC) that started after the batch's latest finality capture. This guarantees that C1 postdates the capture. It does not guarantee that the run refetched D's games, since its two-day window may already have passed.
      - The Bentes (C2) version was updated after that capture. That also satisfies protocol §3.1's at-least-one-day rule.
  - **Status.** It is admitted at `conditional_t2`.
  - **Later corrections.** Suppose a later capture changes the bytes of an admitted game.
    - The game is quarantined and withdrawn from admission pending a reviewed report, as in r4 §6 suspension.
    - The new bytes are recorded as a new revision from their capture time (ADR-0040, ADR-0041).
    - The game is readmitted only after it is rebuilt and passes every batch gate again.
- **Expected latency (Inferred).**
  - **At least 48 hours** from a game's last action to its qualified admission, by construction.
  - **The timeline for a night's batch:**
    - the night's latest game ends at about 05:00–06:00 UTC on D+1, so its finality capture falls at about 05:00–06:00 UTC on D+3;
    - the next Bill Mill full run is at 12:43 UTC on D+3, with another at 16:43 UTC;
    - Bentes's observed daily update is at about 14:08 UTC.
  - **So the batch is admitted on D+3**, at about 14:10–17:00 UTC at the observed update times.
    - That is about 57–60 hours after the night's latest game ends, and longer for its earlier games: about 60–63 hours for a typical 7 p.m. Eastern game.
    - The 48-hour floor is reached only if the corroborating sources update soon after the finality capture.
    - At 06:00 UTC on D+3, the earliest a finality capture can land, no Bill Mill full run has followed it yet.
  - **#167's 24-hour target.** Only `provisional` status, which is never admitted, meets it.
- **Measuring it (needs approval).** A metadata-only monitor: Bentes release `updated_at`, Bill Mill `HEAD Last-Modified` and workflow run times. It could run hourly for 14 days, with no values read. It is recurring collection, so it needs approval.

## 5. Requests made and data written

**NBA hosts: 9 requests, all made before the lead's robots instruction except the cdn robots.txt check it permitted. No further NBA requests were made.**

| ID | Request | Season or scope | Result |
| --- | --- | --- | --- |
| n01 | GET `www.nba.com/termsofuse` | n/a | 200, 430,380 bytes |
| n02 | GET `stats.nba.com/robots.txt` | n/a | 404 |
| n03 | GET `cdn.nba.com/.../scheduleLeagueV2.json` | current schedule (would have kept game ID, date and status only) | 403 |
| n04, n05 | GET liveData play-by-play and box for `0022500001` | 2025–26 (exposed) | 403, 403 |
| n06–n08 | GET stats `playbyplayv3`, `boxscoretraditionalv3`, `shotchartdetail` for `0022500001` | 2025–26 (exposed) | timeout at 30 s, 3 of 3 |
| n09 | GET `cdn.nba.com/robots.txt` (after the instruction, permitted once) | n/a | 403 |

**Robots timing (N11).**
- n01, to `www.nba.com`, was made at 21:06:23 UTC.
- That was about 3 minutes after the parallel audit had saved `www.nba.com/robots.txt` locally (file modified 16:03 local time, 21:03 UTC). That file disallows Anthropic agents.
- This agent did not check robots.txt before its first request. **Future agents must check a host's robots policy before their first request to it.**

**Logging limits (N9).**
- `request-log.jsonl` records each request's URL, method, start time, status, byte counts, body SHA-256 and selected *response* headers.
- It does not record the request headers. They were fixed in the probe client: the three headers of §1.5.
- The `gh` GitHub API calls were not logged. The count below is reconstructed from the session.

**Other hosts.**
- **`basketball-data.billmill.org`: 7 requests.**
  - `metadata.json`. Only dataset names and update times were read; it lists EPM datasets, which were not read.
  - Three `HEAD` requests on season-2027 partitions, for headers only.
  - Three raw bundles for the exposed 2025–26 games above.
- **`api.github.com` (through `gh`): about 19 metadata and documentation calls.**
  - Commit lists, release asset metadata, workflow definitions and runs.
  - Bill Mill's `pipeline/rotations.py`, `pipeline/stats.py` and `docs/v2.md`.
  - The Bentes README, and the Shufinskiy tree and build script.

**Data written.** Only `data/raw/direct-capture-rehearsal-2026-11-29/` in the main checkout, which is gitignored:
- the request log;
- the saved response bodies: the terms page, robots and error bodies, Bill Mill metadata and three bundles;
- the rehearsal reports, from the first run and the corrected re-run (`*-r2.json`), which was made offline after review.

Nothing under `data/` is committed.

## Proposed decision (not adopted)

This would be recorded in `docs/DECISIONS.md` only after the maintainer approves. It is kept here to avoid an ADR number collision with parallel work. **An agent does not capture from NBA hosts.**
- **Allowed routes.** Direct NBA bytes enter BIL only through a maintainer-approved, rights- and robots-compliant route: maintainer-operated non-agent capture, or a permitted mirror.
- **Input form.** The bytes are converted by a frozen crosswalk into the existing archive-form inputs. They are read through a separately registered snapshot and build entry point (§2.1).
- **Qualification.** Any direct route qualifies through a separately registered stage, with unchanged R1–R8.
- **Stage R.** ADR-0047 Stage R is unchanged and keeps precedence for the games in its cohort.

## Approval requested before #219 can run

1. **Rights and robots.**
   - **The question.** Is any direct capture from NBA hosts permitted, given the robots.txt disallow for Anthropic agents and the Terms §9(vii) database clause?
   - **If so, by whom.** For example, a maintainer-operated, non-agent process.
   - **Request headers.** Are `nba_api`'s browser-like default headers acceptable for such a process? Agents will not test them.
2. **liveData source.** No route is available. Choose one:
   - **(a)** Maintainer-operated capture, if Akamai permits it from the maintainer's environment (unverified).
   - **(b)** Keep waiting for the archive, under Stage R as frozen.
   - **(c)** Commission a new adapter revision that does not need liveData. It would be developed on exposed 2023–26 and must show at least 97% before any registration; it is now about 86–87%.
3. **Mirror.** Approve or reject Bill Mill raw bundles as a byte source for V3 and box.
   - **How the bytes are obtained.** Bill Mill's pipeline gets them by routing stats.nba.com requests around nba.com's cloud-IP block, through a Tailscale exit node, with `nba_api`'s browser-like headers (§1.5). The maintainer should weigh that in deciding whether this is a "permitted mirror".
   - **Rights.** Otherwise the posture matches the Bill Mill box logs already pinned.
   - **Lineage.** V3, box, denominator and C1 would all come from one publisher pipeline (§2.2).
4. **Cohort.**
   - **Option E:** disjoint, after Stage R's cutoff, and waiting for Stage R's run 9.
   - **Option I:** archive-independent, and an explicit deviation from frozen r4 §3.3, approved as such and reported with Stage R's result.
   - **Or:** drop Option I.
5. **Shot input.** Require native `shotchartdetail`, or commission development of a registered V3-derived shot mapping.
6. **Recurring collection.**
   - The metadata-only latency monitor of §4.
   - Separately, any capture schedule.
7. **Admission semantics.** `provisional` versus `qualified_daily`, as in §4.
8. **Sequencing and the build path.**
   - #219 must not edit Stage R's frozen files (`pilot_sources.py` and the rest) until Stage R's run 9 is complete.
   - Until then it adds new modules only: the non-frozen snapshot and build entry point of §2.1 (b), whose registration and equivalence test it must also cover.
