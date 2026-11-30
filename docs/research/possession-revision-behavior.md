# Possession-source revision behavior after first publication

**Issue:** [#255](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/255), under [ADR-0048](../DECISIONS.md). **Date:** 2026-11-30. **Evidence class:** Experimental (measured on exposed 2025–26 data) and Original engineering (the monitor). Every claim is labelled **Documented** (a published source says it), **Inferred** (our reasoning from evidence) or **Experimental** (measured here).

**Scope.** ADR-0048 did not adopt a universal 48-hour finality rule. It asked for measurement first. This report measures how NBA play-by-play, liveData, shot detail and box scores change after a game's data first appear, using only permitted, already-public version histories. It also describes the approved metadata-only latency monitor and its proposed schedule, and gives the Bill Mill raw mirror's permitted use and lineage limits. The admission rule built on these results is a separate draft: [next-day admission proposal](next-day-admission-proposal.md) (DRAFT, NOT REGISTERED). No protocol, pin or frozen file is changed.

**Exposure.** Every value compared is from the exposed 2025–26 season. For 2026–27, the monitor read only dataset names, update times, sizes and digests (one manual capture, §5). No 2026–27 value was read. No request was made to any NBA host.

## Verdict

**Revisions that change scores were not observed in any second capture. Revisions that change possessions were rare. All but one were in shot detail, not in the play-by-play the build reads. Revisions do continue for weeks, mostly in shot-chart details.** The falsification clause of #255 is not triggered by these data. The evidence is a bounded sample, so the next-day tier stays a separately validated, versioned tier, never a final one.

| What was compared | Pairs of captures | Changed | Score changes | Possession-relevant changes | Latest change seen |
| --- | --- | --- | --- | --- | --- |
| liveData `edited` stamps, all regular-season games (§2.1) | 1,230 games, one capture each | edits ≤ 2.04 h after the last action; none later | n/a | n/a | 2.04 h |
| V3 play-by-play, Bill Mill bundle vs archive (§2.2) | 26 games, 13,262 actions | 0 games | 0 | 0 | none |
| Player box, Bill Mill bundle vs later Bill Mill logs (§2.2) | 555 appearances | 0 | 0 | 0 | none |
| Shot detail, consecutive archive refetches (§2.3) | 3,933 game pairs, 701,763 shots | 16 games, 30 shots (9 substantive) | 0 | 3 shot rows (0.08% of game pairs) | between ~617 h and ~975 h |
| Shot detail, playoffs (§2.3) | 60 game pairs, 10,146 shots | 2 games, 7 shots (names only) | 0 | 0 | n/a |
| liveData, archive vs Bentes (§2.4) | 620,080 actions | 60 actions in 27 games | 0 score fields | not attributable to timing | unknown |

**What this supports (Inferred).**
- **liveData.** In this archive, edits end within about 2 hours of the final action. That held for 52 games the archive captured within a day and for 902 it captured a week or more later (Experimental).
- **V3 and box.** No sampled game changed between a capture taken 0.3–2.2 h after the final action and one taken 8 h to 84 days later (22 games; the later times are archive mtimes, which are upper bounds). The sample is small: with 0 of 22, the 95% upper bound on the per-game rate of any V3 change in that window is about 14% (rule of three). It does not show that V3 never changes.
- **Shot detail.** It is the least stable feed early. 4 of the 52 game pairs whose earlier capture was under 24 h old changed substantively later (7.7%). That compares with 3 of 1,070 at 1–4 weeks (0.3%) and 0 of 2,529 when the earlier capture was at least 30 days old. One of the four was a shot row missing at about 13.5 h. V3 already had that shot.
- **Scores.** No score-affecting change appeared in any comparison.

## 1. Sources and what each can show

| Source | Version history | What it can show | Times |
| --- | --- | --- | --- |
| [Shufinskiy `nba_data`](https://github.com/shufinskiy/nba_data) git history of `nbastatsv3_2025`, `cdnnba_2025`, `shotdetail_2025` (8 versions each), and `*_po_2025` (2 versions) | Git commits | Shot detail: real refetches. V3 and liveData: append-only (Inferred, below), so one capture per game | Tar member mtime and commit time: **unverified, Inferred upper bounds** on when the archive fetched a game, and lower bounds on public availability |
| [Bill Mill](https://github.com/llimllib/nba_data) raw bundles, `nba/raw/stats/2026/playbyplay/<id>.json.gz` (26 exposed games) | One capture per game | A second V3 and box capture to compare with the archive's | `meta.time` in the upstream response (read as Eastern, §2.2) |
| Bill Mill `player_game_logs` 2025–26 (pinned snapshot) | One later capture | A second box capture | Snapshot retrieved 2026-11-28 |
| [Bentes](https://github.com/ramirobentes/nba_data) `pbp_regular_2026` (pinned C2 file) | None. Release assets are replaced in place (`created_at` = `updated_at`) | A second, separately processed copy of CDN liveData | Unknown |

**Why the V3 and liveData histories cannot show revisions (Inferred from the loader code; the archive does not document it).**
- The archive's loader ([`loading/utils.R` at `3acc402a`](https://github.com/shufinskiy/nba_data/blob/3acc402a03b9b1714ac74c4b7395b7ac40f47569/loading/utils.R)) checks `file.exists` for each game's per-feed file and skips games it already has. [`build_dataset.R`](https://github.com/shufinskiy/nba_data/blob/3acc402a03b9b1714ac74c4b7395b7ac40f47569/build_dataset/build_dataset.R) then concatenates the per-game files.
- The shot-detail function has the same skip for its per-team file (`utils.R:599`), yet shot detail is refetched each update (below). So the archive's maintainer must clear those files between updates, outside the published code, and the code alone does not show which files are kept.
- So we cannot tell whether a V3 or liveData game was refetched between versions. All 3,908 regular-season and 60 playoff game pairs had identical digests across consecutive versions (Experimental), which fits either "kept and appended to" or "refetched and unchanged". We treat these histories as giving no revision evidence either way.
- **Shot detail is different.** It is one season-to-date file per team, which must be requested again for each update to include new games. Consecutive versions are therefore refetches of every earlier game (Inferred from the new games each version adds; 571 game pairs were reordered without any content change, consistent with refetching).

**How long after the game the archive captured it (Experimental).**
- Measured from the game's last `timeActual` to the mtime of the first version containing it, which is an upper bound.
- 52 of 1,230 games were captured within 24 h (minimum 7.8 h), 101 within 48 h. The median was 303 h.
- The early ones are the last games before each update's cutoff, for example games of 18 March captured by 19 March 12:21 UTC.

## 2. Results

`scripts/revision_behavior.py` produced every figure below from the manifest in §6. It makes no network request.

### 2.1 liveData edit stamps, by how late the archive captured the game

| Archive capture after last action (upper bound) | Games | Max edit lag | Games with an edit after 1 h | After 3 h |
| --- | ---: | ---: | ---: | ---: |
| 0–24 h | 52 | 1.94 h | 10 | 0 |
| 24–48 h | 49 | 1.73 h | 11 | 0 |
| 48–168 h | 227 | 2.02 h | 75 | 0 |
| 168–720 h | 827 | 2.04 h | 189 | 0 |
| ≥ 720 h | 75 | 1.73 h | 7 | 0 |

- **Experimental.** The edit window does not grow with capture age. Games captured weeks later show no edit after 2.04 h.
- **Inferred.** If every liveData change updates `edited`, liveData was not edited after about 2 hours. That assumption is not documented. §2.4 compares the content with a separate capture.

### 2.2 V3 and box: two captures of the same game

- **Experimental.** All 26 sampled games are identical as ordered lists of exact text, in all 24 archive columns. That is 13,262 of 13,262 actions, keyed on `actionId`.
  - The sample: the archive's earliest-, median- and latest-captured game in each of its 8 update batches, plus the 3 games of #214.
  - Final V3 scores equal the bundle's box points in 26 of 26 games.
- **Player box.** The bundle's `boxscoretraditionalv3` matches the later pinned Bill Mill `player_game_logs` for all 555 appearances: team, plus-minus, free throws and points equal, minutes within 0.5 s.
- **Capture times.**
  - Bill Mill's `meta.time` is a time at which the NBA served this content. Read as UTC, 22 of 26 stamps fall 2.8–4.7 h *before* the game's last action. The offset tracks daylight saving: about 5 h before 8 March 2026 and about 4 h after it.
  - So we read `meta.time` as US Eastern wall-clock time despite its `Z` suffix (**Inferred**; the NBA does not document the field). Read that way:
    - 22 of 26 stamps fall 0.28–2.2 h after the last action;
    - the others fall at 11.3 h, 66.5 h, 105 days and 153 days.
  - The archive's captures fall 7.8 h to 2,009 h after the last action (upper bounds).
  - So 22 games compare a capture about one hour after the game with one taken 8 h to 84 days later (upper bounds), and none changed. 16 of those 22 later captures were at least 24 h after the game.
- **Lineups.** Every V3 substitution row is among the identical rows. So are the box minutes and plus-minus. No lineup change was seen.

### 2.3 Shot detail: consecutive season-wide refetches

**Regular season: seven transitions.** Bins use the age of the earlier capture, which is an upper bound.

| Earlier capture age | Game pairs | Shots | Games changed | Shots changed | Build fields changed | Possession-relevant | Score |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0–24 h | 52 | 9,324 | 4 | 4 | 2 | 1 | 0 |
| 24–48 h | 49 | 8,827 | 2 | 6 | 1 | 0 | 0 |
| 48–168 h | 233 | 41,534 | 3 | 11 | 1 | 1 | 0 |
| 168–720 h | 1,070 | 190,501 | 3 | 3 | 1 | 1 | 0 |
| ≥ 720 h | 2,529 | 451,577 | 4 | 6 | 0 | 0 | 0 |
| **All** | **3,933** | **701,763** | **16** | **30** | **5** | **3** | **0** |

Notes on the table:
- *Build fields* are the fields `pilot_inputs.shot_rows` reads: team, location and distance, or a row added or removed.
- *Possession-relevant* means a shot row added or removed, a team change, or a made-flag or shot-value change (Inferred rule). Shot detail carries no lineup.

**The 30 changed shots.**
- **21 are display-name changes only** (`PLAYER_NAME`), applied to every shot of a few players in later refetches. Some happened more than 30 days after the game. They change no ID.
- **The 9 substantive changes:**

| Game | Event | Earlier capture age | Change | Play-by-play at its single capture (Experimental) |
| --- | --- | ---: | --- | --- |
| 0022501006 | 524 | 9.5 h | clock and location | n/a |
| 0022501005 | 356 | 10.1 h | action type ("Alley Oop Dunk" → "Running Alley Oop Dunk") | n/a |
| 0022501209 | 686 | 13.5 h | **row added**: missed alley-oop layup absent at the first capture | V3 (≤ 13.5 h) already had it as a missed layup: the shot chart lagged the play-by-play |
| 0022500838 | 213 | 13.5 h | shooter changed (one player ID to another) | n/a |
| 0022500209 | 515 | 37.6 h | location | n/a |
| 0022500193 | 625 | 87.5 h | **row removed**: missed 3PT at 0.1 s in period 3 | V3 and liveData (≤ 87 h) have it as a missed 3PT jump shot. Inferred: later reclassified, plausibly as a heave |
| 0022500788 | 186 | 323 h | shooter changed | n/a |
| 0022500515 | 415 | 586 h | action type ("Running Dunk" → "Running Layup") | n/a |
| 0022500149 | 356 | 617 h | **row added**: end-of-half 3PT miss with a shooter | V3 has it as a team "Heave" with no player. Changed between about 26 and 41 days after the game |

**Playoffs.** One refetch transition (10 May → 17 July): 60 game pairs and 10,146 shots. There were 7 changes, in 2 games, all display names.

**How late (Experimental).**
- Substantive shot-detail changes appeared after earlier captures aged 9.5 h to 617 h.
- The latest happened between about 617 h and 975 h after the game.
- None changed a made flag or shot value. Two of the three added or removed rows were end-of-period attempts whose heave status changed.

### 2.4 liveData: the archive's capture vs Bentes's separate copy

- **Coverage.** 620,080 Bentes actions matched archive actions on `(game, actionNumber)`.
- **Two exclusions,** because Bentes transforms them (Inferred from its output):
  - substitution `subType` and description, since Bentes merges each out/in pair into "X replaced by Y";
  - 2,107 synthetic period-end rows numbered 9999.
- **Result (Experimental).** 60 actions in 27 games differ, out of 555,376 non-substitution actions:
  - clock in 38 actions, description in 24, `subType` in 6;
  - one `actionType`: violation vs turnover;
  - one `shotResult`: missed vs made free throw;
  - **no period or score field.**
- **Examples.**
  - "1 of 1" vs "1 of 2" free-throw numbering.
  - "technical" vs "double technical".
  - An offensive-foul turnover vs a lost ball.
  - Clock corrections across four consecutive actions of one game.
- **Where they fall.** 22 of the 60 are actions the archive's copy marks as edited more than 60 s after the action. That is 37%, against 15% of all actions. This fits one copy carrying a pre-correction state (Inferred).
- **Limit.** Bentes's capture time is unknown and its assets keep no history, so these differences cannot be dated. Some could change a possession, such as the violation vs turnover. They are reported, not attributed.

## 3. Answers to the acceptance questions

- **Which fields change after first publication?**
  - Shot detail: display names, shooter ID, action type, clock, location, and rare row additions or removals.
  - liveData: within about 2 h of the game, the in-game edits seen in `edited`. §2.4 lists the content differences between two copies.
  - V3 and box: none observed in 26 games and 555 appearances.
- **How often?**
  - Per game pair, substantive shot changes occurred in 9 of 3,933 (0.2%) overall and 4 of 52 (7.7%) when the earlier capture was under 24 h old.
  - V3 and box: 0 of 26.
- **How late?**
  - liveData edits: at most 2.04 h.
  - Shot detail: up to between about 26 and 41 days. There was no substantive change when the earlier capture was at least 30 days old; only display names changed.
  - V3: no change observed from about 1 h to a later capture 8 h to 84 days after the game (upper bounds), in 22 games.
- **Do possessions, lineups or scores change?**
  - **Scores:** never, in any comparison.
  - **Lineups:** never, in V3 and box.
  - **Possessions:** possibly, in 3 shot rows across 3,933 game pairs. At most one of these, the 87 h removal, plausibly reflects a play-by-play reclassification that V3 would also show. In the Bentes comparison, 1 action differs in a possession-relevant way (violation vs turnover), with no time attributable.

## 4. Limits (Inferred)

- **Commit and mtime times are not publication times.** They bound when the archive fetched a game from above. They are not NBA publication times.
- **V3 revision evidence is a sample of 26 games.** It bounds the rate only loosely (§Verdict). A metadata-only monitor cannot measure content revisions. A prospective measurement would need a permitted repeated capture of the same exposed or admitted game. Under ADR-0048 that means maintainer-operated capture or an approved mirror.
- **Shot-detail changes may include NBA reprocessing.** That includes heave reclassification, not only scorer corrections. Either way, a consumer would see them as revisions.
- **Bentes and Bill Mill share NBA lineage.** Agreement shows that two captures agree. It does not show that the upstream is correct (ADR-0044 T2, not T1).
- **The 2025–26 season only.** Behavior in 2026–27 may differ. That is why the monitor and the proposal's revision receipts keep measuring.

## 5. Metadata-only latency monitor (approved by ADR-0048)

`src/bil/latency_monitor.py` (stdlib only), tested by `tests/test_latency_monitor.py` with fixture fetches.

**What it records.** Each run observes 12 registered targets once:

| Target | Method | Kept |
| --- | --- | --- |
| Bill Mill `nba/metadata.json` | GET | dataset name → source, first and last season, `updated` |
| Bill Mill `stats/{game_rotations, team_game_logs, player_game_logs, game_events, schedule}/season=2027/data.parquet` | **HEAD** | `Last-Modified`, `ETag`, `Content-Length` |
| GitHub `llimllib/nba_data` `update.yml` runs | GET (API) | run ID, event, status, conclusion, created, started and updated times, head SHA |
| GitHub `ramirobentes/nba_data` releases `pbp`, `possessions`, `lineup_stats` | GET (API) | asset name, size, created and updated times, `digest` |
| GitHub `shufinskiy/nba_data` commits on `datasets/` and the `datasets` tree | GET (API) | commit SHA, time, first message line; file name, size, blob SHA |

**Exposure guard (tested).**
- `http_fetch` calls `check_target` before it opens any connection. `check_target` refuses:
  - a GET of anything but those metadata documents;
  - any data file except by HEAD;
  - any NBA host;
  - any non-HTTPS URL;
  - a HEAD to any host but `basketball-data.billmill.org`, or to any path but a `season=YYYY/data.parquet` partition;
  - a `.` or `..` path segment, or a `%` escape.
  - Hosts are compared in lower case without a trailing dot. `nba.com`, `nba.net` and `nba.cloud` and their subdomains are forbidden.
- **Redirects are refused, not followed.** The opener's redirect handler raises `FetchRefused`, so no request is ever sent to a redirect target (tested for 301, 302, 303, 307 and 308). The refusal is recorded as that target's failure.
- A HEAD response that carries a body aborts the run.
- Only allowlisted fields are kept. Metadata bodies are digested, never stored. So no 2026–27 value can be read or written.

**Receipts.**
- **Where.** `ROOT/receipts/<UTC date>/<HH>Z/{observations.json, manifest.json}`.
- **Immutable.** Each receipt is staged in a temporary directory, synced and renamed into place. Its files are then owner-read-only (0400) and its directory 0500. A rerun in the same UTC hour validates it and reports `unchanged`.
- **Tamper detection is SHA-based.** A receipt whose observations do not match the SHA-256 in its manifest is refused. The file modes only prevent accidents; a user who changes both files and the manifest digest is not detected.
- **Failures are recorded, not raised.** That covers timeouts, HTTP errors, refused redirects, invalid JSON and an unexpected metadata shape, each per target. A naive or non-ISO `updated` hint is kept but excluded from the lag and update-hour figures.

**Report.**
- **Run it with:** `python -m bil.latency_monitor ROOT report --out FILE`.
- **What it contains:**
  - per tracked item (a partition, a release asset, a dataset entry, a workflow run or an archive file), each distinct version with its published hint (`Last-Modified` or `updated_at`) and its first and last observation;
  - the observation lag;
  - the UTC hours of updates;
  - the current-season items;
  - whether any NBA `*_2026` Shufinskiy archive has appeared, which is the Stage R trigger.
- **Deterministic.** It depends only on the receipts, so identical receipts give identical bytes (tested).

**One manual capture (2026-11-30 15Z).**
- **Result.** All 12 targets returned 200, with no failures. Observations SHA-256 `50c15f40…ba525d03`. Rerunning in the same hour returned `unchanged`.
- **Bill Mill.** Its 2027 partitions show `Last-Modified` 12:45:59 UTC, after the 12:43 full run.
- **Bentes.** Its 2027 `pbp`, `possessions` and `lineup_stats` assets were updated at 12:48:18–12:48:24 UTC. #214 saw 14:08 UTC on 2026-11-29, so the daily time varies.
- **Shufinskiy.** Its newest `datasets/` commit is still `46488f0f` (2026-11-06, WNBA only), and no NBA `*_2026` archive exists.

### Monitor schedule (proposal; not installed)

- **Cadence.** Hourly at minute 35, local time, for exactly 14 UTC dates. `--until` is the last UTC date captured, inclusive, and the install script's default is the install date + 13.
- **Template.** `scripts/launchd/com.basketball-intelligence-lab.latency-monitor.plist`.
- **Staging.** `scripts/install_latency_monitor.sh` copies `src/bil/latency_monitor.py` from a pinned commit into `~/Library/Application Support/Basketball Intelligence Lab/latency-255/runtime/`. It renders the plist there and prints the `launchctl` commands. **It never copies into `~/Library/LaunchAgents` and never calls `launchctl`.** It was not run.
- **Coordination with #55.**
  - The `com.basketball-intelligence-lab.availability` job runs at minute 05, hourly from 09:05 to 22:05 local. The monitor's minute 35 never coincides with it.
  - The monitor reuses the #44 virtual-environment interpreter that #55 already uses, and needs only the standard library.
  - It writes to its own runtime folder.
- **Load.** 12 requests per run, 288 a day:
  - 6 to the GitHub API per run, 144 a day, well under the unauthenticated limit of 60 an hour;
  - 6 to Bill Mill's object store, 1 GET and 5 HEAD.
- **Resolution.** At least hourly. It catches Bill Mill's full runs (12:43 and 16:43 UTC) and Bentes's daily replacement within about an hour. Bill Mill's polling runs every 30 min overnight. A run that does not change a partition leaves its `Last-Modified` alone, so the polling runs that publish are still seen.
- **Exit.** launchd keeps firing the job hourly until it is booted out; nothing stops it automatically. Runs after `--until` are no-ops: they return `outside_capture_window`, make no request and write nothing. The lead then boots the job out and records the report.

## 6. Bill Mill raw mirror: permitted use and shared-lineage limits (ADR-0048 item)

**Documented facts.**
- **No license.** The repository [`llimllib/nba_data`](https://github.com/llimllib/nba_data) declares none (the GitHub API `license` field is null), and its README has no terms of use. By default that grants no reuse rights in Bill Mill's own code or compilation. It does not settle the rights in the underlying NBA statistics.
- **Public, query-ready data.** The README publishes the data openly from object storage, with instructions to `ATTACH` the catalog or read Parquet files by URL. It describes the data as "from stats.nba.com" and ESPN.
- **The raw mirror is documented as a bucket layout.** `nba/raw/<source>/<season>/...` holds "raw responses, gzipped" ([`docs/v2.md` at blob `19534425`](https://github.com/llimllib/nba_data/blob/main/docs/v2.md)). It is not offered as a product.
- **No robots policy.** `basketball-data.billmill.org/robots.txt` returns 403 (object-store AccessDenied).
- **How the bytes are obtained.**
  - `docs/v2.md` says scraping uses GitHub Actions "with the Tailscale exit node", which is needed "because nba.com and barttorvik.com block Azure IPs".
  - The pipeline uses `nba_api`, whose default headers mimic a browser (Inferred, #214 §1.5).
  - `update.yml` polls every 30 min from 19:05 to 11:35 UTC. Two full runs, at 12:43 and 16:43 UTC, refetch the last two days' play-by-play "for corrections".
- **Shared lineage (as `docs/v2.md` describes it; `rotations.py` itself was not read).** `pipeline/rotations.py` fetches each game's V3 play-by-play and box into `nba/raw/stats/<season>/playbyplay/<game_id>.json.gz` and builds `game_rotations` (C1) and `game_events` from them. It checks them against `player_game_logs`, which comes from the same publisher.
- **NBA terms.** NBA.com Terms §9 allow private, non-commercial use with attribution, and exclude comprehensive, regularly updated databases without consent (#214 §1.3).

**Inferred assessment.**
1. **Rights.** BIL's use would be private, non-commercial research with NBA.com attribution, the same posture as the Bill Mill box logs already pinned (`nba-stats-private-noncommercial-pilot`). The missing license means BIL may not redistribute Bill Mill files or derived compilations. BIL already redistributes nothing.
2. **Access control.** BIL would not bypass anything itself. But the mirror's bytes exist because the publisher routes around nba.com's cloud-IP block with browser-like headers. ADR-0048 forbids agents from bypassing crawler restrictions or access controls. Making the mirror a *standing* byte source for unexposed data would make BIL's pipeline depend on that circumvention. That is a maintainer judgement, not an agent one.
3. **Lineage.** If V3 comes from the mirror, then V3, box, the denominator and C1 all come from one pipeline, and C1 checks a separate implementation over the identical bytes (#214 §2.2).
   - **What C1 can still catch.** BIL's reconstruction errors.
   - **What it cannot catch.** Capture errors, truncation or a stale fetch in the mirror.
   - **A third limit.** Mirror bundles are first captures that are later overwritten or kept. §2.2 shows `meta.time` ranges from minutes to months after the game, so the version a bundle holds is not fixed by its URL.

**Recommendation (for the maintainer's decision).**
- **Approve exposed-season research use. Do not yet approve the mirror as a byte source for 2026–27 admission.**
  1. **Keep the current use.** Read-only, private use of raw bundles for exposed seasons (≤ 2025–26), for crosswalk and revision research such as #214 and this report, with NBA.com and Bill Mill attribution and no redistribution.
  2. **Before any 2026–27 use as a V3 or box byte source (Stage D, or next-day tier 1 in the draft proposal), require all of the following:**
     - (a) a maintainer decision that the IP-block routing is acceptable for BIL's purposes;
     - (b) written permission or terms from the publisher, which the maintainer would request; agents do not contact third parties;
     - (c) **a lineage rule:** for any game whose V3 or box bytes come from the mirror, C1 does not count toward R5 or R8 as an independent corroborator. T2 then requires C2 (Bentes, CDN lineage) agreement plus box reconciliation against a source outside the mirror. Otherwise the game is T3.
  3. **Pin by content, not URL.** Each bundle used is stored immutably with its `meta.time`, retrieval time and digest, because bundles are mutable.

## 7. Requests made and data written

**Requests: 73. None to NBA hosts.** Each is logged in `request-log.jsonl` with time, status, bytes and SHA-256, except the 12 monitor requests, whose receipt is the log.

**Final URLs.** Each of the 49 successful direct GETs also logs its `final_url` after redirects, and all 49 equal the requested URL, so no redirect was followed. The `robots.txt` 403 and the 11 `gh` calls have no final URL logged. Future request logs should record `final_url` for every request. The monitor needs no such field: it refuses redirects, so a recorded response always comes from its checked target.

| Host | Count | What |
| --- | ---: | --- |
| `api.github.com` (through `gh`) | 11 | Commit lists for the six 2025–26 files; trees (root, `build_dataset`, `loading`); Bill Mill and Bentes repository metadata; Bill Mill README and `docs/v2.md` |
| `raw.githubusercontent.com` | 26 | 21 older blobs of the three regular-season feeds; 2 older playoff blobs; `build_dataset.R`, `load_data.sh`, `utils.R` |
| `basketball-data.billmill.org` | 24 | 23 raw bundles of exposed 2025–26 games; `robots.txt` (403) |
| Monitor capture (2026-11-30 15Z) | 12 | §5 targets: 6 to the GitHub API, 1 GET and 5 HEAD to Bill Mill |

**Data written.** Everything is in the main checkout's gitignored `data/raw/`. Nothing is committed.
- **`data/raw/revision-behavior-2026-11-30/` (97 MB).**
  - The request log and the commit lists.
  - `shufinskiy/` (23 older archive versions).
  - `billmill/` (26 bundles, 3 of them copied from #214's rehearsal).
  - `permitted-use/` (README, `docs/v2.md` and repository metadata).
  - `manifest.json`.
  - Reports `revision-report*.json`. The final one is `revision-report-r5.json`, SHA-256 `66d6a77d…ca3269`. r1–r4 are earlier iterations of the same script.
- **`data/raw/latency-monitor-255/`.** One receipt (`receipts/2026-11-30/15Z`) and its report.

**Reproduce:**

```sh
uv run python scripts/revision_behavior.py \
  --manifest data/raw/revision-behavior-2026-11-30/manifest.json \
  --out REPORT.json
```
