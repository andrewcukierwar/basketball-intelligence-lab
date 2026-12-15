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
- **Timed rehearsal (b) — pass.** Scheduled origins are validated against
  the pinned schedule denominator and fit on rows strictly before the
  origin, whether or not the feed has reached it. Published under
  `epm-v2-live-v3` (one stable digest `17443834…`; superseded by v4 under
  #697/ADR-0081, see the #697 note below): 2026-11-15 / 2026-11-30
  from the default reconciled dir, 2026-12-10 and feed-ahead 2026-12-14
  (feed max 2026-12-10, staleness 4 days, 0 scored rows) from the `#675`
  live-feed rebuild. Runs took 14–17 s; peaks 4,043 MiB (Nov, under load)
  and 2,785 MiB (Dec, after freeing history frames earlier) — inside
  <240 s / <4 GiB on successful runs; guard trips abort fail-closed.
- **M11 contract load (c) — pass.** Each origin parquet loads through
  `canonical_parquet("epm_v2", <stable method digest>, path)` +
  `checked_snapshot` (the `m12_qualify` clock/config checks) and `with_heads`
  attaches the native level/gamma/cold pair. The November method digest now
  also loads the December file (review r1 repro inverted); ratings are
  bit-identical to the v1 publication (max |Δ| 0.0 every origin) — the v2
  republication is identity-only.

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

Per origin, under `<output-root>/<YYYY-MM-DD>/` (exclusive-create claimed by
atomic `mkdir` before staging; failure removes the claimed dir):
`epm_v2.parquet` (canonical columns `model_id='epm_v2'`,
`clock_type='pregame'`, `season`, `as_of_date`, `fit_through=as_of-1d`,
`player_id`, `o_impact`, `d_impact`, `total_impact`, ordered by player),
`heads.parquet` (`level`, `gamma_0..7`, `cold_o`, `cold_d`), and
`manifest.json` (stable method digest, frozen pins, solver/cold-proxy audit,
per-origin `input_digest`, `reconciled_dir`/`box_dir`, validated
`schedule_path` + `scheduled_games`, `feed_max_date` + `staleness_days`,
file SHA-256s, fit seconds, peak RSS).

### Identity split (review r1 blocker fix)

- **`method_digest` → canonical `config_hash`** (registrable by #680):
  SHA-256 over the frozen method only — `VERSION`, this module's own code
  SHA-256, season, arm/window/ridges/decay, SPM pin `1025774a…edd90`, frozen
  configuration SHA-256 `0745cf52…b633`, freeze SHA-256, and the cold-head
  definition (peer rule, 20 peers/role, 250 exposure limit). Current value
  `17443834…ed9c` (module SHA `b94c4e75…5666`; superseded by the #697 v4
  digest `20ff3594…` / module `6ee20f96…` under ADR-0081), identical for 2026-11-15,
  2026-11-30, 2026-12-10 and feed-ahead 2026-12-14. Any
  method-constant change changes it (unit-tested); it never equals a frozen
  ten-arm hash (refused at runtime). Per-origin feed inputs — including rows
  after the origin — never enter it.
- **`input_digest` per origin** (manifest only): reconciled manifest/rows
  SHAs, silver row/pilot manifest SHAs, current box-log SHA, previous silver
  logs digests, SPM manifest/fit SHAs, `reconciled_dir`, `box_dir`, plus a
  combined `input_digest_sha256`. November `89ba5374…`, December
  `3e59d228…`.
- The earlier v1/v2 publications are **deprecated** (v1: per-rebuild digest;
  v2: pre-schedule-validation code). Do not register them; v3 supersedes both
  with bit-identical ratings where origins overlap (max |Δ| 0.0 vs v2).

## Results (Experimental)

Parity (2025-11-15, frozen export `data/processed/epm_v2/outer-v1/2025`):
1,052 players both sides, max |Δ| 0.0 on every field listed above, 15.1 s,
peak 3,290.4 MiB (rerun after the v3 changes: still exact, 13.5 s). Full JSON:
`/Volumes/Mini SSD/bil-m12v2-out/677/parity-2025-11-15.json` (scratch area).

Rehearsals (current output root `data/processed/2026-27/epm-v2-live-v3`;
all origins carry the stable method digest `17443834…ed9c` and ratings
bit-identical to the deprecated v2 publication where origins overlap):

| Origin | Source rows | Players | Scored rows | Fit s | Notes |
|---|---|---|---|---|---|
| 2026-11-15 | issue-304 reconciled (60,241 rows / 303 games) | 1,085 | 1,810 | 0.85 | cold proxy supported (82/82 peers); input `89ba5374…` |
| 2026-11-30 | same | 1,086 | 1,347 | 0.76 | cold proxy supported (79/78 peers); input `89ba5374…` |
| 2026-12-10 | live-feed-v1/2026-12-14 rebuild (70,487 rows / 355 games) | 1,089 | 2,564 | 1.11 | cold proxy supported (79/79 peers); input `3e59d228…`; staleness 0 |
| 2026-12-14 | same feed (max date 2026-12-10) | 1,089 | 0 | — | feed-ahead scheduled origin (11 games); staleness 4 days |

v3 peaks: November run 4,043.2 MiB and December run 2,784.6 MiB (history
frames freed before the design build); both under the 4 GiB guard. Peak is
load-variable: an accidental unslotted 2027-02-14 probe and two earlier
November attempts tripped the guard post-fit and aborted with no output.

Universe for the November run: 3,891,510 rows (2025 season 223,996 rows;
2026 season 60,241). Solver converged (`stop=2`, 28–29 iterations over
~1.12M window rows) at both origins.

## Honest limitations

- **Memory is close to the cap and variable.** Peak RSS across runs:
  3.23–4.00 GiB (build dominates; fits are ~1 s). The hard 4 GiB guard now
  samples after `assemble` and `build_matrix` inside `LiveUniverse`, before
  each fit, and after each fit before publishing; on trip it aborts with no
  partial output for that origin. Two v2 November attempts tripped it.
  Operationally the daily job under shared-machine load will sometimes
  abort instead of publish — retry on a quieter host or accept the missed
  origin (fail-closed by design). Per-history originals are also released
  after `assemble` copies them (verified math-neutral by exact parity).
- **Retrospective rehearsal, not genuine pre-tip receipts.** Fits use only
  rows with `game_date < as_of` (the unit-tested outcome clock), but the
  captures themselves were observed after these historical origins. The
  producer is a daily *batch* tool: pass each new `--origin` as origins
  accrue; capture-timing receipts belong to the enrollment layer (#668/#489),
  not this producer.
- **Partial publication.** A multi-origin run publishes earlier origins as
  it goes; a later guard trip leaves those dirs in place and raises. This
  per-origin publishing is intended (each origin is independently usable),
  but a requested non-calendar origin similarly raises after the loop.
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
  --output-root <data>/processed/2026-27/epm-v2-live-v4
```

## #697 follow-up (2026-12-15, ADR-0081) — v4 identity

The scheduled-origin denominator check is now mandatory (sibling
`manifest.json` + `sources.schedule.sha256`, sibling `pin.json` schedule SHA,
and offline RFC 3161 verification of `pin.tsr` over `pin.json`; no pin hash
hard-coded), and manifests record producer tree state
`{"commit", "clean", "source"}` (`git` / `runtime-archive` via `REVISION` /
`absent`) plus `module_sha256`. `VERSION` is `epm-v2-live-2027-v2`; the new
stable digest is `20ff359459530aef0291ab6ec83b01edfd221f4dce4c671ee4d3e15885229d48`
(module SHA `6ee20f96a1354dd3a4b484e7571dfbd15d4911ddde73ce7cd521a89afc016701`),
superseding `17443834…` for the 2026-27 trial. Republished
`epm-v2-live-v4` for 2026-11-15/11-30/12-10/12-14/12-15: ratings and heads
bit-identical to v3 on overlapping origins, 2025-11-15 parity still exact,
peak RSS 3,777 MiB. See `docs/agent-runs/2026-12-15-issue-697.md`.
