# Past-only skill parent fits and forecast rows (#636)

**December 13, 2026 · Repair of the #546/#548 parent-fit timing defect · retrospective development evidence · v1 outputs preserved**

Module: `src/bil/models/m12_skills_v2.py` (version `m12-skills-pastonly-issue-636-v2`),
an additive versioned path importing the frozen v1 internals. No v1 file is
modified. Tests: `tests/test_m12_skills_pastonly.py` (9 tests). Machine-readable
corrected summary: `m12-skills-pastonly-issue-636-evidence.json` (this directory).

## Step-0 defect trace (reproduced first)

The audit probe was rerun verbatim from `post-m12-checks.md`. With two
2019-04-01 history games and one next-day game on 2019-10-23:

| Next-day 3P | v1 `fit_params` fg3_pct params | v1 skill input at 2019-10-22 |
| --- | --- | --- |
| 0/4 | half-life 30, k=200 | 0.50008972595 |
| 4/4 | half-life none, k=10 | 0.64285714286 |

The next-day game's own counts never enter the 2019-10-22 walk state (the
`WalkEngine` clock is sound); they enter only through the parent fit. Per-component
trace at every training origin:

| Component | v1 site | Future information used | Origins affected |
| --- | --- | --- | --- |
| Half-life / shrinkage (`fit_params`) | `m12_skills.py` fit seasons 2019+2020, applied by `m12_impact` to all origins | Targets through Apr 2021 | Prior-training snapshots at 2019 and 2020 season starts (see exposure table); also any pre-2021-07 origin |
| Rookie age factors | same fit | Same targets | Same origins, but inert historically: application needs a strict capture-bound age, which no historical origin satisfies (captures are 2026) |
| Veteran age factors | same fit | Same targets | Never applied at any origin (descriptive only) |
| Channel selection | dev 2021–23, applied only ≥2023-07-01 (`extract_skill_features`, `build_pregame_daily_export`) | None at admissible origins: dev known by cutoff | Pre-cutoff origins correctly use the candidate arm |
| Uncertainty holdback (`ft_pct`, `stl_per_36`) | dev 2021–23 exclusion list, global in prior models | Retrospective for the exploratory 2022–23 fold (its own season informs the list); known before every primary eval | Exploratory fold only — pre-existing, labelled, excluded from verdicts; post-cutoff it is a legitimate frozen feature |
| Scalers (SPM prior standardization) | `fit_prior` on prior-training examples | Inherits the contaminated 2019/2020 feature rows | Same seasons as half-life/k |
| Ages (strict) | `age_at_origin(strict=True)` | Capture-bound known-at dates; refused after origin | Sound; untouched |
| Aliases / identity | pinned box snapshots via `load_player_games` | Snapshot-pinned per season (declared retrospective basis) | Not origin-dependent in v1 or v2; no new alias information is introduced by the fit |
| Revisions / target maturity | `WalkEngine.advance_to` requires played **and** observed dates strictly before origin | Sound for walk features; the *fit* ignored the observed-date side | Repaired by the same eligibility rule in the fit |
| Direct walk features (league prior, decay, last-10) | `WalkEngine.raw_channel` at origin | Strictly-earlier eligible running sums only | Sound given params; unchanged in v2 |

Where #548 consumes the defective fit: `run_evidence` fits once on 2019–20 and
supplies those params to (a) prior-training snapshots at each prior season's
first game date and (b) every daily/residual origin. (b) is harmless at
origins ≥2021-07-01 (all fit targets known), which covers every residual and
eval origin in the primary folds. (a) is defective exactly for the 2019 and
2020 prior seasons.

## Past-only scheme (frozen)

* **Cadence:** `season_opening_july1`. The fit admissible at origin `O` is
  refit at `date(season_of_date(O), 7, 1)` using only fit-season (2019, 2020 —
  unchanged set) target games with played date **and** observed/known date
  strictly before that refit origin. The repair is purely temporal: at origins
  on/after 2021-07-01 the past-only fit is exactly the v1 fit (tested).
* **Fixed initialization:** until eligible informative targets exist for a
  channel, it uses declared constants (half-life 90 days, middle grid k) —
  the v1 `default_params` values, `fit_rows=0`, listed per fit in
  `fixed_init_channels`. At the 2019 refit origin all 17 channels are in
  fixed-init; at 2020-07-01 all channels fit on 2019–20…2019-season targets
  only (20,501 eligible games on the real pins).
* **Selection/holdback:** admissible only at origins ≥2023-07-01 (existing
  cutoff); earlier origins use the candidate arm labelled
  `candidate_provisional_pre_cutoff`, now with past-only params
  (`PastOnlySkillProvider`, satisfying the #548 `SkillProvider` protocol).
* **Ages/aliases/revisions/maturity:** strict-age application rule reused
  unchanged (capture-bound); alias identity remains the pinned loader basis;
  revision/observed dates gate fit eligibility exactly as they gate walk
  eligibility.

Forecast-row separation (same module): `separate_forecast_population` exports
the prior-evidence forecast population apart from scoring-only realized
appearances. `partition_rating_rows` / `load_ratings_csv_v2` build forecast
tables **only** from prior-evidence rows, retain appearance-only rows
separately (467 in the #548 panel), and reject duplicate keys, conflicting
values, missing/non-finite fields and invalid universe flags per row with
typed `RowRejectReason`s. `load_*_v2` additionally reject late rows
(`require_origin_not_late`: origin after game date) and unpinned/mismatched
SHA-256 pins. The #570 control — removing the 467 appearance-only rows leaves
the 3,680 game examples identical — is preserved by construction (forecast
minutes are projected from prior box history; appearance-only players are
never in the forecast table) and covered at fixture scale in tests.

## Corrected vs v1 (#548 primary folds, real pinned data)

Bounded rerun in one process per fold (v1 and v2 through the identical
`evaluate_fold` machinery; selection map immaterial since the sole
non-candidate selection, `fg3_pct=career_shrunk`, is numerically the candidate
there — v1 fg3 half-life is `None`). Script runtimes (loads + both arms):
142.8 s / 164.1 s / 171.9 s at 2 threads; bootstrap draws 1,000 (MSEs are
draw-independent; corrected intervals were not recomputed). In-process v1
reruns reproduce the published #548 MSEs to rounding, validating the harness.

Prior-training feature rows changed: 2019 season 400/529 rows (max |Δ| 4.60),
2020 season 443/540 (max |Δ| 4.21); 2021 and 2022 seasons **0 rows changed** —
exactly the issue's exposure counts.

| Fold | Arm | v1 MSE | corrected MSE | Δ (corrected − v1) | mean \|Δpred\| | max \|Δpred\| |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Gold 2023–24 (240,310) | combined | 14053.505 | 14053.272 | **−0.233** | 0.171 | 0.918 |
| | prior-only | 14071.245 | 14069.378 | **−1.866** | 0.289 | 1.437 |
| | on-court-only | 14055.698 | 14055.698 | 0.000 | 0 | 0 |
| Gold 2024–25 (238,656) | combined | 14252.224 | 14252.064 | **−0.159** | 0.067 | 0.350 |
| | prior-only | 14273.142 | 14272.411 | **−0.731** | 0.110 | 0.554 |
| | on-court-only | 14254.441 | 14254.441 | 0.000 | 0 | 0 |
| Silver 2025–26 (243,414) | combined | 14154.972 | 14154.796 | **−0.177** | 0.055 | 0.269 |
| | prior-only | 14175.108 | 14174.512 | **−0.596** | 0.084 | 0.344 |
| | on-court-only | 14157.794 | 14157.794 | 0.000 | 0 | 0 |

The on-court-only arm is byte-identical (it never uses skill params), which
isolates the entire correction to the prior path. The correction slightly
*improves* every affected MSE and does not change any published sign, ranking,
or verdict; v1 conclusions stand, with the corrected numbers above superseding
them for the prior/combined arms.

## Affected-path exposure (#549 / #550 / #570 / #607)

All four consume the #548 ratings (or its prior components), so exposure is
exactly the prior-coefficient change above — daily skill features at primary
eval origins are unchanged (full fit known by then).

| Path | Consumes | Gold 2023–24 | Gold 2024–25 | Silver 2025–26 |
| --- | --- | --- | --- | --- |
| #549 defensive swaps | #548 off/def components | both prior seasons affected; def prior near-zero, change bounded by prior Δpred | two of three | two of four |
| #550 ablations | #548 ratings/priors | same | same | same |
| #570 direct margin | #548 ratings CSV + pace | game netdiffs shift by ≤ rating Δpred (mean 0.17, max 0.92 pp100 pre-aggregation) | ≤0.35 | ≤0.27 |
| #607 possession grading | #548 ratings CSV pin vs ten-arm | identical keys; BIL predictions shift as above | same | same |

Downstream folds were not rerun (bounded scope); the table is the analytical
exposure from the code trace (`prior_season_exposure`) plus measured
prediction diffs. The exploratory 2022–23 fold remains excluded for its
pre-existing reason — its global exclusion list is retrospectively
dev-informed — which is distinct from the post-cutoff admissibility of that
same list in the primary folds.

## Limitations

* Retrospective proxies throughout (observed = played in the pins); nothing
  here is prospective. Alias identity stays snapshot-pinned.
* Cadence is seasonal: params freeze at the July-1 refit within a season;
  legitimately-known mid-season targets enter at the next season's refit.
* Corrected contrasts/intervals not recomputed (draws bounded at 1,000;
  ΔMSEs reported). Downstream #549/#550/#570/#607 numbers are exposed but not
  rerun; their v1 headlines inherit small (≤1.9 MSE-point prior-arm, ≤0.24
  combined-arm) corrections of the sign above.
* v1 evidence files and hashes are untouched; corrected arrays are external
  (`/private/tmp/bil636-*.npz`, SHA-256 in the evidence JSON).
