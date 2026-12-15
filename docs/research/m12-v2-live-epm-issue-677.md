# M12 v2 live EPM v2 producer, issue #677 (parent #668)

Lean 2026–27 daily producer for the frozen EPM v2 arm as a *live comparison
control only*. EPM v2 outputs are never targets for BIL models. Claims are
labelled Documented / Experimental / Inferred / Original per project research
standards.

## Summary (Experimental, this run)

- **Parity (a) — pass, exact.** Replaying origin 2025-11-15 through the new
  generalized live path reproduces the frozen M11 `epm_v2` export with
  max |Δ| = 0.0 on `o_impact`, `d_impact`, `total_impact`, native `level`,
  `gamma_0..7`, `cold_o`, `cold_d` (1,052 common players, 0 roster differences,
  696 scored rows).
- **Timed rehearsal (b) — pass.** Origins 2026-11-15 and 2026-11-30 from the
  default reconciled dir: 15.2 s wall for universe build + both fits
  (fits 0.85 s / 0.76 s), peak RSS 3,789.6 MiB (3.70 GiB) — inside
  <240 s / <4 GiB. December origin 2026-12-10 from the `#675` live-feed
  rebuild also ran: 15.7 s, peak 3,310.9 MiB (3.23 GiB). Peak RSS varies
  ±15% run-to-run on this shared machine; one earlier December attempt
  tripped the 4 GiB guard during build and aborted with no output, after
  which history originals are released before the design build (see
  Limitations).
- **M11 contract load (c) — pass.** Each origin parquet loads through
  `canonical_parquet("epm_v2", <new config>, path)` + `checked_snapshot`
  (the `m12_qualify` clock/config checks) and `with_heads` attaches the native
  level/gamma/cold pair.

## Frozen method reused verbatim (Documented)

- Freeze record `docs/research/epm-freeze-v3.json` (file SHA-256
  `2f268529…cd20`): arm `raw|W5-H365|4000_4000` + #218 cold-replacement proxy,
  frozen configuration SHA-256 `0745cf52…b633`. No pinned value is changed;
  `check_freeze` runs before every production/parity invocation.
- The new module `src/bil/models/epm/v2_live_2027.py` imports (never edits)
  `v2_outer` (`silver_view`, `silver_points`, `outer_priors`, `calendar`,
  `write_ratings`, `write_heads`, `_table`, season constants), `v2_stage3.proxy_origin`,
  `v2_run.fit_origin` (inside `proxy_origin`), `SeasonUniverse` (`prepared` /
  `analysis` inherited unchanged), and the final #35 SPM fit
  (`1025774a…edd90`, same pin `outer_priors` asserts for 2025–26).

## Generalization to 2026–27 (Original design, Documented inputs)

`LiveUniverse(data, temp, season, reconciled_dir=…, box_dir=…)` branches on an
explicit season parameter; `DEV_SEASONS`/`OUTER_SEASONS` tuples are untouched.

- History views are the primary cohort `_years(min(season, 2024), "primary")`
  materialized exactly as `OuterUniverse` does (`_earlier_points` joins).
- Season 2025: silver 2025–26 view is the scored season (parity path).
- Season 2026: the silver 2025 view becomes history — its points come from the
  frozen `silver_points` join over the full 2025–07-01…2026-07-01 window — and
  the scored season is the reconciled 2026–27 view.
- 2026 view from `load_reconciled_2027_season_load(reconciled_dir)`
  (default `<data>/processed/2026-27/issue-304-silver-reconciled-v1`;
  `--reconciled-dir` accepts the `#675` rebuild). Silver-view-equivalent
  checks are applied in the new module: unit weight (the loader drops the
  column, so weight/stream/game revisions are read back from the parquet in
  loader order and alignment is verified), five-a-side, `(game_id,
  possession_seq)` uniqueness, single season, in-season dates. Outcomes are
  masked (NaN) in the assembled view; true points stay in a private copy and
  enter history only via `reveal` after ratings are written.
- Priors: same final SPM; box logs shift one season exactly as `outer_priors`
  shifts for 2025 (previous = 2025 silver logs verified by
  `verify_silver_logs`, current = 2026 crosswalk logs from `--box-dir`,
  default `issue-303-espn-box-crosswalk-v1`). `prepare()` filters both
  strictly before each cutoff.
- Gamma for heads: `proxy_origin` does not return `prepared`, and the frozen
  export reads gamma from the separate v1 fit. The lean producer recomputes
  the context-only `prepare` (no second solver fit); parity confirms the
  gamma values are bit-identical (Documented by the parity run above).

## Output contract (Documented against `m11_ratings.canonical_parquet`)

Per origin, under `<output-root>/<YYYY-MM-DD>/` (exclusive-create, atomic
staging rename): `epm_v2.parquet` (canonical columns `model_id='epm_v2'`,
`clock_type='pregame'`, `season`, `as_of_date`, `fit_through=as_of-1d`,
`player_id`, `o_impact`, `d_impact`, `total_impact`, ordered by player),
`heads.parquet` (`level`, `gamma_0..7`, `cold_o`, `cold_d`), and
`manifest.json` (new config digest, frozen pins, solver/cold-proxy audit,
input receipts, file SHA-256s, fit seconds, peak RSS). The config digest is
new (`e19cdd89…7dd2c` for the November rebuild) and the producer refuses any
digest equal to a frozen arm hash.

## Results (Experimental)

Parity (2025-11-15, frozen export `data/processed/epm_v2/outer-v1/2025`):
1,052 players both sides, max |Δ| 0.0 on every field listed above, 15.1 s,
peak 3,290.4 MiB. Full JSON:
`/Volumes/Mini SSD/bil-m12v2-out/677/parity-2025-11-15.json` (scratch area).

Rehearsals (output root
`data/processed/2026-27/epm-v2-live-v1`, new directory):

| Origin | Source rows | Players | Scored rows | Fit s | Notes |
|---|---|---|---|---|---|
| 2026-11-15 | issue-304 reconciled (60,241 rows / 303 games) | 1,085 | 1,810 | 0.85 | cold proxy supported (82/82 peers) |
| 2026-11-30 | same | 1,086 | 1,347 | 0.76 | cold proxy supported (79/78 peers) |
| 2026-12-10 | live-feed-v1/2026-12-14 rebuild (70,487 rows / 355 games) | 1,089 | 2,564 | 1.11 | cold proxy supported (79/79 peers); config `7fc4e7b1…c59`; peak 3,310.9 MiB |

Universe for the November run: 3,891,510 rows (2025 season 223,996 rows;
2026 season 60,241). Solver converged (`stop=2`, 28–29 iterations over
~1.12M window rows) at both origins.

## Honest limitations

- **Memory is close to the cap and variable.** Peak RSS across runs:
  3.23–3.98 GiB (build dominates; fits are ~1 s). One December attempt
  exceeded the hard 4 GiB guard at a fit point and aborted with no partial
  output. The producer now releases per-history originals after `assemble`
  copies them (verified math-neutral by the exact parity rerun); a busier
  rebuild could still trip the guard rather than silently exceed budget.
  The November origins on disk were produced before that release change;
  the December origin after it. Both load through the same contract.
- **Retrospective rehearsal, not genuine pre-tip receipts.** Fits use only
  rows with `game_date < as_of` (the unit-tested outcome clock), but the
  captures themselves were observed after these historical origins. The
  producer is a daily *batch* tool: pass each new `--origin` as origins
  accrue; capture-timing receipts belong to the enrollment layer (#668/#489),
  not this producer.
- **Config digest is rebuild-specific by design** (it hashes the reconciled
  rows SHA). Each feed rebuild therefore publishes under its own digest;
  consumers must read it from the origin manifest, never assume the November
  value.
- Silver `silver_preliminary` tier rows are used as-is; December quarantine
  rates are the feed builder's (`#675`) receipts, not re-audited here.
- The daily loop publishes exactly the origins requested via `--origin`
  (revealing every calendar day between them); there is no launchd install
  in this issue.

## Reproduction

```sh
# parity (heavy: slot lock + 2 threads per impl-common RESOURCE LIMITS)
python -m bil.models.epm.v2_live_2027 --mode parity --season 2025 \
  --data <data> --origin 2025-11-15 --parity-output <outside-repo>.json

# rehearsal
OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2 \
python -m bil.models.epm.v2_live_2027 --data <data> --season 2026 \
  --origin 2026-11-15 --origin 2026-11-30 \
  --output-root <data>/processed/2026-27/epm-v2-live-v1
```
