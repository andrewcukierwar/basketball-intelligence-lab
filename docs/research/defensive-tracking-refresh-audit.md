# Public defensive tracking refresh audit, 2017–18 through 2025–26

**Audit date** 2026-11-29 · **Issue** [#216][issue] (tracked by #212; feeds #221) · **Evidence class** Original engineering, **Experimental** · NBA game data are attributed to NBA.com.

This extends the [#37 audit](nba-defensive-tracking-audit.md), which covered 2017–18 through 2022–23, and the [#38 comparison](tracking-spm.md), which stopped at 2022–23 because no later matchup data were pinned. It re-measures the same three public families against positive-minute box exposure, adds the 2023–24 through 2025–26 seasons, and specifies a versioned contract and capture plan. No 2026–27 player or game values were read. No recurring capture is enabled.

## Verdicts

| Feature family | Source and grain | Retrospective paired cohort (private, not contemporaneous) | Strict as-of cohort (project-recorded capture) | Verdict |
| --- | --- | --- | --- | --- |
| **Matchup defense** (opponent turnovers and attributed FGA per 100 matchup partial possessions; attributed made-shot rate) | Directed offense-versus-defense rows per game: SportsDataverse mirror, cross-checked with Shufinskiy | **Feasible.** 2017–18 to 2022–23: 159,691 of 160,241 positive-minute defender-games (99.66%) observed; 154,455 also have positive matchup FGA. 2023–24 to 2025–26: 84,601 of 84,760 (99.81%); 81,341 with positive FGA | **None established.** Shufinskiy has commit-dated snapshots for 2025–26 regular season (7; median 15 days after the game), 2025–26 playoffs (2 commits, not downloaded) and 2024–25 (8 commits listed from 2025-02-26, none downloaded or diffed, so its coverage is unmeasured). Commit dates are unverified, were retrieved retrospectively and are **Inferred**; they are not a strict tier. Every earlier season is capture-bound | **Feasible, retrospective.** A strict as-of tier exists only for a prospective project capture (§6) |
| **Rim protection** (defended rim FG rate and attempts per minute) | `player_tracking_defense` season-type totals | **Feasible as a season-level prior.** All 4,594 training player-season-types have rows (4 with zero minutes), and all 2,386 in 2023–24 to 2025–26 do. 319 rows have zero rim attempts, so the rate is undefined there | **Unavailable.** No game or date grain | **Feasible only for a strictly later season** (`season_total_rate` raises otherwise) |
| **Hustle** (contested shots, deflections, charges drawn, loose balls recovered, defensive box-outs per minute) | `LeagueHustleStatsPlayer` season-type totals | **Feasible as exposure rates, not probabilities.** 4,521 of 4,594 training player-season-types observed (98.4%), 3 more have zero minutes; 2,362 of 2,386 in 2023–24 to 2025–26 (99.0%) | **Unavailable.** No game or date grain | **Feasible only for a strictly later season, with explicit missing.** Absent rows are concentrated in low-minute reserves |
| **Defended FG by distance, closest-defender shooting, shot-level defender distance** | NBA dashboards (`LeagueDashPTDefend`, closest-defender, shot detail) | No pinned historical archive in any inspected mirror | None | **Unavailable.** Defer any variant that needs it |
| **Optical features** (trajectories, closeouts, contest quality, help rotation, deterrence) | Second Spectrum frames | Not published as aggregates | None | **Unavailable** (`UNAVAILABLE_FEATURES`) |

Per-game hustle, per-game rim defense and any other dated per-game aggregate **remain unavailable**: the only archives are whole-season totals. The 2026–27 season-to-date assets exist for all three families; their schema and values were deliberately not read (see [Current season](#current-season-and-capture-timing)).

## 1. Permitted access

- **Mirrors used.** SportsDataverse GitHub release assets and the Shufinskiy GitHub repository. Both are public downloads of NBA Stats data. Rights are unchanged from the [#37 ledger](nba-defensive-tracking-audit.md#publication-timing-and-rights): private noncommercial research, NBA.com attribution, no redistribution. A mirror license does not extend upstream rights.
- **NBA.com direct access is blocked for this agent.** [`nba.com/robots.txt`](https://www.nba.com/robots.txt), fetched 2026-11-29, has `User-agent` blocks for `ClaudeBot`, `Claude-Web` and `anthropic-ai` that disallow `/` except a short list of team pages. [`stats.nba.com/robots.txt`](https://stats.nba.com/robots.txt) returned a 404 "Content Unavailable" page, and earlier native requests from this environment returned HTTP 403 ([data sources](../data-sources.md)). No NBA Stats endpoint was requested. This is recorded as a finding, not circumvented. Any direct official capture needs a maintainer decision under #214.
- **Access probes made.** Nine GitHub API calls, twelve GitHub release-asset downloads, twelve `raw.githubusercontent.com` downloads, and one request each to the two `robots.txt` URLs: 35 logical requests, at least two seconds apart, with a request log in the private capture directory. The twelve release downloads were each redirected once by GitHub to its asset host.

## 2. Source history, revisions and capture timing

**SportsDataverse (Documented from release metadata).** The three release inventories were re-read on 2026-11-29 and compared with the 2026-11-23 copies:

- Every asset in the three releases except the 2026–27 files and the timestamp files kept the same asset IDs, sizes and `updated_at` (matchups 2026-10-01, hustle 2026-09-30, rim 2026-08-13). They are one-time bulk rebuilds, so their timestamps date the rebuild, not first publication.
- The 2026–27 assets are replaced on each refresh. Between 2026-11-23 and 2026-11-29 the matchup, hustle and rim assets each received a new asset ID and a larger or different size. **A refresh deletes the prior asset, so the mirror keeps no revision history for the current season.**

**Shufinskiy (Documented from the commit API).** `matchups_2023` (2023–24) was added in a single commit on 2025-02-26 and has not changed. `matchups_2024` (2024–25) has eight commits from 2025-02-26 to 2025-04-14. `matchups_2025` (2025–26 regular season) has seven commits from 2025-11-13 to 2026-04-25, and `matchups_po_2025` two (2026-05-10 and 2026-07-17). The maintainer documents adding the earlier matchup history in February 2025 (see #37); only the 2023–24 file history was checked here.

**Commit-dated snapshots of 2025–26 regular season (measured).** All seven commits were downloaded and compared:

| Snapshot (commit date) | Games | Directed rows |
| --- | ---: | ---: |
| 2025-11-13 | 174 | 35,328 |
| 2025-11-28 | 271 | 54,419 |
| 2025-12-13 | 370 | 73,765 |
| 2025-12-31 | 480 | 95,329 |
| 2026-01-31 | 712 | 140,375 |
| 2026-03-19 | 1,031 | 202,636 |
| 2026-04-25 | 1,230 | 240,839 |

Across consecutive snapshots **no earlier row was altered or dropped** (0 changed rows, 0 dropped rows). Taking the first snapshot containing each of the 1,230 games as its availability date, the lag from game date has min 1, median 15, 90th percentile 36 and max 113 days. Commit dates are git committer dates: GitHub does not verify them, and a push happens at or after the commit, so a commit date is at best a lower bound on public availability and is not a safe upper bound. All snapshots were retrieved retrospectively on 2026-11-29, so this tier is **retrospective, commit-dated (timestamp unverified; Inferred)**, distinct from a project-recorded immutable capture.

**NBA values were revised after the commit-dated snapshots.** The SportsDataverse rebuild of October 2026 differs from the final Shufinskiy snapshot on shared directed keys:

| Season | Type | Shared keys | Keys with identical compared fields |
| --- | --- | ---: | ---: |
| 2023–24 | Regular | 230,703 | 100.0% |
| 2023–24 | Playoffs | 13,600 | 100.0% |
| 2024–25 | Regular | 231,942 | 97.7% |
| 2024–25 | Playoffs | 14,994 | 91.2% |
| 2025–26 | Regular | 240,693 | 98.3% |
| 2025–26 | Playoffs | 15,909 | 99.1% |

In 2025–26 regular season, 172 of 1,230 games differ. Partial possessions differ on 3,724 shared rows (mean absolute change about 0.4, maximum 7.5); attributed FGA on 613 rows (maximum 3), FGM on 241 and turnovers on 91. For 2024–25 regular season, 582 games differ and the largest FGA change is 17. Whether the cause is an NBA correction or a mirror reprocessing is **not established** (**Inferred**: both feeds derive from the same NBA endpoint). Either way, **a later rebuild is not the value that was public at an earlier origin.** The 2023–24 files, whose Shufinskiy history is a single commit, agree exactly on every shared key (SportsDataverse has one extra regular-season game with 174 rows).

The comparison above covers shared keys only; the key sets also differ. In 2025–26 regular season 146 Shufinskiy keys are absent from SportsDataverse and 57 SportsDataverse keys are new, changing the key set of 87 games. In 2024–25 regular season the counts are 19 and 20 keys in 24 games; in 2024–25 playoffs 6 and 5 keys in 9 games. 2025–26 playoffs differ in values on 8 games and not in key sets. All of these figures, with per-field changed-row counts and maxima, are in the `revision` object of each `mirror_agreement` entry of the [counts file](defensive-tracking-refresh-audit-counts-r2.json). The revision rule must therefore cover added and dropped rows, not only changed values.

**Consequences.** The 2017–18 through 2023–24 files are capture-bound. No source in this audit documents when an individual game was first published or corrected. A strict as-of tier is available only from a new immutable capture whose retrieval time the project records. Shufinskiy commit dates are retrospective, commit-dated and **Inferred** (2025–26 regular season measured; 2024–25 unmeasured). Nothing here may be called contemporaneous unless it is a new capture whose capture time precedes the evaluation origin.

## 3. Linkage, opportunities and schema

- **Linkage.** Matchup rows carry NBA person and team IDs and a 10-character game ID. Joining to Bill Mill positive-minute player-game box rows on `(game_id, player_id)` with team agreement reproduces the #37 counts exactly for 2017–18 to 2022–23 (159,691 of 160,241; 154,455 with positive FGA). The contract join also rejects a defender-game when any offensive or defensive participant is not on the stated team in the box (two such defender-games in the training window, see below). Hustle and rim totals join on NBA person ID and season type; rim totals have one extra 2019–20 playoff row for a player without a positive-minute box appearance.
- **Opportunity definitions** (unchanged from #37, not re-fetched; the glossary pages were not requested). A matchup `partial_possessions` allocates fractional exposure to a defender-offender pair, and its attributed FGA, FGM and turnovers describe that pair only. Matchup FGA covers less than the box shot ledger (see #37). Hustle contests count actions before release and deflections count disruptions on non-shots. The archive supplies minutes but no at-risk denominator, so hustle values are **exposure rates**, not probabilities. Rim `def_rim_fgm / def_rim_fga` measures shooting on attributed rim defenses and is not shot deterrence.
- **Schema.** The matchup (50 columns), hustle regular and playoffs (31 columns each) and rim (18 columns) schemas have identical column names across 2017–18 through 2025–26: no column was added or removed in any family. Only names were compared, not types or semantics. Hustle minutes agree with summed box minutes to a median relative difference of 0.08% to 1.1% per season-type file (rim: at most 0.2%), so box minutes are a valid cross-check on the hustle exposure.
- **Other public aggregates, inventoried and not audited.** The SportsDataverse `nba_stats_leaguedash` release also lists `player_tracking_rebounding`, `player_tracking_speeddistance`, `player_tracking_drives` and other offense-oriented families for 2014 to 2027. Their definitions, linkage and defensive relevance are unverified, and none was downloaded. It lists no defend-distance or closest-defender family.

## 4. Eligibility and missingness

Observed means the box appearance has a linked matchup row set with positive partial-possession exposure. "Not linked or missing" is an unknown opportunity and is never zero. 2017–18 to 2022–23 is the training window and 2023–24 to 2025–26 the exposed inference window.

**Matchups by season and type**

| Season | Type | Games with matchups / box games | Box defender-games | Observed (positive exposure) | Not linked or missing | Observed with positive FGA |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 2017–18 | Regular | 1,222 / 1,230 | 26,104 | 25,923 (99.31%) | 181 | 25,129 |
| 2017–18 | Playoffs | 82 / 82 | 1,729 | 1,722 (99.60%) | 7 | 1,642 |
| 2018–19 | Regular | 1,223 / 1,230 | 26,098 | 25,930 (99.36%) | 168 | 25,258 |
| 2018–19 | Playoffs | 82 / 82 | 1,761 | 1,756 (99.72%) | 5 | 1,669 |
| 2019–20 | Regular | 1,055 / 1,059 | 22,392 | 22,289 (99.54%) | 103 | 21,655 |
| 2019–20 | Playoffs | 83 / 83 | 1,692 | 1,686 (99.65%) | 6 | 1,625 |
| 2020–21 | Regular | 1,080 / 1,080 | 23,054 | 23,036 (99.92%) | 18 | 22,233 |
| 2020–21 | Playoffs | 85 / 85 | 1,864 | 1,861 (99.84%) | 3 | 1,711 |
| 2021–22 | Regular | 1,229 / 1,230 | 26,036 | 26,003 (99.87%) | 33 | 25,115 |
| 2021–22 | Playoffs | 87 / 87 | 1,891 | 1,889 (99.89%) | 2 | 1,747 |
| 2022–23 | Regular | 1,230 / 1,230 | 25,892 | 25,875 (99.93%) | 17 | 25,056 |
| 2022–23 | Playoffs | 84 / 84 | 1,728 | 1,721 (99.59%) | 7 | 1,615 |
| 2023–24 | Regular | 1,228 / 1,230 | 26,399 | 26,328 (99.73%) | 71 | 25,265 |
| 2023–24 | Playoffs | 82 / 82 | 1,684 | 1,681 (99.82%) | 3 | 1,595 |
| 2024–25 | Regular | 1,230 / 1,230 | 26,303 | 26,268 (99.87%) | 35 | 25,291 |
| 2024–25 | Playoffs | 84 / 84 | 1,804 | 1,801 (99.83%) | 3 | 1,700 |
| 2025–26 | Regular | 1,230 / 1,230 | 26,649 | 26,614 (99.87%) | 35 | 25,719 |
| 2025–26 | Playoffs | 85 / 85 | 1,921 | 1,909 (99.38%) | 12 | 1,771 |

In the training window, "not linked or missing" comprises 547 absent defender-games, one zero-exposure defender-game and two defender-games rejected by the participant check. In 2023–24 to 2025–26 it is 156 absent and three zero-exposure. Games missing from the matchup archive: 8, 7, 4 and 1 regular-season games in 2017–18, 2018–19, 2019–20 and 2021–22, and 2 in 2023–24 (the 2024–25 and 2025–26 regular seasons have all 1,230).

**Hustle and rim by season and type** (box player-season-types are positive-minute players)

| Season | Type | Hustle rows / box player-seasons | Hustle missing | Hustle zero minutes | Rim rows / box player-seasons | Rim zero-attempt rows | Rim zero minutes |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2017–18 | Regular | 536 / 540 | 4 | 0 | 540 / 540 | 21 | 0 |
| 2017–18 | Playoffs | 204 / 210 | 6 | 0 | 210 / 210 | 20 | 0 |
| 2018–19 | Regular | 525 / 530 | 5 | 0 | 530 / 530 | 14 | 0 |
| 2018–19 | Playoffs | 208 / 212 | 4 | 0 | 212 / 212 | 16 | 0 |
| 2019–20 | Regular | 525 / 529 | 4 | 0 | 529 / 529 | 11 | 0 |
| 2019–20 | Playoffs | 208 / 216 | 8 | 2 | 217 / 216 | 25 | 2 |
| 2020–21 | Regular | 538 / 540 | 2 | 0 | 540 / 540 | 9 | 0 |
| 2020–21 | Playoffs | 228 / 239 | 11 | 0 | 239 / 239 | 34 | 0 |
| 2021–22 | Regular | 596 / 605 | 9 | 1 | 605 / 605 | 22 | 0 |
| 2021–22 | Playoffs | 211 / 217 | 6 | 0 | 217 / 217 | 18 | 2 |
| 2022–23 | Regular | 535 / 539 | 4 | 0 | 539 / 539 | 12 | 0 |
| 2022–23 | Playoffs | 210 / 217 | 7 | 0 | 217 / 217 | 25 | 0 |
| 2023–24 | Regular | 567 / 572 | 5 | 0 | 572 / 572 | 16 | 0 |
| 2023–24 | Playoffs | 210 / 214 | 4 | 0 | 214 / 214 | 23 | 0 |
| 2024–25 | Regular | 567 / 569 | 2 | 0 | 569 / 569 | 7 | 0 |
| 2024–25 | Playoffs | 215 / 219 | 4 | 0 | 219 / 219 | 16 | 0 |
| 2025–26 | Regular | 581 / 582 | 1 | 0 | 582 / 582 | 8 | 0 |
| 2025–26 | Playoffs | 222 / 230 | 8 | 0 | 230 / 230 | 22 | 0 |

No hustle or rim row has a null counter. Zero counts with positive minutes are observed zeros and are kept (hustle: 16 training and 12 inference rows with zero contested shots and zero deflections).

**Missingness by exposure and role** (regular season, not-observed share of box rows; band is the player's average minutes per appearance in that season type; role is the modal position listed on the player's offensive matchup rows, which the NBA box lists for starters only, so `reserve_or_unlisted` means never listed. **Inferred**)

| Group | Matchup, training | Matchup, inference | Hustle, training | Hustle, inference | Rim, both windows |
| --- | ---: | ---: | ---: | ---: | ---: |
| Under 10 min | 70 of 9,904 (0.71%) | 44 of 6,482 (0.68%) | 29 of 622 (4.66%) | 8 of 344 (2.33%) | 0 |
| 10 to 20 min | 173 of 47,608 (0.36%) | 48 of 24,910 (0.19%) | 0 of 1,132 | 0 of 572 | 0 |
| 20 to 30 min | 166 of 56,803 (0.29%) | 25 of 30,080 (0.08%) | 0 of 967 | 0 of 519 | 0 |
| 30 min or more | 111 of 35,261 (0.31%) | 24 of 17,879 (0.13%) | 0 of 562 | 0 of 288 | 0 |
| Listed G / F / C | 0.32% to 0.36% | 0.14% to 0.18% | 0 | 0 | 0 |
| Reserve or unlisted | 73 of 14,932 (0.49%) | 35 of 8,948 (0.39%) | 29 of 828 (3.50%) | 8 of 449 (1.78%) | 0 |

Playoff hustle rows are missing for 42 of 1,311 training and 16 of 663 inference player-seasons (3.2% and 2.4%). **Absent tracking is concentrated among the lowest-exposure reserves, the same players on whom #38's low-minute deterioration appeared.** Imputing zero would label them as defenders who never contest or deflect; the contract forbids it.

## 5. Versioned contract: `defensive-tracking-contract-v1`

Implemented in `src/bil/features/defensive_tracking.py` (`FEATURES`, `PairRow`, `aggregate_defender_games`, `join_defender_games`, `season_total_rate`, `season_total_usable`) and exercised by `tests/test_defensive_tracking.py` on fixtures, and by `scripts/audit_defensive_tracking_refresh.py` on the private exposed data.

| Feature | Numerator | Denominator | Scale | Grain |
| --- | --- | --- | --- | --- |
| `matchup_opp_tov_per100` | Σ `matchup_turnovers` | Σ `partial_possessions` | per 100 matchup partial possessions | defender-game |
| `matchup_fga_per100` | Σ `matchup_field_goals_attempted` | Σ `partial_possessions` | per 100 matchup partial possessions | defender-game |
| `matchup_fg_rate` | Σ `matchup_field_goals_made` | Σ `matchup_field_goals_attempted` | proportion | defender-game |
| `rim_fg_rate` | `def_rim_fgm` | `def_rim_fga` | proportion | player-season-type |
| `rim_attempts_per_min` | `def_rim_fga` | `min` | per minute | player-season-type |
| `hustle_{contested_shots, deflections, charges_drawn, loose_balls_recovered, def_boxouts}_per_min` | the counter | `min` | per minute (exposure rate) | player-season-type |

Rules 1 to 3 and the later-season gate of rule 4 are enforced by the module. The as-of tier filter of rule 5 is available as `rows_as_of` but the caller must apply it. Rules 6 to 8 are obligations for #221 and are not enforced in code.

1. **Absent is not zero.** A box appearance with no matchup rows is `MISSING`; a supplied zero exposure is `ZERO_EXPOSURE`; a failed numeric or participant check is `INVALID`. All three return no rate. A hustle or rim row that is absent, has a null counter or has non-positive minutes returns no rate. A zero counter with positive exposure is an observed zero.
2. **Keep numerators and denominators.** Matchup rows are summed to defender-games and combined across games by summing numerators and denominators, never by averaging rates. Exposure (`partial_possessions`, `min`, attempts) is carried for shrinkage in #221.
3. **Rates among credited matchups.** Matchup features describe credited pairings, not every team possession, and carry no causal defensive credit. Hustle features are exposure rates with no at-risk denominator.
4. **Seasonal timing.** A season total contains games after any in-season origin. `season_total_rate(count, exposure, source=, target=)` takes validated `Season` values (start year; `Season.from_end_year` converts the end-year convention of the Bill Mill and SportsDataverse files, `Season.from_label` parses `2023-24`) and raises unless the source season is strictly earlier than the target. A game-level row is usable only through `rows_as_of`, which admits only `CAPTURED` rows with a visibility date strictly before the origin date (a capture made on the origin date can contain that day's games) unless the caller opts in to other tiers.
5. **Evidence tier on every row.** `retrospective` (pinned archive, capture-bound, not contemporaneous), `commit_dated` (a mirror commit date, unverified, **Inferred**, never strict) or `captured` (a project-recorded immutable capture with its own retrieval time, the only strict tier). `PairRow` carries `tier` and `visible_from`. Results must report tiers separately.
6. **Fallback.** When tracking is not `OBSERVED`, use the frozen box-only defense prior for that row and carry an explicit missing-tracking indicator. Do not drop the row from the box-only comparison and do not impute tracking. Report the box cohort and the paired cohort side by side with lost coverage.
7. **Revision rule.** For #221, the primary analysis uses, for each game, the rows of the first capture that contains it. Every later version, including changed, added and dropped rows, is stored unaltered and may be reported only as a sensitivity.
8. **Pins.** Every input file is pinned by byte size and SHA-256, with publisher asset ID or Git blob. The two committed asset ledgers are [`nba-tracking-audit-assets.csv`](nba-tracking-audit-assets.csv) (#37) and [`defensive-tracking-refresh-assets.csv`](defensive-tracking-refresh-assets.csv) (this audit, 24 files). Not covered by those ledgers: the release inventory, `datasets` tree and commit-history JSONs and the `robots.txt` files are not hashed, the dated snapshot blobs are not checked against a commit tree, and the inference-window box inputs (Bill Mill `player_game_logs_2024.parquet` and `player_game_logs_2025.parquet` under `data/raw/historical-feed-audit/2026-11-23/`, and `data/raw/2025-26/r1-v1/player_game_logs.parquet`) are pinned only by their own earlier capture records, not in this ledger.

## 6. Immutable capture plan (proposal, not enabled)

Purpose: give 2026–27 and later seasons the only strict (`captured`) tier and a real as-of value for #221's modern inference, without relying on mirrors that overwrite.

- **Source.** The three SportsDataverse current-season assets (`game_matchups_2027`, `leaguehustlestatsplayer_regular-season_totals_2027`, `player_tracking_defense_2027`), their three release inventories, and the Shufinskiy `datasets` tree listing. This is six or seven GitHub requests per capture, plus the playoffs hustle asset in April through June. It never contacts nba.com or stats.nba.com.
- **Cadence.** One capture per week in season (about 30 per season), plus one final capture per type after the last game. Weekly is **Inferred** to be adequate from two observed refreshes (assets replaced between 2026-11-23 and 2026-11-29) and is finer than Shufinskiy's two-to-six-week commits; the true mirror cadence is unmeasured.
- **Immutability.** Each capture writes a new directory under `data/raw/defensive-tracking-capture/<UTC timestamp>/` with a manifest recording URL, release asset ID, publisher `updated_at`, retrieval time, byte size and SHA-256. Existing directories are never modified or deleted. Never commit `data/`.
- **As-of rule.** A game's rows become visible at the retrieval time of the first capture that contains them. If a later capture changes a visible game, keep both versions and apply the revision rule above. A capture missed for a week widens the lag and is recorded, never backfilled.
- **Failure handling.** An HTTP error, a size or schema change (compare against the 2017–18 column lists in the counts file), aborts the capture and records a refusal. A falling row count is recorded and flagged but does not abort. Nothing is ever overwritten.
- **Cost and rights.** About 30 to 40 small-file requests per season to GitHub, at least two seconds apart. Same private noncommercial scope as above.

## 7. Falsification and limits

- **Falsification (from #216).** No source here may be called contemporaneous unless captured before its origin. The 2017–18 through 2023–24 matchups, all hustle and all rim totals fail that test and are labeled retrospective. No strict as-of evidence exists yet; commit-dated 2025–26 snapshots are retrospective and Inferred. **A strict as-of variant of the defensive SPM is deferred until a prospective capture accumulates.**
- **Not established.** Whether the NBA revised values, or SportsDataverse reprocessed them; the first-publication time of any game; the EPM feature set; EPM was not used. The `role` field is a proxy. Rim and hustle availability by game is unknown. The 2026–27 schema is unverified.
- **Leakage.** No EPM output was read. No 2026–27 player or game value was read. `season_total_rate` refuses same-season or later totals.

## Approval requested

These are proposals for the maintainer. The agent did not enable, schedule or start any of them.

1. **Recurring capture.** Approve the weekly in-season capture in §6 (the three SportsDataverse assets, three release inventories and the Shufinskiy tree, about 7 GitHub requests per capture), run by a scheduler the maintainer chooses. This is the only route to a strict tier for 2026–27.
2. **Direct NBA access.** Confirm that no agent will request nba.com or stats.nba.com while `robots.txt` disallows `ClaudeBot`, `Claude-Web` and `anthropic-ai`, and that mirrors are the capture source. A manual capture by the maintainer under #214 is the alternative.
3. **Tiering for #221.** Approve running #221 on the retrospective paired cohort (matchups 2017–18 to 2025–26; season totals only for strictly later seasons), labeled retrospective. The 2025–26 commit-dated snapshots may be reported as a separate retrospective, commit-dated (Inferred) sensitivity; no result is called strict as-of until a prospective capture exists.
4. **Other aggregate families.** Decide whether to audit the SportsDataverse `player_tracking_rebounding` and `player_tracking_speeddistance` aggregates as candidate defensive features. They are inventoried only.
5. **Record.** If approved, add a decision to `docs/DECISIONS.md` that reopens ADR-0032's capture condition with this contract. No ADR is added by this audit.

## Reproduce

```sh
uv run python scripts/audit_defensive_tracking_refresh.py \
  --refresh data/raw/defensive-tracking-refresh-2026-11-29 \
  --prior data/raw/defensive-tracking-audit/2026-11-23 \
  --box-dir data/raw/historical-feed-audit/2026-11-23 \
  --box-2026 data/raw/2025-26/r1-v1/player_game_logs.parquet \
  --commits data/raw/defensive-tracking-refresh-2026-11-29/shuf-commits-matchups_2025.tar.xz.json \
  --output /path/to/new-counts.json --assets /path/to/new-assets.csv
```

The profiler refuses to overwrite its output. Its aggregate output is [`defensive-tracking-refresh-audit-counts-r2.json`](defensive-tracking-refresh-audit-counts-r2.json). The `data/` paths are private and not committed.

[issue]: https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/216
