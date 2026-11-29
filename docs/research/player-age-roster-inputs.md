# Player age, roster and transaction inputs (#217)

**Evidence class:** Original engineering, Experimental. The adapter is `bil.data.player_identity`. It supplies two **separate** artifacts: a birthdate ledger (age work such as #222 can start now) and a roster-event feed for the #170 `roster_at` contract. Neither is a point-in-time roster census. No source audited here provides one.

> **Rights and robots warning (read first).** The captured `www.nba.com/robots.txt` gives `Disallow: /` to `User-agent: anthropic-ai`, `ClaudeBot` and `Claude-Web`. The `stats.nba.com` policy is **unverified**: its `robots.txt` request returned a 301 (not followed). The coordinator reports a second check that returned a 404; this run did not make it. This run made **one request to the stats.nba.com player-movement feed before that was known**. No further requests will be made to any NBA host. **The proposed recurring movement-feed capture cannot be run by an agent** until the maintainer makes an explicit rights/robots decision, for example a capture the maintainer runs personally without an agent, or a permitted mirror. The age artifact's reliance on the GitHub-hosted SportsDataverse roster releases is a **separate question** from this one. Those downloads came from `github.com`/`api.github.com`, not an NBA host, but their data are NBA.com statistics whose redistribution rights are unverified (see the ledger caution in [data-sources.md](../data-sources.md)).

## Source audit

| Source | Provides | Verdict |
| --- | --- | --- |
| SportsDataverse `nba_stats_rosters` release (NBA Stats team rosters, annual files, ending-year names) | `player_id` (NBA ID), display name, `birth_date` (`MMM DD, YYYY`), one team row per player per season | **Age: use.** 2,408 players, 26 files (2001–02 to 2026–27), zero conflicting birthdates between any two files, zero unidentified or unparsable rows. **Membership: reject.** Files are end-of-season or latest-refresh lists with one team per player (a traded player appears once; 11,827 rows), no dates, and the 2026–27 file is overwritten daily (listing `updated_at` 2026-11-29T16:02Z). |
| NBA official player movement, `stats.nba.com/js/data/playermovement/NBA_Player_Movement.json` | 10,154 rows from 2015-07-01 to 2026-11-27: Signing, Waive, Trade, ContractConverted, AwardOnWaivers; `PLAYER_ID`, `TEAM_ID`, date, description, trade origin team (`Additional_Sort`) | **Transactions: use with limits.** Official NBA IDs. Date only (all `T00:00:00`), no publication time, no revision history, current state only. 520 rows have no `PLAYER_ID` (picks, cash). |
| NBA live roster endpoints, `commonplayerinfo`, `commonallplayers` | Birthdates one player at a time, or current rosters | **Not fetched.** Per-player birthdate capture would need hundreds of requests, and a current roster is not as-of. Left as the documented route for gaps (see Gaps). The `stats.nba.com/robots.txt` request returned a redirect that was not followed, so that host's crawler policy is unverified. |

### Terms and permitted use

Both sources are NBA.com statistics. The [NBA terms](https://www.nba.com/termsofuse) permit private noncommercial use with NBA.com attribution, as recorded in [data-sources.md](../data-sources.md). Rows stay under `data/`, and the repository holds only aggregate counts. `www.nba.com/robots.txt` was captured (receipt below) and disallows only `/api/*`, `/search`, media and team-node paths for `*`. The movement file is a static JSON asset of the NBA stats site and was fetched once with a descriptive user agent, before the AI-crawler disallow rules above were noticed. The fetch returned 200 and no access control was bypassed, but the request should be treated as having been made without a rights decision.

### Identity, time and revision checks

- **Stable IDs.** Roster and movement files both key on the NBA `player_id`. Every player ID with a movement row that survived parsing had a numeric positive identity. The 520 rows without a player are all `Trade` rows with `PLAYER_ID` exactly 0 (picks or cash); only that audited form is quarantined as `no_player_id`. Any other `PLAYER_ID` that is not a positive whole number (null, string, negative, fractional or boolean) makes `parse_movement` raise `IdentityError`, so a type change in the feed cannot silently empty the event set. Team IDs are the 16-digit NBA team IDs that the box logs already use, rendered as strings to match `Member.team_id`.
- **Birthdates.** The 10 previously captured files (2026-11-24) and the 16 new files agree on every shared player. A date that disagrees between files, or an unparsable or implausible (outside 1950–2010) date next to a valid one, marks the player `conflict`; a player with no valid date is `missing`. Age lookup raises `IdentityError` for both. This run found no conflicts and no missing values.
- **Effective versus known time.** A movement is effective at the next Eastern midnight after its calendar date because the feed has no clock. A same-day origin therefore never sees it, which costs some same-day coverage. The effective-time rule cannot leak a movement dated the same day; it does nothing about a row that the source back-dated after the fact. Known time is the capture time (`capture_bound`). A historical origin precedes it, so `roster_at` ignores every event from the strict feed, as intended. `basis="official_date"` stamps known time equal to effective time. It is the ADR-0040 retrospective rule. It assumes every row was published on its official date: a back-dated row or a later correction would leak into a historical origin and cannot be detected from a single snapshot. Use it for retrospective replay only, labelled as such, never as confirmatory evidence.
- **Revisions.** Neither source publishes revisions. The movement file is one snapshot. Receipts are keyed by SHA-256, so a later capture that differs is a new immutable version. Revision detection starts with the second capture.
- **Trades.** One row per player received, naming the receiving team, with the origin team in `Additional_Sort`. Self-trades are quarantined. Departure from the origin team is not emitted as a separate event: the arrival replaces membership under `roster_at`.
- **Rookies.** Draft picks appear as `Signing` ("Rookie Scale Contract" flag). Their first roster-file season carries the birthdate. A rookie with a movement row but no roster-file identity has no report name and is quarantined (`report_name_unverified`).
- **Missingness.** 305 movement rows lack a provable injury-report name, because the display name does not split into `First Last [Jr.|II|...]` (compound or multi-word surnames and similar). Unverified arrivals are never guessed. They are quarantined **and** emitted as blocking events (`report_name=None`), so `roster_at` raises for any origin at or after their effective time instead of returning a stale roster. Callers must treat that as "roster unavailable" for the origin. `blocked_players(build, origin, snapshot_effective_at)` lists the affected players; passing the snapshot's effective time ignores blocks the snapshot already supersedes, and omitting it over-blocks conservatively. Removing a blocked player from the events alone is **not** safe: they must also be removed from the snapshot and treated as unknown in the result, or the stale-roster problem returns. Any other defective row that names a player (no team ID, unexpected clock time, unparsable date, unknown transaction type, trade with self, missing audited columns) makes `parse_movement` raise `IdentityError`, so schema drift fails closed. The current feed has none. `Trade` rows with `PLAYER_ID` 0 (520) cannot be attached to anyone, so they stay only in quarantine: if one of them was a real roster change for a named player, `roster_at` has no way to know. That limitation is accepted and counted. 100 rows belong to a player with opposing outcomes on one day (for example sign then waive) and are quarantined as `same_day_conflict` and both outcomes are emitted as blocking events, so `roster_at` raises on ambiguity. The injury-report parser can emit spellings such as `Caldwell- Pope`. Matching those is a #170 name-matching concern, not solved here.
- **Contract kinds.** `flags` records `two_way`, `ten_day`, `exhibit` and `rookie_scale` from the description. Two-way and Exhibit 10 players do not fill a standard roster slot. Consumers must decide whether to count them.

### Cross-check against box logs (audit only, never an input)

Box logs were used only to measure the artifacts, never to build them.

- **Age coverage by season, minutes weighted:** 98.9% to 99.8% for every season 2001–02 to 2025–26. Player-weighted coverage is 76.9% to 98.1%. The missing players are short-stint players absent from the end-of-season lists. Per-season values are in the age manifest.
- **Transactions:** of 5,777 arrivals dated 2015-10-01 or later, 4,926 are followed by a later appearance for the destination team, and 524 have an appearance on the dated day itself (the next-midnight rule is conservative for those). Of 3,427 departures, 452 are followed by a later appearance for the same team, which is expected after re-signings and two-way churn and is **not** evidence of error without per-case review.

## Artifacts

Raw capture (private): `data/raw/player-identity-2026-11-29/` with `manifest.json` (SHA-256 `e520603f540cfa53aead812abb0f2fc94cef70e23f8617db4a403762e4299164`), 26 roster files (10 reused from `data/raw/spm-age-audit/2026-11-24`), the movement JSON, the release listing and `www.nba.com` robots. Every asset records path, SHA-256, size, source URL and `retrieved_at`. Reused files keep their original 2026-11-24 capture time. Other times are upper bounds that are slightly later than the actual fetch. `load_capture` re-verifies bytes against the receipt before every build.

| Artifact | Path | Rows | Manifest SHA-256 |
| --- | --- | --- | --- |
| Age | `data/processed/player-age-v2-2026-11-29/player_age.parquet` | 2,408 players, all `verified` | `a80e0ca8a246…` |
| Roster events | `data/processed/roster-events-v2-2026-11-29/roster_events.parquet` | 9,485 events (405 of them blocking) from 9,495 usable rows | `82c0b1e0fc66…` |
| Quarantine | `data/processed/roster-events-v2-2026-11-29/quarantine.parquet` | 925 rows (520 `no_player_id`, 305 `report_name_unverified`, 100 `same_day_conflict`) | same directory |

- **`player_age`:** `player_id`, `status` (`verified`, `conflict`, `missing`), `birth_date`, `known_at` (earliest receipt that evidenced the date), `first_season`, `last_season`, `source_sha256`. Age is continuous, `(game_date − birth_date) / 365.25` days-in-years (not calendar years), through `age_years`, which refuses missing, conflicting or non-increasing dates. `strict=True` also refuses a birthdate whose receipt post-dates the origin. All receipts are 2026-11-24 or later, so strict mode is unavailable for any earlier origin, and retrospective mode (static fact) is the only usable mode. Label results `retrospective_capture_bound`.
- **`roster_events`:** `player_id`, `effective_at`, `kind`, `destination_team_id` (null for a waiver), `from_team_id`, `report_name`, `available_at`, `available_basis`, `flags`, `row_sha256`, `source_sha256`. A `block` column is empty for clean events and names the quarantine reason for blocking events. Rows convert one to one to `RosterEvent`, with the whole-file digest as the pin. Written with `capture_bound` known times, so a consumer replaying history must call `build_roster_events(..., basis="official_date")` and label the result retrospective.

Rebuild with `uv run python -m bil.data.player_identity CAPTURE AGE_OUT ROSTER_OUT --raw-root data/raw --manifest-sha256 <capture manifest digest>`. The pin covers the manifest, which in turn pins every asset. A time-of-check/time-of-use gap remains for the roster-release parquet files (verified, then read again by path). That is deferred. Outputs must be new directories and are staged then renamed.

## Gaps (explicit)

1. **No as-of roster census.** `RosterSnapshot` needs complete teams effective and known at a time. None of the sources audited has one. The first prospective census must be captured live. Until then, events alone cannot build a roster. Do not infer a census from box appearances: that is the leakage the #170 contract forbids.
2. **Movements before 2015-07-01** are absent. Earlier seasons have ages only.
3. **No historical strict known-at.** Every receipt post-dates the historical origins, so confirmatory age or roster claims need the prospective capture below.
4. **Players missing a birthdate** (about 0.2–1.1% of minutes per season) need a per-player source. Treat them as unknown and report the exclusion, as #222 requires.
5. **305 unverified names and 100 same-day conflicts** are withheld. They are not retried here.
6. **Contract-kind semantics** (two-way, Exhibit 10) are flagged but not resolved.

## Capture cadence and failure handling (proposal, not enabled)

- **Movement feed:** one request per fetch. Fetch at the 09:05 and 22:05 Eastern slots of the existing #55 capture, so known-at is bounded within about 13 hours. Between 22:05 and 09:05 no game starts, so the strict as-of origin (tip minus 30 minutes) never needs those hours.
- **Roster release (birthdates):** one request per week during the season for the current-season file, plus the listing check, to pick up rookies and two-way signings. At most two requests per week.
- **Politeness:** descriptive non-browser user agent, at least 1.5 seconds between requests, no retries within the hour, no parallelism.
- **Immutability:** every capture writes a new timestamped directory with a digest manifest. Nothing is overwritten. A byte-identical response records a receipt and no new version.
- **Failure handling:** non-200, redirect, missing keys, row count falling more than 1% below the previous capture, or any earlier row changing means the capture is quarantined whole and a gap row is appended to a private gap log. A gap is never back-dated, so events inside a gap simply carry a later known-at. Three consecutive failures stop the job and raise a note for the maintainer. Schema drift fails `parse_movement` closed.
- **Coordination with #55:** the existing launchd job (`com.basketball-intelligence-lab.availability`) runs hourly from 09:05 to 22:05 Eastern through 2027-06-30. This proposal reuses its runtime directory convention and gap reporting. It adds a second, independent step in the same job after the injury-report step, so a movement failure cannot fail an injury-report capture. No change to that job or any other scheduler was made here.

## Approval requested

**Precondition:** the rights/robots decision in the warning at the top. The `stats.nba.com` robots policy is unverified, and an agent must not run the movement capture until the maintainer decides. Subject to that, the maintainer is asked to approve (1) recurring private capture of the NBA player-movement feed twice daily and of the SportsDataverse current-season roster file weekly, as above, (2) extending the #55 job with a separate step rather than a new scheduler, and (3) a first prospective roster census capture at the start of the next collection window. Nothing was enabled. Terms: private noncommercial research, NBA.com attribution, no redistribution.

## Network requests made in this run

| Host | Requests | Purpose |
| --- | --- | --- |
| `api.github.com` | 1 | release listing with asset digests |
| `github.com` (release downloads) | 16 | missing roster seasons, 2.0 s apart |
| `stats.nba.com` | 2 | `robots.txt` (301, not followed) and the player-movement JSON (200). One movement-feed request was made before the AI-crawler rules were known. |
| `www.nba.com` | 1 | `robots.txt` |

## Usability gap for #170

A blocking event fails the whole `roster_at` call. Measured on v2 against a roster snapshot taken 7 or 30 days before the origin, about 32% or 68% of in-season origins would raise (the lead's re-review figures; not recomputed here). Possible remedies, not implemented: per-player unknown results in `roster_at`, or a roster census cadence far shorter than 7 days. Until then the roster feed is usable only for origins whose window has no blocking event.

## Falsification

Implementer-proposed thresholds, not maintainer-approved: the age input is rejected for any season whose minutes-weighted birthdate coverage falls below 98%, and the event feed is rejected for a player when it has a same-day conflict or no verified name. Neither artifact may be presented as pregame knowledge for an origin earlier than its receipt without the `retrospective_capture_bound` label.
