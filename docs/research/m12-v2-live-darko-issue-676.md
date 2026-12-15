# Lean live `darko_dpm` producer for 2026-27 (#676)

**Issue #676 · Parent #668 · Producer `bil.models.darko.live_2027` · Frozen method: M9.6 archive (`darko/m9_dpm_validation_v2.json`) + M11 replay (`bil.evaluation.m11_replay`) · Qualification context [#638](m12-live-qualification-issue-638.md)**

Labels: **Documented** = read in code/files this run; **Experimental** = measured this run; **Inferred** = reasoned, not directly measured.

## What was built

New additive module `src/bil/models/darko/live_2027.py` (no existing darko file modified). For each origin it writes an exclusive-create directory `<output-root>/<YYYY-MM-DD>/` containing `ratings.parquet` + `manifest.json`. Default output root is `data/processed/2026-27/darko-live-v1/` under the data root passed via `--processed`.

**Frozen method reused exactly (Documented).** Hyperparameters are read from the M9.6 archive verified against the frozen pin `b3cf2c9c…` (`checked_file`), never hard-coded re-derivation: box kind `gbdt` (`gbdt_i150`: max_iter 150, depth 3, min_samples_leaf 30, L2 10), temporal `H730`, ridges offense 6000 / defense 12000. The box fit is the validation final refit replayed: season-end Kalman snapshots 2018–2022 under the final `params_no_age` (train cutoff `DEV_END = 2023-07-01`, `_load_kalman_params`), contiguous RAPM targets at the 2022 season-end origin, `fit_box_dpm(..., train_cutoff=DEV_END)` — 2,276 train rows, matching the archive's `final_train_rows`. Births/dates, targets and skills inputs are SHA-verified against the archive protocol (`player_age.parquet 0bdae03b…`, `targets.csv 40cc6c2c…`, `m9_skills_benchmark_v1.json b463cbec…`).

**2026 inputs (Documented).** Possessions: `load_reconciled_2027_season_load` on the reconciled feed (`--reconciled-dir`). Two feeds used: the #304 November feed (303 games through 2026-11-30) and the #675 December feed `live-feed-v1/2026-12-14/reconciled` (355 games, 70,487 rows, max reconciled date 2026-12-10; receipt `live-2027-feed-issue-675-v1`, capture 2026-12-14). Box appearances 2026: `load_appearances` on the matching crosswalk dir (#303 November: 503 players; #675 December `live-feed-v1/2026-12-14/crosswalk`: 509 players, 7,843 logs over exactly the 355 reconciled games, max date 2026-12-10), with an explicit assert that every `player_crosswalk` row is `match_status = exact` in both feeds. **Review-r1 hardening (NB-1/NB-2):** player/team game-log SHA-256s are verified against `crosswalk_manifest.json` pins before loading when the manifest is present, and the producer fails closed if any pre-origin reconciled game lacks box appearances (mismatched reconciled/crosswalk pairing). The documented daily path is a single `--feed-dir` (one #675 live-feed root resolving `reconciled/` + `crosswalk/` together). The 9 `missing_bentes` game-crosswalk rows in the December feed contribute no box logs (verified: box game set == reconciled game set). Historical box logs 2018–2025 load through the validation helper. Analysis loads are 2021–2024 gold + 2025-26 silver + 2026 reconciled — the frozen silver-benchmark load set extended by one season. **Deviation from the scout's EI-style `[2024, 2025, 2026]` suggestion (Inferred):** `H730` has `max_age_days = 1825`, so EI's truncated load set would change the decayed tail versus the frozen method; exactness was preferred.

**Live identity (Documented).** New config digest `7771916d…` = SHA-256 over canonical JSON of {model_id, version `darko-live-2027-v1`, box-fit params hash `5ec7df56…` (full payload: kind, train cutoff, feature names, mean/scale, ridge/GBDT parameters incl. every tree, hyperparams, train rows), box/Kalman train cutoff 2023-07-01, full Kalman params, temporal config, ridges}. It is not, and does not alias, the frozen archive-file hash `b3cf2c9c…`.

**Output contract (Documented).** Columns `model_id, config_hash, clock_type='pregame', season, as_of_date, fit_through, player_id (BIGINT), o_impact, d_impact, total_impact, uncertainty_std`. `fit_through` is the last date actually used (max of window possession day and box-appearance day, both strictly before the origin). `uncertainty_std` is the DPM `total_std` carried by the frozen rating cache. The canonical loader supplies cold `(0, 0)` (the frozen cache heads' box-predicted cold pair is not part of the canonical parquet contract) — recorded as a known loader-level difference, not hidden.

**Manifest (Documented).** Per origin: config/box hashes, frozen selection, input SHA-256s (archive-verified parents, reconciled rows + manifest, crosswalk + game logs), crosswalk counts, git HEAD + clean flag of the producing worktree, fit seconds. The first real outputs were produced from a dirty worktree (producer uncommitted at run time), so their manifests record `clean: false` honestly; ratings are unaffected (see reproducibility below).

## Acceptance evidence (Experimental, this host, 2 threads, heavy-slot locked)

| Check | Result |
| --- | --- |
| (a) Parity: replay season-2025 origin **2025-12-01** through the producer path vs frozen M11 cache (`m11/issue-347-four-model-v1/rating-cache/replay.duckdb`, `darko_dpm`) | **Exact.** 1,242/1,242 players, identical ID sets, max \|Δ\| = **0.0** for o_impact, d_impact, total_impact and uncertainty_std. Wall 12.2 s. |
| (b) Timed rehearsal 2026-11-15 + 2026-11-30 (cold process, all loads + box refit) | **13.1 s** total wall (setup+fits 12.5 s; per-origin fit 2.46 s / 0.73 s), **≤ 240 s**. Peak RSS **2.15 GiB** (`/usr/bin/time -l`, rerun) < 4 GiB. |
| (b2) December follow-up (#675 feed): origins **2026-12-08** and **2026-12-14** from a clean tree (`clean: true`, HEAD `194f499…`) | **13.4 s** cold wall (setup+fits 12.9 s; per-origin 2.52 s / 0.75 s), peak RSS **2.70 GiB** < 4 GiB. Config digest **unchanged** `7771916d…`. SHAs: 2026-12-08 `c79c6bfe…` (1,342 players, fit_through 2026-12-07), 2026-12-14 `4926b205…` (1,342 players, fit_through 2026-12-10 — last reconciled date). Both load through `checked_snapshot`. |
| (c) Loads through m12 snapshot checks | `canonical_parquet` + `checked_snapshot` + `require_config_hash` pass for both origins (season 2026, clock `pregame`, 1,335 / 1,337 players). |
| Determinism | Independent rerun to a scratch root reproduces byte-identical ratings SHA-256: 2026-11-15 `e14035ad…`, 2026-11-30 `d08ab78a…`. |
| Crosswalk | November 503 rows, December 509 rows, all `exact` (asserted in-producer; fail-closed verified by receipt counts and in-producer assert). |

Outputs: `ROOT/data/processed/2026-27/darko-live-v1/2026-11-15/`, `…/2026-11-30/`, `…/2026-12-08/`, `…/2026-12-14/` (ratings SHAs above); parity report and reruns under `/Volumes/Mini SSD/bil-m12v2-out/676/`.

Top totals (sanity only): 2026-11-15 → player 203999 (7.82), 1628983 (7.76), 1641705 (7.41); 2026-11-30 → 1641705 (7.34), 1628983 (7.25), 203507 (7.10); 2026-12-08 → 1641705 (7.48), 1628983 (7.47), 203507 (6.99); 2026-12-14 → 1641705 (7.59), 1628983 (7.44), 203507 (7.08).

## Limitations and open risks

- **Feed staleness:** the #675 December feed ends at reconciled games through 2026-12-10 (capture 2026-12-14). A daily live run needs a recurring rebuild fed via `--reconciled-dir`/`--crosswalk-dir`; no launchd/daily loop is installed by this issue. December origins here are retrospective rehearsals on that captured feed, not genuine pre-tip receipts.
- **Identity registration is still an ADR step:** digest `7771916d…` is computed and recorded (unchanged across November and December feeds), but registering it as the lean-set darko identity belongs to the lead's #680 preregistration ADR, not this producer. No ADR added here.
- **Cold-pair difference:** canonical-parquet consumers get cold `(0,0)`; consumers needing the frozen native cold pair must use the rating-cache path. Frozen ten-arm equivalence is therefore *not* claimed — this is a new lean identity over the frozen method.
- **Provenance receipts:** origins here are retrospective rehearsals on a captured feed (captures were observed after the November origins), not genuine pre-tip strict-rolling receipts; strict-rolling clock enforcement is the feed/receipt layer's job (#304/#675), unchanged here.
- **Manifest cosmetic defect in first outputs:** the two ROOT manifests nest `match_status_counts` inside `inputs_sha256` (fixed in code before the verification reruns; ratings unaffected).

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
cd <worktree>
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.models.darko.live_2027 \
  --raw "$ROOT/data/raw" --processed "$ROOT/data/processed" \
  --origins 2026-11-15,2026-11-30
# December (#675 feed — documented daily path: one --feed-dir root):
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.models.darko.live_2027 \
  --raw "$ROOT/data/raw" --processed "$ROOT/data/processed" \
  --feed-dir "$ROOT/data/processed/2026-27/live-feed-v1/2026-12-14" \
  --origins 2026-12-08,2026-12-14
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.models.darko.live_2027 \
  --parity-2025 --raw "$ROOT/data/raw" --processed "$ROOT/data/processed" \
  --parity-cache "$ROOT/data/processed/m11/issue-347-four-model-v1/rating-cache/replay.duckdb" \
  --parity-output /path/outside/repo/parity.json --parity-origins 2025-12-01
```

Both modes refuse overwrite (exclusive-create) and run in seconds on this host; keep heavy runs slot-locked with 2 threads per lead resource limits.
