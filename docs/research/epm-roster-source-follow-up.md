# Pregame roster and movement coverage follow-up

The December 1 maintainer decision removes additional Bill Mill publisher permission from the research path. See [ADR-0050](../DECISIONS.md#adr-0050--use-the-public-bill-mill-archive-for-bounded-source-research) for the updated scope.

## Daily roster archive

Bill Mill's `llimllib/nba_data` began retaining daily NBA Stats `CommonTeamRoster` responses on November 5, 2026. The raw object contains responses for all 30 teams and a UTC `fetched` timestamp from before the first team request. Each run writes a gzip object after the last response, then publishes it to an object store. A second fetch on the same Eastern date can overwrite the key. The public `rosters_daily` Parquet retains only the date. [Data dictionary](https://github.com/llimllib/nba_data/blob/main/docs/DATA_DICTIONARY.md#rosters_dailyseasonseasondata-parquet) · [Launch issue](https://github.com/llimllib/nba_data/issues/101) · [Fetch implementation](https://github.com/llimllib/nba_data/blob/main/pipeline/stats.py) · [Publisher workflow](https://github.com/llimllib/nba_data/blob/main/.github/workflows/update.yml)

On December 1 a bounded probe retrieved the four date-keyed raw objects for the exposed November 27–30 input audit. Every object returned HTTP 200, had an embedded fetch-start time around 12:43 UTC and was encoded around 12:44 UTC. The storage service's `Last-Modified` records installation of the retrieved version. All four objects had distinct ETags and SHA-256 hashes, 30 NBA team IDs, 17–19 players per team and zero dual-team player IDs. The existing `report_name` rule left four players unplaceable each day, making Dallas, the Clippers, Orlando and San Antonio incomplete for the proposed join.

| Eastern date | Storage Last-Modified (UTC) | Roster rows | Scheduled games | Object version predates origin | Both census teams pass name rule | Those games with a timely #55 report |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Nov 27 | 12:45:41 | 526 | 11 | 11 | 8 | 2 |
| Nov 28 | 12:45:44 | 527 | 5 | 5 | 4 | 4 |
| Nov 29 | 12:46:04 | 527 | 10 | 10 | 7 | 7 |
| Nov 30 | 12:45:59 | 527 | 7 | 7 | 5 | 5 |
| Total | | | 33 | 33 | 24 | 18 |

These are development-only counts before transaction reconciliation and team-submission matching. No local capture or qualified pregame roster receipt exists for these objects at the tested origins. Treat the earlier object metadata as source feasibility evidence. The standing 2026–27 Bill Mill byte source remains unapproved under ADR-0049. The publisher workflow routes NBA Stats requests through an exit node because GitHub Actions addresses are blocked. A standing route still requires review of that upstream acquisition posture. The maintainer removed the additional publisher-permission requirement. The mirror independently collects the same upstream NBA roster feed. If its V3 or box bytes are used elsewhere, same-lineage C1 cannot establish independent corroboration there. [ADR-0049](../DECISIONS.md#adr-0049--maintainer-rulings-on-v3-shot-equivalence-v3-fallback-ceiling-latency-monitoring-bill-mill-mirror-and-weekly-mirror-captures)

### Input audit reproduction

Read the four small gzip objects at the public path pattern `https://basketball-data.billmill.org/nba/raw/stats/2027/team_rosters/YYYY-MM-DD.json.gz`. Record HTTP `Last-Modified`, `ETag` and the SHA-256 of compressed bytes. The compressed object SHA-256 pins are:

| Eastern date | SHA-256 |
| --- | --- |
| Nov 27 | `cc868b2572ee678b4d4ea3c3602f1c729c72b607420567ecffb139a12365be7d` |
| Nov 28 | `6b3d1dd0af9aabda8d4426ab1ef27b79134f6f4b0d5f96fbeefca154fde1013e` |
| Nov 29 | `1ed79b30653ea5478a931e9e1bc0701c33b189713e5ba0f1a1f2c3c5f1118855` |
| Nov 30 | `81f3b18dae2d7e6c7414125dad60a1f4b22e4e3bf1ccd05c0376fec8938a9185` |

After gzip decode, read `rosters[team_id].resultSets[0]` using its headers for `PLAYER_ID` and `PLAYER`. Validate unique player IDs and team sizes. Exclude teams with a player name that `bil.data.player_identity.report_name` cannot convert. Compare stable player/team pairs across dates.

For the schedule denominator, verify all four #55 development schedule and team-map digests. Read only the regular-season game IDs, scheduled tips and home/away IDs for each Eastern date. Parse the 43 verified PDF and matchup receipts using `bil.data.availability_report.load_snapshot` and validate their referenced schedule manifest SHA-256. For report coverage require an exact game ID and scheduled-tip match, a verified non-missing matchup, and PDF publication, receipt and schedule receipt no later than tip minus 30 minutes. The PDF publication and capture must each be less than 24 hours old. For the source-feasibility column compare object version modification time with that same cutoff. The test touched schedule and pregame report/roster inputs only.

## Transactions and cadence

Morning rosters can miss real intraday changes. The November 27 snapshot preceded a Memphis signing that appeared in the November 28 census, which was the only membership difference across these four mornings. The official league wire dates the signing November 27, and contemporaneous reporting of the completed team announcement was published at 15:53 UTC, ahead of the 20:00 ET Memphis–Minnesota forecast origin. The existing movement archive first observed that row November 29 at 21:06 UTC and stores effective time at the next Eastern midnight. Utah's completed November 30 waiver and signing have separate official team-publication clocks of 13:15 and 14:42 MST. The transaction wire has neither clock. Utah did not play on November 30. These examples establish why an authorized, timestamped supplemental feed could add information even with daily census coverage. Team announcements only establish specific movements and do not establish a complete league-wide interval. [League transaction wire](https://www.nba.com/players/transactions?TeamID=0) · [Memphis announcement coverage](https://sports.yahoo.com/nba/articles/memphis-grizzlies-add-center-depth-155353798.html) · [Utah waiver notice](https://www.nba.com/jazz/news/utah-jazz-waive-tony-bradley) · [Utah signing notice](https://www.nba.com/jazz/news/utah-jazz-sign-cam-thomas)

- **Sportsleader** is publicly documented to publish ESPN roster spans and transactions nightly. Its fixed asset URLs are replaced, the manifest SHA-256 and publication time describe the current version, and underlying rights remain with the source. A pinned forward capture and verified ESPN-to-NBA identity mapping could make it useful for comparison. Historical row-level first visibility and league-wide transaction completeness were unverified. [Sportsleader release contract](https://github.com/WalrusQuant/sportsleader-data#readme)
- **Pro Sports Transactions** has date-keyed, searchable historical movement records. **RealGM** adds G League assignments and recalls and **Kalshi** renders the official league filing feed. Their published ledgers lack reliable per-row first-visible clocks. Different inclusion of G League assignments, suspensions and contract moves also means their scopes are not interchangeable. [Pro Sports Transactions](https://www.prosportstransactions.com/basketball/index.htm) · [RealGM](https://basketball.realgm.com/nba/transactions/2026) · [Kalshi source explanation](https://kalshi.com/nba/transactions)
- **NBA Stat** documents an authenticated API with transaction dates and source-internal player/team IDs. Its published terms scope API use to personal entertainment. The publicly documented fields do not establish immutable observation histories. **NBA Lineup Model** documents raw per-team fetch metadata and archived snapshots for preseason rosters. Public availability of the four November dates was unverified, and its prior-season movement graph uses postgame data. [NBA Stat API](https://nbastat.io/developers/api) · [NBA Lineup Model roster contract](https://evanz.github.io/nba-lineup-model/data/team-rosters/)

The existing hourly #55 collector supplied a timely report for 22 of 22 games on November 28–30. The seven misses were on the launch date, so this sample offers no evidence for changing the report polling interval. The weekly roster job offers only a weekly observation and cannot see intraday movement. A daily census would cover more days but leaves the demonstrated morning-to-tip gap. A later roster snapshot can narrow the interval in which a movement occurred, but cannot establish earlier-cutoff knowledge. A qualified roster path needs a recent receipt plus coverage of the interval after the roster source observation, including local first-seen times and evidence for the transaction's effective time. ADR-0049 retains weekly roster capture and defers the proposed daily trial. Any faster collection or newer standing source requires a maintainer decision.

## Pinned movement join

On the four dates in PR #280, replaying the 43 verified #55 PDFs and the pinned schedule/team-map digests reproduced 26 of 33 timely reports. All seven misses were on the November 27 startup date. November 28–30 were 22 of 22. The only eligible local census dates began on November 30. Seven games had a census available and five of those had both teams complete before movement reconciliation. None had both teams after reconciliation. The 5/33 comparison is a ceiling from isolating the census stage.

The single #217 movement observation was retrieved November 29 at 21:06:13 UTC. Its 9,495 usable movement rows span July 2015 through November 27, 2026. It generated 9,485 events, including 305 identity blocks and 100 same-date conflict blocks. Another 520 playerless trade rows were quarantined. Date-only movements are deliberately effective at the following Eastern midnight. The two available local census assets were 22.97 hours and 37.8 minutes behind their respective retrieval clocks and each began with 26 complete teams. There were zero visible movement events in either mirror lag window. Sixty-nine players were unknown after the current rules, none among the retained census members. Unresolved historical arrivals for absent players can affect teams even when their names do not appear in the roster. An absence from these mirror bytes cannot establish a departure. The original local archive contains no second observation. The independent Wayback replay below adds a byte-identical witness and leaves row-date coverage unchanged.

One join defect could falsely advertise a complete team when an unresolved trade or waiver named a departing team and the player was absent from the census. The join now excludes that evidenced team only when the original movement is visible and effective at the cutoff. Regression cases include a foreign visible event with the same player/effective clock as a hidden original movement. The corrected join still yields zero paired rosters on these dates.

The reconciliation target for [#282](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/282) is a source that can witness a complete starting roster, including two-way players, plus independently evidenced changes through origin. Prefer a permitted fresh exact roster read as a new anchor and use clocked transaction observations to identify contradictions and gaps. Where a date-only movement intersects a possible transition before tip, fail closed on the affected team until contemporaneous pre-tip evidence resolves it. Current historical blocks and lag windows remain binding. An approved source adapter can address compound names through a separately pinned, team-scoped NBA-ID alias map. The initial pass identified two rejected spellings in the archived report inputs. The later exact-spelling check below expands that evidence.

A cutoff-visible, separately qualified alias mapping for the two evidenced spellings would have changed the alternate census-only ceiling from 24 to 28 games. Its overlap with timely reports would have been 22 rather than 18. The calculations exclude the transaction join and leave admitted coverage unchanged.

## Offline native roster verification

`bil.data.bill_mill_roster` reads the archive's pinned compressed object and rejects missing team responses, wrong league, season or team identity, invalid IDs and more than 21 native rows for a team. Repeated IDs and unverifiable names remove affected teams from the structurally complete set. It retains separate native fetch-start, gzip write, publisher object and first known local observation clocks. The source makes sequential calls across the 30 teams. A transaction during the acquisition window remains ambiguous without finer evidence. A publisher timestamp cannot fill a missing local receipt.

Replay a development observation from the archive object table above with the exact pinned SHA-256 and captured HTTP Last-Modified value.

```sh
PYTHONPATH=src python -m bil.data.bill_mill_roster PATH_TO_PINNED_JSON_GZ \
  --sha256 PINNED_SHA256 --season-end-year 2027 \
  --last-modified "Fri, 27 Nov 2026 12:45:41 GMT"
```

The four exposed objects each contain 30 NBA team responses. The offline verifier independently yields 526, 527, 527 and 527 source players, and 26 structurally complete teams on each date. The public storage times bound when those versions were seen on the server. Local availability remains unverified for the audited historical forecast origins. The native source size limit matches the publisher validation rule. [Publisher count checks](https://github.com/llimllib/nba_data/blob/main/pipeline/stats.py#L389-L395) The module neither enrolls the archive nor produces a prospective roster.


### Independent movement archive check

The [November 30 Wayback replay](https://web.archive.org/web/20261130024224id_/https://stats.nba.com/js/data/playermovement/NBA_Player_Movement.json) independently witnesses a native league movement response at 02:42:24 UTC. Its compressed SHA-256 is `ddced281c05ed894fecfe8464dc8a1730d416bd13b2f3f824cf5e3d68015a215` and its SHA-1 matches the archive index. Its 4,290,758 decoded bytes exactly match the local #217 capture from November 29 at 21:06:13 UTC. The archived source supplied a later Last-Modified header of November 30 at 02:37:11 UTC. This is a no-change observation, with zero added or deleted rows. The feed's content still ends on November 27. The two observations establish that a moving publication header cannot attest content freshness or a transaction's effective time. No forecast origin was re-dated.

Sportsleader's current public manifest advertises `first_seen` in its ESPN-derived transaction asset. It is a lead for forward corroboration if independently witnessed exact versions, player identity, path rights and league-wide coverage can be verified. The later edition cannot establish the effective time of a date-only move. Sportradar's documented Daily Transfers API similarly supplies revision time and stable IDs, with a date-only effective field and authenticated access. Team releases can substantiate individual changes, and they leave league-wide completeness open. [Sportsleader manifest contract](https://github.com/WalrusQuant/sportsleader-data) · [Sportradar transfer fields](https://developer.sportradar.com/basketball/reference/nba-daily-transfers)


The Sportsleader transaction scraper caps each pass at five pages and stops after the first page containing a known transaction. Late or corrected entries on later pages can be missed. The scraper timestamps the publisher's observation and hashes the source date, team and description. Text corrections therefore create different keys. Its release process deletes the previous same-name asset before uploading a replacement. These semantics support positive corroboration with a pinned edition, while allowing gaps and revision ambiguity. [Transaction observation](https://github.com/WalrusQuant/sportsleader-data/blob/main/bayesratings/prelog.py#L547-L585) · [Release replacement](https://github.com/WalrusQuant/sportsleader-data/blob/main/bayesratings/gh_publish.py#L238-L254)


### One-off witnessed roster read

On December 1 a one-off public read completed at 19:41:00.512497 UTC. The receipt binds 30,100 compressed bytes with SHA-256 `9085a2e27136c9031c82997705f219270ae9c2c82807bcc22a20884840bfc115`. The same digest appeared in an unedited GitHub issue comment at 19:42:51 UTC. The pinned #55 schedule's first proposed origin was 23:30 UTC. Both clocks precede all eight proposed origins, and seven games had two structurally complete roster teams before movement reconciliation. The source started its team requests around seven hours earlier. This one-off development receipt therefore clears the local clock check on the sample while leaving the intraday evidence gap open. No prospective cohort started. [Digest witness](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/282#issuecomment-7323284318)

Rechecking the 43 earlier #55 PDFs found a third compound-name spelling, `Niederhauser, Yanic Konan`, in an LA Clippers submission. It drops the source roster's umlaut. Portland's exact `Yang, Hansen` spelling also exposes a case where the existing two-token conversion returns the wrong component order. The source's nickname field can help locate candidate aliases. A dated join must bind the exact injury-report spelling, team and unambiguous NBA player ID to evidence known at origin. The offline verifier and its reported coverage do not apply those aliases.

### Report spelling and remaining coverage

Replayed the same four development dates against the 43 verified PDFs and the exact #55 schedule and crosswalk digests. Only compare reports before the registered game cutoff with the same schedule revision. The scenario uses the source publication clocks to bound what the alternate roster archive could have supplied. Those older objects have no local pre-tip roster receipts.

| Spelling policy | Two structural census teams | Also timely report | Both reports usable and all listed names matched |
| --- | ---: | ---: | ---: |
| Exact existing player comparison | 24 | 18 | 8 |
| Exact comparison with four dated alias candidates | 29 | 23 | 10 |
| Narrow spelling normalization | 24 | 18 | 15 |
| Normalization with the dated alias candidates | 29 | 23 | 22 |

The four evaluated identity candidates bind the exact native roster ID, team and spelling to the exact #55 report spelling. They include three compound names and one surname-first display. The earliest evidence is bounded by the later of the exact report and schedule observations. They remain a development scenario pending a reviewed alias ledger.

All 16 unmatched player rows after applying those alias candidates had a unique same-team match after removing combining marks and PDF spaces next to literal hyphens. The normal matcher now handles these two spelling differences and still refuses ambiguity, a repeated player or an unusable submission. No generic token reordering, fuzzy matching or membership inference is involved.

With both policies, one of 23 timely two-roster games still failed a team-submission check. It has a reason-only line at a page boundary without a provable player association. Three further games with timely reports have incomplete census names, including two Orlando games. Across the three post-startup dates, the joint development ceiling is 19 of 22 games, below the 90% prospective threshold even before movement reconciliation. The replay read inputs only and opened no outcomes.
