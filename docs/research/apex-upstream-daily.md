# Daily APEX inputs for 2026–27

[Issue #996](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/996) adds the upstream stages for the [APEX v3 runner](apex-m16-v3-runner-and-prereg.md). The command builds research artifacts only. It does not install a job, enroll games, sign forecasts or change JALEN.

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
python -m bil.models.apex_upstream \
  --day "$day" --live-refresh-dir "$refresh" \
  --snapshots "$HOME/Library/Application Support/Basketball Intelligence Lab/availability-55/snapshots" \
  --panels "$disk/bil-nextgen-out/phase3/panels" \
  --ft-dir "$disk/bil-m15-out/splits-v5/ftaware/2026-27" \
  --coach-cache "$base/coaches" --out-dir "$bundle"
python scripts/apex_daily_run.py replay --allow-authorized-2027 \
  --artifacts-dir "$bundle" --live-refresh-dir "$bundle/refresh" \
  --max-game-date "$day" --out-dir "$bundle-replay"
```

Use the same pair of directory arguments for the downstream T-30 and T-0 commands. The derived `refresh/` contains the original slate metadata, team and player logs, JALEN control and a coach-enriched context for the runner. Its copied extension describes the **source** refresh. Use `upstream.json` for the derived files' hashes. Keep the original live directory intact. A future rebuild requires that original directory.

## Data clocks and checks

- The builder checks the slate against team logs and the refresh digests, rejects incomplete game lengths, and excludes all stand-ins from box and possession history. The slate remains in the forecast schedule. For a neutral venue only, a missing box home flag uses the designated side from game context. Explicit conflicts stop the build. Box checks cannot independently certify every final score.
- The historical source is `game-context-v4-coach-two-column-r3`. For missing live assignments the command captures the [SportsDataverse coach roster](https://github.com/sportsdataverse/sportsdataverse-data/releases/download/nba_stats_coaches/coaches_2027.parquet), including interim heads, and applies the latest snapshot published **before** each ET game date. Keep the cache across runs. Use `--offline-coaches` with previously captured snapshots to replay offline. A first run requires at least one eligible snapshot. Same-day releases become eligible the next day. A roster is evidence of the expected head coach, not game-night attendance. The context records the source and roster date. Missing observations use the last known team coach for minutes and the runner's own forward carry for H4.
- Minutes use prior-season training, up to 40 prior games per coach, and a T-30 report cutoff. For availability snapshots both publication and capture must meet the cutoff. The player pool uses pre-tip candidates, prior appearances within 450 days and draft cohorts. Only the prior roster and available draft cohorts set the daily enrichment scale. A late report can add candidates without moving the scale for earlier tips. The pinned draft history ends with the 2025 draft, so 2026 rookies enter through the other candidate sources. The daily ratings engine emits snapshots before absorbing that day's play. Historical possession panels are copied into the bundle. Live games prefer FT-aware possessions, then reviewed stints. Missing PBP games can still have box history and forecasts. The shot-quality fallback is selected per game. Through 2004–05, the final weekly block includes all seven days. This recovers 16 playoff games skipped in the earlier research script. These input changes mean historical outputs can differ from the published retrospective study.
- Publication requires 240 minutes on both sides, no stand-in labels, varying coach features and one matching player rating, team residual and enrichment row per projected player. A successful build publishes the whole directory and `upstream.json` together. Choose a new target for every run.
- The original signed baseline and 19 pinned files remain unchanged. Its description of external builders reflects the baseline date. The enrollment-eve Git commit covers the new package. Keep the daily builder and artifact hashes alongside any later receipts. The enrollment-eve re-pin remains a separate operation under the original protocol.
