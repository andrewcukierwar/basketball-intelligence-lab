# Local origin refresh (#142)

`bil.refresh` builds one Expected Impact snapshot per origin date from pinned inputs. It is the first piece of the #43 local refresh. It is **replay-only**: it reads the pinned 2023–24 and 2024–25 inputs and refuses any origin outside those seasons or on/after 2025-07-01. Per-origin source revisions (#143) are described below. Live capture, incremental checkpoints (#144) and failure drills (#145) are separate issues.

## Commands

```sh
uv run python -m bil.refresh build RAW PROCESSED ROOT --origin 2024-01-15 [--origin ...]
uv run python -m bil.refresh verify-frozen RAW PROCESSED ROOT
```

- **`build`** prints one JSON line per origin: `artifact_id`, `created` and `path`.
- **`verify-frozen`** refreshes the #36 block cutoffs and compares the results with the published `issue-36-v1` ratings. It exits nonzero unless every cutoff has the same players and a maximum gap of at most 1e-6.
- **`ROOT`** should be under `data/` (for example `data/interim/refresh-<run>`), so artifacts are never committed.

## What one refresh does

The model is the #36 configuration:

- the `W2` window and context offset;
- 8,000/8,000 penalties;
- the locked `final_contiguous_fit.json` SPM;
- box logs from the preceding and current season.

Every input is dated strictly before the origin. `expected_impact.prepare` raises otherwise.

The output is a #135 as-of rating artifact (`ratings.csv`, `ei-ratings-as-of-v2`) with a `manifest.json` recording:

- the input digests: row-set manifests, box-log pins, SPM fit, addendum;
- the parent IDs: SPM fit and penalty selection;
- the configuration;
- the snapshot ID, coverage and eligibility audit;
- the code commit and clean-tree flag, which are informational.

## Identity, idempotence and atomicity

- **Identity.** The artifact ID is the SHA-256 of the origin, input digests, parent IDs and configuration. The code commit is not part of it, so a code change that leaves outputs unchanged does not create a new artifact.
- **Idempotence.** If `ROOT/<origin>/<artifact_id>/` exists and its manifest and ratings digest agree, a rerun returns `created: false` without fitting or writing. If the directory exists but is inconsistent (missing manifest, other ID, ratings digest mismatch), the refresh refuses and does not overwrite.
- **Atomicity.** Writing happens in a dot-prefixed staging directory beside the target. The files are fsynced, then a single `rename` publishes the directory.
  - A run interrupted by an exception removes its staging directory and leaves no artifact.
  - A killed process or a power loss can leave a `.<id>.staging-*` directory. It is never read as an artifact and can be deleted.
  - On macOS, `fsync` does not flush the drive cache (`F_FULLFSYNC` would). Power-loss durability there is best effort, and a damaged manifest is refused, never repaired.
- **Code changes.** The identity covers the module `VERSION`, not the model code, so a code change that changes outputs must bump `VERSION`. Otherwise a rerun returns the earlier artifact.

## Verification (2026-11-27)

`verify-frozen` reproduced all 10 #36 block snapshots of 2023–24 and 2024–25 against `issue-36-v1`:

- **Roster ratings.** The maximum absolute gap was 0.0, and every refreshed player was in the published export.
- **Off-roster players.** The published export (v1) lists every globally indexed player, 926 per cutoff. The v2 roster keeps only eligible players. The 2,077 published player-cutoffs off the v2 roster all equal the artifact's explicit cold prior, with a maximum gap of 0.0, as #135 specifies.
- **Runtime.** Loading plus the 10 refreshes took 6.7 s, with a peak resident set of 1.9 GiB.
- **Rerun.** A rerun at 2023-12-01 was a no-op.

The command exits nonzero if any cutoff fails these checks at 1e-6.

## Source revisions per origin (#143)

`bil.refresh_sources` resolves one immutable revision per game for each origin. The refresh records that resolution:

- **`sources.json`** in the artifact lists every selected game: `source:game_id` → revision, content SHA-256, capture.
- **The manifest** records a `source_resolution` summary: mode, cutoff, counts, exclusion reasons and digest.
- **The artifact identity** includes the resolution digest.

The digest covers only the selected revisions, not the exclusion counts, because later games change those counts.

### Timing fields the pinned sources actually carry

| Source | Official date | Finish time | Finality | Availability |
| --- | --- | --- | --- | --- |
| NBA.com box-log snapshot | `game_date`, the Eastern official date | Not recorded | No per-game flag | `retrieved_at` of the player and team logs in `snapshot.json`, a capture bound |
| Possession row set (pilot) | `game_date` | Not recorded | `complete` in the pilot `game_stream` table | `available_at` in the pilot `game_stream` table, the latest `retrieved_at` of its sources and a capture bound. It reaches model rows as `stream_available_at` |

The loaded possession rows keep neither the pilot `complete` flag nor `available_at`. The box logs are believed to list only completed games, but that is **Inferred**, not recorded. Both adapters therefore leave finality unknown, which only retrospective resolution accepts.

A **capture** is one pinned retrieval of a source. A game's revision increases whenever a later capture shows different content.

### Rules

- **Cutoff.** The cutoff of origin `D` is midnight Eastern at the start of `D`.
- **`strict_rolling`.** For live captures:
  - A revision is visible only if its capture was retrieved **strictly before** the cutoff. The game's latest visible revision is used.
  - The game must have an official date before `D`, and must have finished before the cutoff.
  - **Finality.** Only content the source marks final is a revision. A capture of a game in progress never enters, and a game whose captures never show final content is refused (`never_final`).
  - **Conservative finish rule:** with no recorded finish time, final content is taken as finished no later than the capture that first showed it.
  - **Corrections.** A correction captured after the cutoff never enters that origin, but enters the first origin after its capture.
  - **Late games.** A game that ends after Eastern midnight keeps its official date. It enters at the first origin after the capture that shows it.
- **Refusals.** These games are refused and counted, never guessed:
  - a game in any capture with no retrieval time (`availability_unknown`);
  - a game in any capture with unknown finality (`finality_unknown`);
  - a non-UTC time, or a recorded finish later than its capture (`time_ambiguous`);
  - a missing official date (`played_date_unknown`);
  - official dates that disagree across captures (`played_date_ambiguous`).
- **Order and retractions.** Captures of a source must be in retrieval order. A game absent from a later capture keeps its earlier revision: captures may be partial, so absence is not a retraction.
- **`retrospective`.** For the pinned 2023–25 replay. Every replay snapshot was captured after its season, so strict resolution would select nothing at any in-season origin. Retrospective resolution:
  - requires exactly one capture per source, and does not ask for finality;
  - selects games whose official date is before `D`, which is the #36 rule.

### Limits of retrospective pins

A retrospective pin shows each game as of its post-season capture. Any correction published between the game and the capture is therefore in every origin's inputs, including origins before the correction existed. This cannot be undone from one capture. It applies to every #35 to #42 result, and is why confirmatory refresh claims need live, strictly resolved captures. The replay refresh refuses `strict_rolling`: assembling inputs from several captures belongs with live capture, in the rest of #43.

The identity still includes the whole-season pin digests, so re-versioning a pin changes every origin's ID, as in #142. This is conservative: it can create a new artifact without need, but never reuses a stale one.

### Verification (2026-11-27)

`verify-frozen` with resolution reproduced all 10 #36 block snapshots, with roster gap 0.0 and cold gap 0.0. For example, the 2024-02-01 origin resolves 5,329 games and excludes 3,797 on or after `D`. The resolution added about 0.3 s, for 7.0 s in total and a peak of 1.9 GiB. `sources.json` is about 0.9 MB per origin.

## Checkpoints, late revisions and capacity (#144)

### Checkpoints

`refresh_origin(..., checkpoints=STORE)` saves the fitted state of each origin. The state is the window row indices and weights, the context fit, the priors and box-history flags, and the player effects, intercept and exposure.

- **Reuse.** A later refresh of that origin reuses the state only when the stored identity (version, origin, input digests including the source resolution, parents and configuration) and the state digest both match exactly. Otherwise it refits and overwrites the checkpoint.
- **Size.** The per-loaded-row prior offset is recomputed from the priors on load, so a checkpoint is bounded by the window, not the row set.
- **Retention.** Checkpoints of the latest 14 origins are retained by default (`CHECKPOINT_RETENTION`).

Warm builds repeat cold computations exactly, so warm and cold artifacts are identical. An approximate rolling update of the solver, such as decaying the normal equations from day to day, was rejected: it cannot give bit-identical artifacts, and a full refit already costs well under a second. Most incrementality therefore comes from idempotent artifacts: a daily run computes only the origins not yet published.

### Late revisions

If an origin already holds a valid artifact with a different ID, the refresh appends a record to `ROOT/<origin>/revisions.jsonl` and raises `RevisionConflict` without publishing. The record holds:

- the previous and new IDs;
- the input digests that changed;
- the counts of games with changed content, recaptured with unchanged content, added and removed, with examples.

`--accept-revision` publishes the new artifact beside the old one, and that is recorded too. Nothing is overwritten.

### Capacity budget (registered before the #144 measurement run)

**Workload.** A daily replay of every origin from 2025-01-01 to 2025-01-31, plus the weekly 2024–25 plan from #129 (1 October and every Monday through the last game). It runs in two passes:

1. **Cold:** fresh artifact root, no checkpoint reuse, checkpoints written.
2. **Warm:** fresh artifact root, reusing pass 1's checkpoints, with retention set to cover the workload.

It also runs one **cold daily job**: a fresh process running `bil.refresh build` for one new origin (2025-02-03), which loads, resolves, fits and publishes. A **late-revision drill** alters one pre-origin game's captured content at a published origin.

**Pass criteria.** These are fixed before the run:

| Check | Budget |
| --- | --- |
| Warm/cold equality | Every workload origin has the same artifact ID and byte-identical `ratings.csv` in both passes. |
| Peak resident memory | At most 4 GiB, for the capacity process and for the daily job. |
| Per-origin refresh, in process | At most 5 s at the maximum. |
| Cold daily job, wall clock (compute freshness) | At most 120 s. |
| Checkpoint store at default retention | At most 500 MB (14 × the mean checkpoint size). |
| Late-revision drill | Refused, recorded with the altered game, and the original artifact untouched. |

**Supported cadence.** Daily if every row passes. The weekly cadence is reported for comparison. Replay measures only compute freshness. Live freshness adds the wait for source captures after the last game, which replay cannot measure.

### Capacity results (`refresh-capacity-issue-144-v2`, 2026-11-27)

This run was made once, from a clean tree at `9494ce7`, after the review fixes. The first run (`-v1`, at `3d645b8`) passed the same checks with near-identical numbers. It was superseded because the runner did not yet assert warm reuse, and it extrapolated the retained store size instead of measuring it. Outputs are under `data/interim/refresh-capacity-issue-144-v2`.

**Workload.** 65 distinct origins:

- 31 daily origins in January 2025;
- 38 weekly origins, 2024-10-01 to 2025-06-16;
- 4 Mondays shared between the two.

| Check | Budget | Measured | Pass |
| --- | --- | --- | --- |
| Warm/cold equality | All origins identical | 65 of 65 with the same artifact ID and byte-identical ratings | yes |
| Warm reused, cold computed | Every origin | Every warm origin reused its checkpoint, and every cold origin computed | yes |
| Peak resident memory | ≤ 4 GiB | 2.08 GiB (capacity process); 1.76 GiB (daily job) | yes |
| Per-origin refresh, maximum | ≤ 5 s | 0.58 s | yes |
| Cold daily job, wall clock (compute freshness) | ≤ 120 s | 3.9 s | yes |
| Checkpoint store at retention 14 | ≤ 500 MB | 9.9 MB, measured over the latest 14 origins (0.70 MB per checkpoint) | yes |
| Late-revision drill | Refused and recorded | Refused. Recorded one changed game (`box_logs/2024:0022400001`, input `source_resolution`). The original artifact was untouched | yes |

**Supported compute cadence: daily.**

**Per-origin cost.**

| Pass | Mean | Maximum | Includes |
| --- | --- | --- | --- |
| Cold | 0.52 s | 0.58 s | Prepare, fit and checkpoint save |
| Warm | 0.06 s | 0.08 s | Checkpoint load and publish |

The daily job (3.9 s) is about 70% input loading (2.7 s). A weekly cadence costs the same per refresh with 7 times fewer refreshes. Neither is near the budget.

**Freshness.** Replay measures compute freshness only: seconds from job start to publish. Live freshness adds the wait for final captures after the night's last game, which replay cannot measure. Daily is therefore supported for **compute**; live capture latency is for #44 to measure.

## Failure outcomes, drills and recovery runbook (#145)

### Outcome log

`build` loads the inputs once, then refreshes each origin. It writes one record per origin to `ROOT/_outcomes.jsonl` and continues after ordinary errors. It exits nonzero if any origin failed to complete. On an interrupt (`KeyboardInterrupt`, or `SystemExit` from a signal handler), it records what happened and marks the remaining origins as `skipped` before stopping.

| Field | Content |
| --- | --- |
| `at` | UTC time of the record |
| `origin` | The requested origin |
| `outcome` | `published`, `unchanged`, `refused`, `unconfirmed`, `skipped` (after an interrupt) or `retired` |
| `stage` | Refusals use `load`, `origin`, `parent`, `calibration`, `sources`, `revision` or `publish`. Unconfirmed outcomes use `publish_sync` or `revision_log` and include the artifact ID. |
| `error`, `reason` | The exception class and message |
| `inputs` | The loaded input digests, on refusals and publications. For a refused load, the requested sources: raw and processed roots, addendum path and SHA-256, row-set pins and calibration |
| `artifact_id`, `checkpoint`, `path` | For publications |

**Pre-fit checks.** Every refresh checks before fitting that:

- the SPM parent is dated strictly before the origin (`parent`);
- an optional #136 calibration (`--calibration DIR`) passes `load_calibration` at the origin (`calibration`).

**Calibration as a parent.** An eligible calibration becomes a parent: its SHA-256 is in the artifact identity and its fit cutoff is in the manifest. Refreshes with and without a calibration are therefore different artifacts.

### Drills (`refresh-drills-issue-145-v3`, 2026-11-27)

`python -m bil.refresh_drills RAW PROCESSED OUT` was run once from a clean tree at `339d156` after the review fixes, in 7.4 s. Each drill uses its own root. A refusal drill passes only if all of these hold:

- the last outcome record is a refusal at the expected stage;
- the reason contains the expected cause (for example "unexpected input digest" or "differs from the pin");
- the record carries the origin and inputs;
- no artifact or staging directory remains.

Earlier runs: `-v1` recorded no inputs for load refusals, and `-v2` accepted any load failure for two drills. Both were superseded.

| Drill | Injected failure | Outcome | Pass |
| --- | --- | --- | --- |
| Baseline | None. 2025-01-15 with the #136 calibration | Published. The calibration `d7d2f613…` is a parent, with fit cutoff 2024-07-01 | yes |
| Mismatched pin digest | The 2024 box-log pin SHA-256 is reversed in a copy of the addendum | Refused at `load` (`ValueError`, unexpected input digest of `snapshot.json`) | yes |
| Missing pin | The 2024 box-log snapshot name points to a missing directory | Refused at `load` (`FileNotFoundError`) | yes |
| Late parent fit | The SPM origin is set to the refresh origin | Refused at `parent` (`RefreshError`, late parent) | yes |
| Failed row-set check | The 2024–25 row-manifest pin is set to zeros | Refused at `load` (`ValueError`, manifest differs from the pin) | yes |
| Ineligible calibration | The #136 calibration at origin 2024-01-15 | Refused at `calibration` (`LineageError`, fit cutoff follows the origin) | yes |
| Interrupted publish | Writing ratings raises midway | Refused at `publish` (`OSError`) with nothing left. A rerun published the baseline artifact ID | yes |
| Rollback | A revision with offense ridge 9,000 is accepted, then retired | `current` moved to the revision, then back to the original, which is byte-identical to the baseline | yes |
| Cold rebuild | New root, no checkpoints | Same artifact ID and byte-identical ratings as the baseline | yes |

### Recovery runbook

**Daily run.**

```sh
uv run python -m bil.refresh build RAW PROCESSED ROOT --origin YYYY-MM-DD [--calibration DIR]
```

Check the exit code, then read the new lines of `ROOT/_outcomes.jsonl`.

**Refusal by stage:**

- **`load`.** A pin digest, a missing file or a row-set check failed. Restore the pinned file from the raw capture, or re-capture into a new snapshot directory with a new pin. Never edit a pin to match changed data.
- **`parent`.** A fitted parent is not dated before the origin. Use a parent fit with an earlier origin.
- **`calibration`.** For origins before the calibration's fit cutoff, run without `--calibration` or use an earlier calibration. A tampered calibration must be rebuilt by `bil.models.calibration_lineage`.
- **`sources`.** The source resolution was refused, for example `strict_rolling` on replay pins (#143).
- **`revision`.** Read `ROOT/<origin>/revisions.jsonl`. Accept a real correction with `--accept-revision`, or fix the input that changed. An `inconsistent` record means an existing artifact fails its own manifest: retire it, never edit it.
- **`publish`.** Rerun the same command. A refusal at this stage happened before the atomic rename. A kill or power loss can leave a `.<id>.staging-*` directory, which is safe to delete.
- **`publish_sync`.** The complete directory was renamed into place, and the sync was interrupted or failed. Rerun to verify the artifact and sync the directory. If it was a revision and its publication record is absent, retire it before retrying. Use a fresh root if you need to rebuild and retire the same ID again.
- **`revision_log`.** The complete artifact reached disk, and the publication record could not be confirmed. Inspect the log and validate the active artifact with `current`. If the publication record is absent, retire the artifact before retrying.

**Resume.** Rerun the same command. Published origins are no-ops (`unchanged`), and checkpoints make rebuilds of lost artifacts cheap.

**Roll back to the last good artifact:**

```sh
uv run python -m bil.refresh retire ROOT --origin YYYY-MM-DD --artifact ID --reason "..."
```

Pass the full lowercase artifact ID. This moves the artifact to `ROOT/_retired/<origin>/` and records it in `revisions.jsonl` and `_outcomes.jsonl`. Inconsistent artifacts can be retired too. An occupied retirement destination is preserved.

Consumers read `bil.refresh.current(ROOT, origin)`:

- **No artifact.** It returns `None`.
- **Current artifact.** It returns the most recent active publication named in `revisions.jsonl`, or the original publication if no active revision remains.
- **Refusals.** An inconsistent artifact, unreadable revision log, or a revision without a publication record makes the origin unreadable until recovery. This also applies when the unrecorded revision is the only artifact left.

**Rebuild cold.** Build into a new root with `--no-checkpoints` and compare artifact IDs with the old root: identical inputs and code version give identical IDs. A `VERSION` change, such as v3 (#144) to v4 (#145), gives every origin a new identity. Rebuild it into a new root: in an existing root, the guard refuses it as a revision. For the #36 block cutoffs, `verify-frozen` checks values against the published export.

**Measured capacity (#144, `-v2`).**

| Measure | Value |
| --- | --- |
| Cold daily job | 3.9 s wall at 1.8 GiB |
| Per-origin refresh | At most 0.6 s |
| Checkpoints at retention 14 | 9.9 MB |

**Single writer.** Run one refresh per `ROOT` at a time. The artifact directory and audit logs commit separately. After a kill or power loss, use `current` and inspect both logs and `_retired` before retrying.

### Hand-off notes for #44 (daily shadow test)

- **What to consume.** Read `current(ROOT, D)` per origin. The manifest carries everything the receipt must timestamp: input digests, source resolution digest, parents (SPM, penalty selection, calibration), configuration, code commit, and `sources.json` with per-game revisions. `ratings.csv` carries the snapshot ID.
- **What is not built.**
  - The refresh is replay-only. It refuses origins on or after 2025-07-01 and outside 2023–25, and refuses `strict_rolling`.
  - A prospective shadow run needs live captures with finality and availability. That means loading the pilot `game_stream.complete` and `available_at`, or capturing box logs with a completion check.
  - It also needs multi-capture input assembly, and a registered extension of `check_origin` for the prospective season.
- **What to measure.**
  - Live freshness: capture latency after the last game plus the 3.9 s compute.
  - Drift and alerts.
  - Coverage against the registered denominator, reconciled from `_outcomes.jsonl` (missed origins, retries, refusals) and `revisions.jsonl` (late revisions).
- **Independent receipts.** Artifact IDs and outcome records are produced by the same process. #44's independent timestamping must hash `manifest.json` and `ratings.csv` into an external receipt before outcomes mature.
- **Rollback during an injected failure.** This is exercised here on replay. #44 repeats it live, with backup and restore of `ROOT`.

## Source latency monitor (#255)

`python -m bil.latency_monitor ROOT capture [--until DATE]` (`--until` is the last UTC date captured, inclusive; later runs are no-ops) records, once per UTC hour, when the corroboration and archive sources update.
- **Metadata only.** It reads Bill Mill `metadata.json`, sends HEAD requests for the current-season partitions, and reads GitHub API metadata for Bill Mill workflow runs, Bentes release assets and the Shufinskiy `datasets/` tree. It never reads a data value and never contacts an NBA host (ADR-0048). Every target is checked before any request, and redirects are refused rather than followed.
- **Receipts.** Each run writes a read-only receipt under `ROOT/receipts/<date>/<HH>Z/`. A rerun in the same hour reports `unchanged`. Tampering is detected by the SHA-256 in the receipt's manifest.
- **Report.** `report --out FILE` derives version timelines and observation lags deterministically from the receipts.

The design, the proposed launchd schedule (hourly at minute 35, staggered from the #55 job) and the staging script `scripts/install_latency_monitor.sh` are in [possession revision behavior §5](research/possession-revision-behavior.md#5-metadata-only-latency-monitor-approved-by-adr-0048). The script never installs or loads the job.

## Mac mini launchd audit, 2026-12-10 (#483)

All six collectors were installed and loaded in the GUI launchd domain. They
were idle between runs and each reported last exit code 0. The times below are
Eastern and come from the installed schedule, stdout and capture receipts.
The six stderr logs were empty at inspection.

| Collector | Latest run | Coverage since first regular capture |
| --- | --- | --- |
| Availability | Dec 10 15:05 | Dec 4 15:05–18:05 windows missing. Other hourly windows from Nov 28 09:05 through the audit have receipts. |
| Latency monitor | Dec 10 14:35 | Dec 4 14:35–18:35 windows missing. Other hourly windows from Nov 30 15:35 through the audit are recorded. |
| Postgame | Dec 10 03:30 | All nine daily GitHub runs from Dec 2–10 issued receipts with six entries and zero failures on Dec 10. |
| Pregame rosters | Dec 10 11:00 | Dec 4 16:30 window missing. Four scheduled captures on Dec 2–3 reported a CDN scoreboard 403. Dec 10 11:00 had three entries and zero failures. |
| Mirror roster | Dec 7 15:35 | Nov 30 and Dec 7 Monday receipts, both with zero failures. |
| Mirror tracking | Dec 7 15:50 | Nov 30 and Dec 7 Monday receipts, both with zero failures. |

The Dec 4 gap spans three GUI-domain collectors. The host rebooted at 14:19
and user-session activity is visible again at 18:51, consistent with the
missing windows. Both weekly jobs have fired twice, clearing the Nov 30
single-run observation. The four scheduled mirror receipts rehashed correctly
with every object and receipt at mode `0444`. The Dec 7 roster and tracking
manifest SHA-256 prefixes were `d1e08d9b71ae` and `0bfcb21b624a`.

The November 29 Mac mini rehearsal recorded HTTP 403 on both NBA CDN
`liveData` play-by-play and box-score paths. The December 1 operator capture
also recorded HTTP 403 on CDN scoreboard and schedule. The loaded postgame
job uses `postgame-github` and the Dec 10 receipt confirms
`silver_preliminary` remains the fallback. Current CDN reachability is
unverified. The audit used the saved request logs and made zero NBA requests.

The repository's weekly mirror adds the [league-dashboard
inventory](data-sources.md#weekly-sportsdataverse-mirror-483). The installed
jobs use a maintainer-operated runtime copy, which the audit left intact.

### Expanded mirror runtime, 2026-12-11

The maintainer reinstalled both mirror jobs with
`scripts/install_mirror_capture_launchd.sh` on Dec 11 at 14:31 Eastern. The
installed runtime `mirror_capture.py` is byte-identical to the repository
copy. A tracking capture ran immediately after the reinstall,
`20261211T193143Z-tracking+shufinskiy-p55395`. `load_mirror_capture`
verifies it: 22 assets, zero failures, all 14 league-dashboard assets
present, and every object and the manifest at mode `0444` (manifest SHA-256
prefix `a2dbb5b4b6d4`). The capture also holds `game_matchups_2027.parquet`
with 68,303 rows. Earlier tracking receipts carry the same 2026–27 file from
Nov 30 onward.

The jobs keep their Monday schedule: roster at 15:35 and tracking at 15:50
Eastern. The first scheduled runs with the expanded runtime fired on Dec 14.
`load_mirror_capture` verifies both:

- `20261214T203505Z-roster-p11902`: 2 assets, zero failures, manifest
  SHA-256 prefix `c03d7dfb4b36`.
- `20261214T205005Z-tracking+shufinskiy-p13474`: 22 assets, zero failures,
  all 14 league-dashboard assets, manifest SHA-256 prefix `56c642d58a0b`, and
  `game_matchups_2027.parquet` with 71,052 rows.

Every object and both manifests are at mode `0444`.

The latency monitor completed its 14-UTC-date window, which ADR-0049
approved, on 2026-12-13 as planned. The job stays loaded, but runs after its
`--until` date are no-ops. ADR-0049 tied the ADR-0040/0041 finality
amendments to this window and a qualified byte route. ADR-0051 later
activated three-tier next-day finality without waiting for it, so the
monitor's `report` output is descriptive and gates no decision.

# Nightly runner for 2026-27 (#865)

`bil.live.run` turns yesterday's results and the newest injury reports into the [exports](live-exports.md) that dashboards read.
The maintainer approved installing it on December 23, 2026 ([ADR-0112](DECISIONS.md)). The model it runs is #864's choice.

## Commands

```sh
export PYTHONPATH=src
python -m bil.live.run tick    --config FILE   # does whatever is due; the scheduled job calls this
python -m bil.live.run nightly --config FILE   # full build for today
python -m bil.live.run refresh --config FILE   # newest injury reports on today's build
python -m bil.live.run status  --config FILE   # exit code 1 if anything is late or broken
python -m bil.live.run replay  --folder RUN --output NEW   # --fresh also ignores the night before
```

`--day`, `--now` and `--capture DIR` run a past day from stored files. Steps refuse uncommitted changes under `src`.

## What a day looks like (New York time)

| When | What |
| --- | --- |
| 8:08 | `tick` starts the main build. If the source still lacks any of yesterday's games, it waits quietly and looks again every half hour, so that a late file is used at once |
| 14:08 | The fallback. The sources have updated between 7:30 and 13:50, so a build that has not finished by now is late: `tick` alerts, and gives it three new tries even if the morning's failed |
| After each nightly build | Old runs lose their large files (see Disk below) |
| After each hourly injury report (:05), until the last tip-off | `tick` refreshes every game of the day |

- Each game only uses reports that were both printed and retrieved at least 30 minutes before its tip-off, even if a run is later.
  The daily source file has no retrieval times, so its rows count from the time printed on them.
- The source's list that links league and ESPN game numbers updates later than the results. Finished games it lacks are matched on date and teams (`games_matched_here` in `season/extension.json`).
- After every run, `tick` has the export signed (`witness`) and rebuilds [the site](site.md), if `<output>/library` is there. The next tick repeats whichever failed. It asks for every signature of the day that is missing, also of exports that newer ones have replaced, and does so before it starts a new run. A command with `--day` or `--now` never asks for one.
- Before each site build it refreshes the two outside comparisons (`impact_bench` and `track_market`, see the [site guide](site.md#against-the-betting-market-895)). They contact `hoopimpactbench.org` and GitHub. A failure is only noted in `live.log`.
- On a day without games nothing new is published, and the site keeps the last edition.
- **`<output>/live.log` tells the story in plain lines**, in New York time: starts, waits, finishes, signatures, site rebuilds and alerts.
- After every `tick`, also when nothing was due or a build failed, the job checks what is published. Only a quiet wait for a late source skips this. A new problem adds one line to `alerts.jsonl`, and one that repeats adds no more; `health.json` holds the current list.
- The report store captures once an hour, so a 7:00 game uses the 6:00 report. Past-season tests could use the 6:30 one.
- Early games are the weak spot: the sources updated between 7:30 and 13:50 on the days checked, so a noon game can come too early.

## Steps

`season` (download, build, checks, today's games, reports) → `ratings` (#684) → `shared` (minutes and context) →
`prepare` (BIL-Joint's ratings), `v10`, `minutes`, `played` → `joint`, `totals`, `impact` → `attribution` (play credit), `whatif`, `outlook` (rest of season), `playout` (season simulation, after `prepare`) and `downstream` (lines, simulator) → `props` (draws for player chances) → `export`. `replays` (finished games, forecast after every play) needs `joint` and `totals`.
`prepare` continues the rating filter from the last night's `filter.pkl`. If an old game was corrected it goes back to the start of the season, and if
the code, settings or an earlier season changed it starts over, which takes about half an hour. `continued_after` in `steps/prepare.json` says which.
A refresh clones the night's season folder, swaps in the new reports and repeats all but `season`, `ratings`, `prepare`, `impact`, `attribution`, `outlook`, `playout` and `replays`.

## When it stops itself

Nothing is published and the last good export stays in place when:

- the transactions page was last captured over 36 hours ago, at the nightly build or at a refresh;
- for a refresh: the night's export, receipts, download or files changed, or other code made them;
- the source lacks a finished game's score, box scores or play-by-play;
- a possession, schedule or table check fails, or a row from the last build has disappeared;
- a model misses any of its sealed 2021-22 to 2025-26 forecasts by more than 0.000001 (totals: 0.0001);
- a game is missing, or a forecast is outside plausible limits;
- a step takes over an hour.

Corrected stats in old games are normal. They are used, and counted under `revisions` in `steps/season.json`.
An unreadable injury report is skipped and listed under `captures_skipped`; an old or missing report does not stop an export, because mornings never have one. Each game's `reports_current` says so, and an alert follows
when a game starts within an hour and its own report is missing or over two hours old.

## Recovery

Every failure adds a line to `<output>/live.log` with the failed step, and each new one also to `<output>/alerts.jsonl`. Its full log is `<output>/runs/<day>/<run>/logs/<step>.log`.

| Problem | What to do |
| --- | --- |
| `source not complete` after 14:00 | Check the named games. If one was postponed and will never have data, run `nightly --allow-missing GAME`. Otherwise wait: `tick` keeps trying |
| `the transactions page was last captured` | Check the capture job (#489). To publish anyway with old rosters, run `nightly --accept-stale-movements`; that day's refreshes then accept it too |
| `other code made` or `changed after it was made` | Run `nightly` again; a refresh only continues a night made by the same code |
| `the source dropped rows` | Compare `revisions` with the source. If the removal is right, run `nightly --accept-lost-rows` |
| `failed its checks` or `accounting checks failed` | The source changed shape. Do not override; open an issue with the log |
| `misses its sealed forecasts` | The code, a package or a pinned file changed. Go back to the installed revision and its own `.venv` |
| `differs from its pin` or `differs from extension.json` | A file changed after it was made. Delete nothing: run `nightly` again, which builds a new folder |
| No recent injury report | Check the #55 job. Forecasts still run on older reports, and `games` shows which teams have not reported |
| `tick waits until 14:00` | The nightly build failed or was cut off three times this morning. Tries that broke during the download do not count. It gets three new tries from 14:00. To have it sooner, fix the cause in `alerts.jsonl` and run `nightly` by hand |
| `tick no longer starts it` | It failed three times since 14:00 as well. Fix the cause, then run `nightly` by hand |
| `was not pruned` | The export of an old run is missing or changed, so its run was kept whole. Its whole day was kept too. Restore the export from a backup. If only its files changed and `manifest.json` is intact, `replay` rebuilds them in the new output folder and then stops, because it cannot compare; copy the files back from there. Without the manifest only a backup helps |
| `pruning keeps files it does not know` | A step writes a new file. Add its name to `LARGE` or `SMALL` in `bil.live.prune` |
| `old runs were not pruned` | `live.log` has the reason. The next nightly build tries again |
| `no outside timestamp` | The export is fine but unsigned. Usually nothing to do: the next tick of the day asks again, and `live.log` has the reason |
| `or its signature is damaged` | The export's manifest or `manifest.tsr` changed. If only the signature is bad, move `manifest.tsr` away and the next tick of the day asks for a new one |
| `the site was not rebuilt` | The site still shows the last edition. The next tick tries again; `live.log` has the reason |
| `GB of disk space is free` | The job already keeps only 7 days then. Look for other large files on the disk (see Disk below) |
| `another run is still going` (only in `live.log` for a tick) | Wait. The lock frees itself when that process ends, including after a crash |
| The Mac was off or asleep | Nothing to repair: the next `tick` does what is due |

- **Runs never overwrite each other.** Each has its own time-stamped folder, and a half-written export stays in a folder whose name starts with a dot.
- **Going back.** To serve an earlier export, point `latest.json` at it with its manifest hash. The next good run moves it forward.
- **Disk.** A nightly run folder takes about 2 GB and a refresh 0.8 GB, so a full game day with eleven refreshes adds about 11 GB. After each nightly build the job removes the large files of old runs. It keeps the last 7 days
  with a whole build (`bil.live.prune`). That is up to about 80 GB. An alert comes when less than 40 GB is free.
  - **Kept for good:** everything in `exports/` (forecasts, manifests, signatures), and of every run its `done.json`, receipts, settings, logs, download, transactions page and injury reports. That is about 17 MB for a night.
  - **Never pruned:** the day on show, the whole day of a run whose export is missing or changed, folders that the runner did not make, and any file that the module does not list. A damaged build does not count as one of the 7 days. If `latest.json` does not match its export, or `runs`, `site` or anything in `exports` is a link, nothing is removed.
  - A pruned run has a `pruned.json` that lists what went. Of the site's old editions, the last one of each day stays.
  - To see what would go now: `python -m bil.live.prune --live <output>`. It removes nothing.
  - If you clear anything by hand, keep each `done.json`: without it a run's forecasts vanish from the Track Record.

## Replay

`replay` rebuilds a finished run in a new folder and lists any export file that differs. The list must be empty. Manifests are left out because they hold clock times.
The run's own folder supplies the settings, download, transactions page, injury reports and clock. The reviewed data and sealed runs named in the settings must still exist. A refresh also reads its night's folder.
The night before only saves time: without it, the rating filter starts from the beginning and gives the same files.
A pruned night can still be replayed, because its inputs stay. A refresh of a pruned night cannot; replay the night instead.

## Checking a signature

An export's `manifest.json` lists the hash of every file in it, and `manifest.tsr` is the outside service's signature over that manifest and the time (RFC 3161). Only the manifest's hash was sent. To check one yourself:

```sh
# from the repository, with its Python
PYTHONPATH=src python -c "import sys; from pathlib import Path; from bil.evaluation.rfc3161_receipts import verify_receipt as v; f = Path(sys.argv[1]); print(*v(f / 'manifest.tsr', f / 'manifest.json'))" <output>/exports/<day>/<export>
```

FreeTSA is asked first, then Sectigo and DigiCert if it fails. A day with games needs one signature for each export, so usually up to about ten. If a service fails, the next one is asked, and all again half an hour later.
The site checks the signatures again at every build. The Track Record counts a forecast as signed only if the signed time is before the scheduled tip-off.

## Installing

```sh
scripts/install_live_865_launchd.sh --config ABS/config.json                      # only renders and checks the job file
scripts/install_live_865_launchd.sh --config ABS/config.json --revision REV --install   # maintainer only
```

First build the site's library of past seasons once in the output folder ([site guide](site.md)); without it no site is built, and `live.log` says so.
`--install` pins a separate git worktree with its own `.venv`, so changes to the main checkout cannot affect the job, or the reverse. It still needs the main repository's `.git` and the disk to stay where they are.
The job belongs to your login session: after a restart it runs once you log in.
To stop it: `launchctl bootout gui/$(id -u)/com.basketball-intelligence-lab.live-865`, then remove the job file from `~/Library/LaunchAgents`.
To update it, stop it, remove the old worktree with `git worktree remove`, and install the new revision.

The config is one JSON file with exactly these fields:

| Field | Value |
| --- | --- |
| `main`, `panel`, `ratings` | Reviewed data store, possession panels to 2025-26, and #684 run |
| `sealed` | The nine sealed runs that each pass is checked against, named as in `m12_live_season.SEALED` |
| `line_picks`, `sim_constants` | #792's `results.json` and #839's `constants-r2.json` |
| `movements`, `reports` | Transactions page captures and the #55 report store |
| `output` | A private folder outside the repository |
| `model`, `shadows`, `totals` | #864's choice; the other models to export for comparison; `full` or `scorers` |
| `witness` | `true` asks an outside service to sign and date each export's `manifest.json`. Only the file's hash is sent |

## Which NBA addresses answer (#944)

The maintainer runs this once, at home with any VPN off. Agents never do (ADR-0051).

```sh
BIL_MAINTAINER_CAPTURE=1 uv run python -m bil.data.nba_paths_944 data/raw/nba-paths-944 --confirm-maintainer-run
```

It sends at most 20 requests, at least three seconds apart: each host's robots.txt, then nine addresses over HTTP/2 and again over HTTP/1.1. Nothing is retried. An address that robots.txt closes is
not asked for; per RFC 9309, a 4xx robots.txt (401, 403, 404, 410) counts as no disallow rules. A host is left alone after one 429, individual 401/403 endpoint responses are recorded without aborting the matrix, and a protocol stops after two timeouts or broken answers. It takes one to four minutes and prints a table. `report.json` holds the status, protocol,
times and five harmless headers, and no cookies, addresses or page text.

It refuses to start when the default route is a VPN interface. It cannot see every VPN, so check that yours is off.

| What the table shows | Meaning |
| --- | --- |
| The control works and an address is refused | The host is reachable but refuses this client there. One run does not prove a lasting block |
| It works over HTTP/2 and not over HTTP/1.1 | A capture client over HTTP/2 is worth building |
| Both are refused or time out | Keep the report for #944 and look at the licensed copies |
| `empty` | The host answered without rows. Check the query before blaming the host |
| `closed by robots.txt` | Not asked. Leave it |
| `robots.txt not readable` | The host was not asked because robots.txt failed with a transport error, 5xx, 429, or an unreadable HTML page. Per RFC 9309, 401/403/404/410 on robots.txt are treated as no disallow rules |
