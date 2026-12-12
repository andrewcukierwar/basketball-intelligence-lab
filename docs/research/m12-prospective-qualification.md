# Ten-arm reference prospective qualification (#541)

**Issue #541 · Parent #48 · Runner `bil.evaluation.m12_qualify` · Frozen study [m11-final-comparative-study.md](m11-final-comparative-study.md) (#349) · Locked reference [m12-reference-v1.md](m12-reference-v1.md) (#536) · Contract [m12-contract.md](m12-contract.md)**

**Evidence class: Experimental development evidence; 2026-27 silver is preliminary.** Historical reproducibility alone does not establish prospective readiness. This note inventories every frozen M11 arm for live running, probes the archived exports read-only, rehearses a date-subsetted slice of prior game-days through the frozen adapters/heads/weights, and publishes the exact prospective comparator manifest with a per-arm readiness decision. It fits, refits or promotes nothing.

## Headline decision

| Comparator | Status |
| --- | --- |
| Full ten-arm reference (`m12-reference-v1`) | **Retrospectively rehearsable for all ten arms; not prospectively ready.** No 2026-27 producer/coverage for nine arms. |
| `ei_daily` (single arm) | **Prospectively ready, preliminary**, subject to the two conditions below. |
| `team_daily`, `hca` baselines | Prospectively ready (computed at forecast time; no rating export needed). |
| `m12-reduced-ei-diagnostic` | Named reduced diagnostic (see disclaimer). Cannot support a "beat the M11 ensemble" claim. |

Conditions on the `ei_daily` decision: (1) confirm equivalence of the 2026 EI refresh config recorded in the #304 refresh manifests (W2 window, 8000/8000 penalties, spm_fit) to the frozen M11 `ei_daily` pin before prospective enrollment — the rehearsal adapter carries the M11 pin as its identity and records the refresh provenance alongside; (2) 2026-27 silver is preliminary (303 games through 2026-11-30 in the issue-303 box crosswalk), so 2026 conclusions are preliminary.

## Inventory: fixed settings vs permitted daily updates

Fixed settings are pinned from `m11-final-freeze.json` and the published M11 report (config hash, freeze, artifact digest, cold/game-cold priors, projected calibration head `(a, b, σ)`, development intercept). Head values are the projected-slot heads; the manifest pins all slots. The permitted-update classification is recorded **explicitly per arm** in `ARM_INVENTORY` (`bil.evaluation.m12_qualify.PRODUCERS`): "snapshot refit under frozen config" means the arm's frozen method definition produces daily as-of snapshots under its frozen config — it does **not** imply a live producer exists. That is the separate `live_producer_2026_27` field, and readiness requires it.

| Arm | Source | Config hash | Cold prior | Game cold | Intercept | Projected head (a, b, σ) | Permitted daily update | Live 2026-27 producer |
| --- | --- | --- | --- | --- | ---: | --- | --- | --- |
| epm_v2 | canonical_parquet | `0745cf52e51f…` | — (native head) | — | -3.2017 | (2.0143, 0.9039, 13.4168) | snapshot_refit_under_frozen_config | no |
| ei_daily | rating_cache | `b3cf2c9c3ff5…` | — (cache heads) | — | -3.3014 | (2.0207, 0.9621, 13.4478) | snapshot_refit_under_frozen_config | **yes (#304)** |
| darko_dpm | rating_cache | `b3cf2c9c3ff5…` | — (cache heads) | — | -4.2333 | (2.0198, 0.8690, 13.4619) | snapshot_refit_under_frozen_config | no |
| lebron | rating_cache | `cae322cbcaef…` | — (cache heads) | -2.7 (loader) | -3.7286 | (2.0613, 0.9261, 13.5518) | snapshot_refit_under_frozen_config | no |
| openrapm | openrapm_partitions | `dd02b9c9340b…` | (0, 0) loader | — | -4.1507 | (2.0519, 1.0873, 13.4478) | snapshot_refit_under_frozen_config | no |
| pipm_classic | canonical_parquet | `0b15f438f5f2…` | [-1.7, -0.3] | — | -5.4203 | (2.1290, 0.5240, 13.7981) | snapshot_refit_under_frozen_config | no |
| bpm_bpm2 | canonical_parquet | `7a81b93b302b…` | [-1.7, -0.3] | — | -7.1048 | (2.0532, 0.7220, 13.5151) | snapshot_refit_under_frozen_config | no |
| xpm | canonical_parquet | `a0b5c23918c2…` | — | -2.0 | -2.3069 | (2.0087, 1.0871, 13.4360) | snapshot_refit_under_frozen_config | no |
| current_pulse | canonical_parquet | `4177908b7581…` | — (snapshot) | — | -2.7022 | (2.0038, 0.7794, 13.4798) | snapshot_refit_under_frozen_config | no |
| arc | canonical_parquet | `33abced2cab1…` | — (snapshot) | — | -1.8894 | (2.0246, 0.6991, 13.4579) | snapshot_refit_under_frozen_config | no |

Notes per arm (producer module, refresh clock, identity, live transform — full text in `ArmInventory.record()`):

- **epm_v2** (`bil.models.epm.v2_validate`): daily runner; native head/cold pair per origin. Missing: 2026 SeasonUniverse inputs from reconciled modern rows plus a canonical-parquet writer.
- **ei_daily** (`bil.models.ei_2027_silver_refresh`): daily Eastern-midnight cutoff. Live #304 producer exists for 2026-27; missing only the canonical adapter transform (CSV → `RatingSnapshot`, implemented in this module for rehearsal) and a 2026 pin in the canonical M11 loader.
- **darko_dpm** (`bil.models.darko.validation`): M9.6 daily as-of fits. Missing: 2026 pinned rows/box-skill inputs and an M9.6-style cache builder for the modern feed.
- **lebron** (`bil.models.lebron.validation`): daily as-of fits under `lebron-freeze-v2`. Missing: 2026 luck/box-prior pins and a rating-cache builder.
- **openrapm** (`bil.models.openrapm.reference`): daily cutoff refits inside each season partition under `openrapm-freeze-v3` with its pinned upstream prior. Missing: a 2026 partition (upstream prior parent for 2026 plus daily refits on modern rows).
- **pipm_classic** (`bil.models.pipm.rating`): as-of refits every game date. Missing: 2026 canonical inputs and a rating run under the frozen config (freeze is historical for the M11 harness, ADR-0058).
- **bpm_bpm2** (`bil.models.bpm.rating`): as-of refits every game date. Missing: 2026 canonical inputs for the rating pipeline.
- **xpm** (`bil.models.xpm.rolling`): rolling daily layers with dated parents. Missing: 2026 dated parents (box priors, RAPM prior, stack features); the freeze is historical at HEAD and M11 binds it by export hash (ADR-0063/0071).
- **current_pulse** (`bil.models.pulse.rolling`): rolling three-season prior. Missing: 2026 box/shot rolling inputs; note the M11 exports were made under `pulse-freeze-v1`, while the live rebind is v2 (ADR-0074) — running live under v2 is a different binding that must be decided explicitly.
- **arc** (`bil.models.arc_loki.validation`): daily evaluation snapshots under frozen parameters. Missing: 2026 EBV/action-EV prior inputs and a canonical writer; the arc-loki freeze replays only at its pinned commit, so code changes need a new freeze path.

**Identity gap (all arms except the already-wired EI refresh):** frozen exports use int NBA `player_id`. The modern 2026-27 feed supplies VARCHAR `nba_player_id` in the issue-303 ESPN crosswalk (with `match_status`, multi-team/traded flags). Every non-EI producer's input loader therefore needs a validated VARCHAR→int crosswalk transform (exact-match policy for ambiguous/multi-team players) before it can consume modern rows. The EI refresh ratings.csv already carries int IDs derived through that crosswalk inside the #304 producer.

## Export coverage probe (read-only)

`probe_coverage` reads parquet through in-memory DuckDB connections and opens the rating-cache DuckDB file with `read_only=True`. It never writes to the archived #349 files; after the rehearsal run, `verify_export_files` still passes against every freeze pin (verified 2026-12-12). Minimum/maximum as-of dates below are calendar dates; "season" is the season-start year, so a max as-of in spring 2026 is still season 2025.

| Arm | Rows | Seasons | as-of min | as-of max | Distinct as-of dates |
| --- | ---: | --- | --- | --- | ---: |
| epm_v2 | 1,057,762 | 2021–2025 | 2021-10-01 | 2026-07-01 | 1051 |
| ei_daily | 605,996 | 2021–2025 | 2021-10-19 | 2026-04-12 | 817 |
| darko_dpm | 859,098 | 2021–2025 | 2021-10-19 | 2026-04-12 | 817 |
| lebron | 1,658,018 | 2021–2025 | 2021-10-19 | 2026-04-12 | 816 |
| openrapm | 692,628 | 2021–2025 | 2021-10-19 | 2026-06-13 | 1041 |
| pipm_classic | 537,177 | 2021–2025 | 2021-10-19 | 2026-04-12 | 816 |
| bpm_bpm2 | 537,179 | 2021–2025 | 2021-10-19 | 2026-04-12 | 816 |
| xpm | 851,216 | 2021–2025 | 2021-10-19 | 2026-04-12 | 816 |
| current_pulse | 623,075 | 2021–2025 | 2021-10-19 | 2026-04-12 | 816 |
| arc | 664,599 | 2021–2025 | 2021-10-19 | 2026-06-13 | 1064 |

No arm has season-2026 rows in its archived export/cache/partition. The one exception is EI's live refresh (below).

EI 2026-27 live coverage (issue-304 refresh, preliminary silver): origin **2026-11-15**, artifact `b5283bb2…`, 744 players, ratings SHA-256 `a742388a…`; origin **2026-12-01**, artifact `347b5997…`, 743 players, ratings SHA-256 `aeb12157…`. Both manifests record config `{window: W2, offense_ridge: 8000, defense_ridge: 8000}`.

## Retrospective rehearsal (archived exports, 15 sampled game-days)

Sample: 5 regular-season days per season (2023, 2024, 2025) at deterministic mid-season quantiles — 2023-12-06, 2024-01-02, 2024-01-26, 2024-02-25, 2024-03-20; 2024-12-03, 2024-12-31, 2025-01-25, 2025-02-23, 2025-03-19; 2025-12-01, 2025-12-29, 2026-01-22, 2026-02-22, 2026-03-18 (6–13 games/day, 148 games total). Per arm-day: `checked_snapshot` point-in-time validation (config-hash drift fails closed), shared projected minutes from strictly-earlier logs via `BoxIndex`/`project_minutes` (recomputed per arm and asserted identical; `common_minutes_identical_all_days = true`), `game_raw(view="projected")` **keeping the cold-share return** (unlike `m12_reference.replay`, which discards it), frozen projected-head calibration, and the frozen-weight ten-arm and base ensembles (`ensemble_prediction`). Failures are recorded with reason codes, never raised.

| Arm | Success | Failure reasons | Cold share (mean) | Minutes coverage (rated share) | Freshness lag (day − as_of) | Wall (attempts total) | Peak RSS at attempts |
| --- | --- | --- | ---: | ---: | --- | ---: | ---: |
| epm_v2 | 15/15 | {} | 0.0 | 1.0 | 0–0 (mean 0.0) | 0.0090 s | 1130.8 MiB |
| ei_daily | 15/15 | {} | 0.0 | 1.0 | 0–0 (mean 0.0) | 0.0086 s | 1130.8 MiB |
| darko_dpm | 15/15 | {} | 0.0 | 1.0 | 0–0 (mean 0.0) | 0.0090 s | 1130.8 MiB |
| lebron | 15/15 | {} | 0.0 | 1.0 | 0–0 (mean 0.0) | 0.0099 s | 1130.8 MiB |
| openrapm | 15/15 | {} | 0.0 | 1.0 | 0–0 (mean 0.0) | 0.0085 s | 1130.8 MiB |
| pipm_classic | 15/15 | {} | 0.0 | 1.0 | 0–0 (mean 0.0) | 0.0082 s | 1130.8 MiB |
| bpm_bpm2 | 15/15 | {} | 0.0 | 1.0 | 0–0 (mean 0.0) | 0.0082 s | 1130.8 MiB |
| xpm | 15/15 | {} | 0.0 | 1.0 | 0–0 (mean 0.0) | 0.0087 s | 1130.8 MiB |
| current_pulse | 15/15 | {} | 0.0 | 1.0 | 0–0 (mean 0.0) | 0.0084 s | 1130.8 MiB |
| arc | 15/15 | {} | 0.0 | 1.0 | 0–0 (mean 0.0) | 0.0082 s | 1130.8 MiB |

Reading the zeros: on these mid-season days every projected-minutes player (players from the team's last ten strictly-earlier games) is present in every arm's snapshot, so cold share is exactly 0.0 and rated-minutes coverage is 1.0 for all arms; freshness lag is 0 because snapshots are keyed by game date with fits strictly before it. That is a property of the sampled slice, not a proof that cold players never occur — the cold path (`game_cold`/cold-pair application and cold-share accounting) is covered by synthetic unit tests (`tests/test_m12_qualify.py`: cold player → `game_cold` applied, cold share > 0). The ten-arm and base ensembles succeeded on all 15 days. Resource use for the full CLI run (probe + archive loading + rehearsal + EI run): ~6.7 s wall, 1130.8 MiB peak RSS — well inside the contract's first-rehearsal budget (120 s / 4 GiB); the subset design avoids the whole-cohort 148 s / 2 GiB replay.

## EI-only 2026 rehearsal (preliminary)

| Origin (snapshot as-of) | Games that day | EI attempt | Reason if failed | Cold share | Minutes coverage | Lag |
| --- | ---: | --- | --- | ---: | ---: | ---: |
| 2026-11-15 | 9 | success | — | 0.0 | 1.0 | 0 |
| 2026-12-01 | 0 | failure | `no_games_on_day` | — | — | — |

The 2026-12-01 snapshot exists (743 players) but the preliminary box crosswalk contains no games on/after 2026-12-01 (303 games through 2026-11-30), so no game forecast can be rehearsed for that origin yet. Ensembles are correctly skipped on both 2026 days (nine members absent). This run is the reduced diagnostic, not the ten-arm reference.

## Readiness decisions and the comparator manifest

`build_comparator_manifest` pins: the ten export pins and their digest, the inventory (including heads/intercepts above), frozen game/possession weights and members with their weights digest, all projected heads and intercepts, pace, the full coverage probe, both rehearsal runs with their evidence digest (`records_digest`), per-arm readiness, and baseline readiness. Writing refuses to overwrite and the output must lie outside the repository; reading re-verifies the manifest, weights, pins and rehearsal digests (tamper tests in `tests/test_m12_qualify.py`).

| Arm | Decision | Reasons |
| --- | --- | --- |
| ei_daily | prospective_ready (preliminary; conditions above) | — |
| epm_v2, darko_dpm, lebron, openrapm, pipm_classic, bpm_bpm2, xpm, current_pulse, arc | retrospective_only | `no_live_2026_27_producer`, `export_coverage_ends_season_2025` |
| team_daily, hca (baselines) | prospective_ready | computed at forecast time from strictly earlier games / zero signal + frozen home term |

**What is missing for the nine non-live arms** (per arm detail above): (1) a 2026-27 producer run under the frozen config on modern-feed inputs (season pins/parents for that arm's pipeline); (2) the VARCHAR→int identity crosswalk transform in that producer's loader; (3) a canonical/cache/partition writer for season 2026 bound to the arm's frozen config hash; (4) for `arc`/`xpm`/`pipm_classic`, resolution of the historical-freeze replay constraint (pinned-commit replay or an explicit new freeze decision); (5) for `current_pulse`, an explicit decision on the v1-vs-v2 freeze binding. Until those exist, no prospective ten-arm claim is available.

## Reduced diagnostic naming and disclaimer

The EI-only 2026 run is named **`m12-reduced-ei-diagnostic`**. Disclaimer, also embedded in the manifest: *"Reduced diagnostic only (ei_daily alone). It cannot support a claim of beating the ten-arm M11 ensemble; the full ten-arm reference remains the hurdle."* A shortened reference can diagnose failure but cannot stand in for the full ensemble (contract gates); the separate minutes study may still proceed against EI/team baselines, labelled as such.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.evaluation.m12_qualify \
  --data "$ROOT/data" \
  --output /tmp/m12-541-comparator.json
```

Writes stay in the chosen output file (must not exist, outside the repo); the data tree and every archived #349 file are read only. `--probe-only` skips the rehearsal and records readiness without rehearsal successes.

## Limitations

- Development evidence only: Gold previously inspected, Silver 2025-26 development-exposed, 2026-27 preliminary. No untouched cohort is admitted.
- The rehearsal is a 15-day slice, deliberately far under the whole-cohort replay cost; it verifies clocks, common minutes, calibration wiring and failure recording, not forecast skill. No scores are claimed here.
- Cold-share/coverage zeros reflect the mid-season sample (see above); early-season and cup-carry days would exercise nonzero cold/freshness paths.
- The `ei_daily` prospective decision carries the config-equivalence condition stated above; if the lead does not confirm equivalence, EI drops to retrospective_only for the frozen-pin comparator and the 2026 run remains a separately-labelled diagnostic.
