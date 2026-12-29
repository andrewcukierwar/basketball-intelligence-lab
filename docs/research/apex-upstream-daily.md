# Daily APEX inputs for 2026–27

[Issue #996](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/996) adds the upstream stages for the [APEX v3 runner](apex-m16-v3-runner-and-prereg.md). The command builds research artifacts only. [The daily job](#the-daily-job) runs it and seals forecasts. Neither enrolls games nor changes JALEN.

## Run from the repository

Use a **completed, trusted local refresh** with a future slate for the requested ET day. The loader deserializes its `shared.pkl`. A digest checks consistency with the refresh receipt and cannot make an untrusted pickle safe. The historical panels, FT-aware split, processed research releases, availability captures and live data remain local prerequisites. Use the project environment with pilot, rapm, openrapm and availability extras. Allow time for a full 31-season replay before any sealing wave. Inputs reflect the supplied refresh and reports available when the builder read them. Rebuild in a new directory to incorporate later reports.

```bash
export PYTHONPATH=src
export OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 OMP_NUM_THREADS=1
disk='/Volumes/Mini SSD'
day=2026-12-27
refresh="$disk/bil-live-865/runs/$day/refresh-20261227T160806Z"
base="$disk/bil-nextgen-out/apex-upstream"
bundle="$base/$day/$(basename "$refresh")"
games="$base/$day/games"
python -m bil.models.apex_upstream.sources games "$base/clone" "$games"
python -m bil.models.apex_upstream \
  --day "$day" --live-refresh-dir "$refresh" \
  --snapshots "$HOME/Library/Application Support/Basketball Intelligence Lab/availability-55/snapshots" \
  --panels "$disk/bil-nextgen-out/phase3/panels" \
  --newcomers data/processed/m15-newcomers-2027-v1 --games "$games" \
  --coach-cache "$base/coaches" --out-dir "$bundle"
python scripts/apex_daily_run.py replay --allow-authorized-2027 \
  --artifacts-dir "$bundle" --live-refresh-dir "$bundle/refresh" \
  --max-game-date "$day" --out-dir "$bundle-replay"
```

Use the same pair of directory arguments for the downstream T-30 and T-0 commands. The derived `refresh/` contains the original slate metadata, team and player logs, JALEN control and a coach-enriched context for the runner. Its copied extension describes the **source** refresh. Use `upstream.json` for the derived files' hashes. Keep the original live directory intact. A future rebuild requires that original directory.

## Data clocks and checks

- The builder checks the slate against team logs and the refresh digests, rejects incomplete game lengths, and excludes all stand-ins from box and possession history. The slate remains in the forecast schedule. For a neutral venue only, a missing box home flag uses the designated side from game context. Explicit conflicts stop the build. Box checks cannot independently certify every final score.
- The historical source is `game-context-v4-coach-two-column-r3`. For missing live assignments the command captures the [SportsDataverse coach roster](https://github.com/sportsdataverse/sportsdataverse-data/releases/download/nba_stats_coaches/coaches_2027.parquet), including interim heads, and applies the latest snapshot published **before** each ET game date. Keep the cache across runs. Use `--offline-coaches` with previously captured snapshots to replay offline. A first run requires at least one eligible snapshot. Same-day releases become eligible the next day. A roster is evidence of the expected head coach, not game-night attendance. The context records the source and roster date. Missing observations use the last known team coach for minutes and the runner's own forward carry for H4.
- Minutes use prior-season training, up to 40 prior games per coach, and a T-30 report cutoff. For availability snapshots both publication and capture must meet the cutoff. The player pool uses pre-tip candidates, prior appearances within 450 days and draft cohorts. Only the prior roster and available draft cohorts set the daily enrichment scale. A late report can add candidates without moving the scale for earlier tips. The frozen draft, combine and player tables end with the 2025 class. `--newcomers` adds the 2026 class (60 picks, 78 combine rows) and the position and height of 77 players whom the player index lacks. The daily ratings engine emits snapshots before absorbing that day's play. Historical possession panels are copied into the bundle. Without `--ft-dir`, the FT-aware split of this season is made from the refresh itself in under a second. It gives the same weights as the frozen split for all 442 games that both hold. A given `--ft-dir` is used first, then reviewed stints. Missing PBP games can still have box history and forecasts. The shot-quality fallback is selected per game. Through 2004–05, the final weekly block includes all seven days. This recovers 16 playoff games skipped in the earlier research script. These input changes mean historical outputs can differ from the published retrospective study.
- Publication requires 240 minutes on both sides, no stand-in labels, varying coach features and one matching player rating, team residual and enrichment row per projected player. A successful build publishes the whole directory and `upstream.json` together. Choose a new target for every run.
- The signed baseline of December 27 pins an earlier protocol version and is replaced by the enrollment freeze, which pins this builder too (ADR-0146). Keep the daily builder and artifact hashes alongside any later receipts. The enrollment-eve re-pin remains a separate operation under the original protocol.

## Fresh source files

Hustle and shot-clock data used to be frozen files that ended in December. `sources games` now builds this season's rows again from the publisher's GitHub repository, with the code that made the frozen tables. It takes about 13 seconds and contacts no NBA host. On December 28 it reproduced every one of the 443,087 old hustle rows and 3,000,111 old shots, and covered all 478 games. The builder and the game model both read the new files.

`sources newcomers` was run once, on December 28. It needs no second run unless a player without a position or height matters.

If the fetch fails, the job uses the newest earlier files and says so. `upstream.json` lists under `source_gaps` how many games lack each source.

## The daily job

`python -m bil.models.apex_upstream.live CONFIG` runs every five minutes and does whatever is due:

| When | What | Time |
|---|---|---:|
| After the live runner's first finished pass | Source files, coach release and a whole bundle | 25 to 40 min |
| 45 minutes before each tip | Minutes, features and forecasts again from the newest injury reports and JALEN pass, with the morning's ratings. Only the due games are sealed | 2 to 3 min |
| When starting fives, scratches or the paired JALEN forecast change | The T−0 forecast | seconds |

- **Every group of tips gets its own receipt.** The [receipt rule](../agent-runs/2026-12-28-m15-receipt-admission.md) admits a T−30 receipt signed 25 to 60 minutes before tip. Waves start from 45 down to 29 minutes, so a wave can fail once or twice and still be made again in time, whatever the minute of the tip.
- A wave waits only for a live pass that is being made at that moment, and at most until 35 minutes before tip. The live runner refreshes once an hour, at :08.
- Ratings depend only on completed games. If a result comes in after the morning, the bundle is made again when no tip is near. Otherwise `ratings_know_every_game` is false in the wave's record.
- A player who joins the slate after the morning has no rating. The game model uses its default for unknown players, and `players_without_rating` counts them.
- A game without a JALEN forecast is reported and left out. The others of its group are sealed.
- The T−0 forecast uses only the wave that was made for that game. `tipoff-done.json` names it.
- Receipts are signed in `staging` and copied to `store`, which never replaces a file. Every run first publishes what an earlier run left behind. A game that was not sealed in time stays missing.
- **Problems** are written once to standard error, which the ops watchdog reads, and kept in the day's `problems.json`. They include every scheduled game that passes 25 minutes without a T−30 receipt or tips without a T−0 receipt, a late signature, a refused receipt, a failed download, and a day without a bundle two hours before its first tip.
- A wave's bundle and replay are deleted when it ends. Morning bundles, source files and T−0 states go after three days. Receipts, the minutes of each wave and `upstream.json` stay.

**Rehearsal of December 28.** The morning's bundle took 39 minutes beside other builds, at 6.1 GB. The first three waves took 2 minutes 20 seconds each, at up to 5.4 GB, and were signed 42.6 minutes before tip. The first two games got no T−0 receipt: a part of the saved state could not be written. That was fixed during the evening, and the third game was sealed at T−0, 15 minutes before tip.

**What the new inputs change.** The day of December 27 was built twice from the same refresh, without and with the draft class, the combine, and the fresh hustle and shot-clock files. Only 2026–27 moved, apart from four postponed games of 2025–26 that an earlier fix covers (#1002). Over the 477 games of 2026–27, H2 margins moved by 0.17 points on average and 1.7 at most, H2 totals by 0.17 and 1.1, and the blend's margins by 0.09 and 0.9. Whether this is better cannot be said without scoring games of this season, which was not done.

**What it cannot save:** the whole bundle needs a finished live pass and 25 to 40 minutes. The nightly pass was done at 8:39 on December 25 but only at 14:18 on December 28, because the source was late. On such a day, tips up to about 15:00 are missed. That would be 46 of the 725 trial games if it happened on every day with early games.

`scripts/install_apex_live_launchd.sh --config ABS --revision REV --install` installs it in a worktree of its own. The config is a JSON object with the paths named in `live.Config`. To stop it: `launchctl bootout gui/$(id -u)/com.basketball-intelligence-lab.apex-live`.
