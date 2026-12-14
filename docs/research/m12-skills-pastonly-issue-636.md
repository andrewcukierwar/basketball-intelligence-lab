# Past-only skill parent fits and forecast rows (#636)

**December 13, 2026 · Repair of the #546/#548 parent-fit timing defect · retrospective development evidence · v1 outputs preserved**

Module: `src/bil/models/m12_skills_v2.py` (version `m12-skills-pastonly-issue-636-v2`),
an additive versioned path importing the frozen v1 internals. No v1 file is
modified. Tests: `tests/test_m12_skills_pastonly.py` (15 tests). Machine-readable
corrected summary: `m12-skills-pastonly-issue-636-evidence.json` (this directory).
Committed rerun/audit script: `scripts/m12_skills_pastonly_rerun_636.py` (see
Reproduction).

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
  on/after 2021-07-01 the past-only fit equals the v1 fit *when no fit-season
  row has an observed/known date on or after the refit origin* — true in the
  current pins (`observed_date` is `None`, so effective observed dates are the
  played dates, all before 2021-07-01); equality is tested on the pins.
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
separately, and reject per row with typed `RowRejectReason`s: missing/absent
`in_prior_evidence_universe` flag (`MISSING_FIELD` in strict default mode;
legacy unflagged rows only via explicit `allow_legacy_unflagged=True` opt-in),
invalid flag combinations, missing/non-finite fields, and **late rows checked
inside the partition** (`residual_fit_through >= origin_date` →
`LATE_ORIGIN`; `residual_fit_through` itself is a required field — missing or
empty is `MISSING_FIELD` in every mode, so the late check cannot be skipped by
omitting the column; pace rows have no analogous fit-through field, their
cutoff *is* the origin). Identical duplicates keep the first row; a conflicting
duplicate drops the key from the forecast table entirely (both rows excluded,
reasons retained for both — in audit/non-strict mode too). `load_*_v2` /
`audit_ratings_csv_v2` require a SHA-256 pin by default (`require_pin=True`;
explicit opt-out only for synthetic fixtures) and fail closed on mismatch.
On the real pinned #548 ratings CSV (`7cdfb3f4…`, via the committed script's
audit mode) the strict-default partition yields **428,265 forecast rows + 467
scoring-only rows + 0 rejections**, and every v2 forecast row equals the frozen
v1 loader's row (0 mismatches; v1's 428,732 rows differ by exactly the 467
appearance-only players). The #570 control — removing the 467 appearance-only
rows leaves the 3,680 game examples identical — holds by construction
(forecast minutes are projected from prior box history; appearance-only
players are never in the forecast table) and is covered at fixture scale in
tests; the full 3,680-example identity was established by the original #570
control and is not re-derived end-to-end here.

## Corrected vs v1 (#548 primary folds, real pinned data)

Bounded rerun in one process per fold (v1 and v2 through the identical
`evaluate_fold` machinery). Repair note (PR #652): the original numbers came
from a scratch harness that passed `selection_map=None` /
`uncertainty_map=None` to both arms, unlike `run_evidence`. The committed
script (`scripts/m12_skills_pastonly_rerun_636.py`) now computes both maps with
the identical `score_targets`/`selection_table` machinery `run_evidence` uses
(imported, not copied) and passes them to both arms (v2 gates selection by
origin cutoff internally; prior-example providers use `selection_map=None` in
both arms, as in `run_evidence`). Gold 2023–24 rerun with map parity
(164 s; bootstrap draws 1,000 — MSEs are draw-independent) reproduces the
scratch numbers **exactly**: every prediction array is content-identical, so
the maps are numerically immaterial on this fold (sole non-candidate
selection `fg3_pct=career_shrunk` is the candidate there since v1 fg3
half-life is `None`). v1 combined MSE exact value `14053.504956316598` matches
the published #548 evidence JSON bit-for-bit; the #548 *table* displays
`14053.51` at 2dp, whereas standard rounding of the exact value gives
`14053.50` — a 0.01 display-rounding discrepancy in the source table, not a
harness difference (authoritative exact values are equal). Script runtimes
(loads + both arms, scratch): 142.8 s / 164.1 s / 171.9 s at 2 threads;
corrected intervals were not recomputed.

Prior-training feature rows changed: 2019 season 400/529 rows (max |Δ| 4.60),
2020 season 443/540 (max |Δ| 4.21); 2021 and 2022 seasons **0 rows changed** —
matching the issue's per-season exposure pattern (the issue specifies
season-level exposure counts, not row counts; the row counts here are the
measured values).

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

## Reproduction

Committed script `scripts/m12_skills_pastonly_rerun_636.py` (output directory
must not exist; all files inside are exclusive-create; evidence JSON records
module SHA-256s, selection/uncertainty maps, published ratings/pace pins, and
per-arm array SHAs):

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
# Fold rerun with run_evidence map parity (~165 s, Gold 2023–24):
PYTHONPATH=src "$ROOT/.venv/bin/python" scripts/m12_skills_pastonly_rerun_636.py \
  --data-root "$ROOT/data" --fold gold_2023_24 \
  --output-dir /private/tmp/bil636-fold4
# Loader audit on the pinned #548 ratings CSV (writes appearance_only.csv):
PYTHONPATH=src "$ROOT/.venv/bin/python" scripts/m12_skills_pastonly_rerun_636.py \
  --ratings-csv /private/var/folders/3v/1hxvmw1s3_sdqzk17lv2bmgc0000gn/T/opencode/m12548/ratings.csv \
  --ratings-sha256 7cdfb3f46bdbc38cce1037fa72196ba3d3029b5a03c24b8f68b00311dfa06de6 \
  --output-dir /private/tmp/bil636-audit3
```

Repair rerun results (Gold 2023–24, map parity): v1 combined MSE
`14053.504956316598` (= published #548 evidence exact value; #548 table's
`14053.51` is a 2dp display rounding up of this exact value — standard
rounding gives `14053.50`), v1 prior `14071.244557170468`, v1 on-court
`14055.697601263686`; corrected ΔMSE combined `−0.232738`, prior `−1.866345`,
on-court `0.0` — identical to the scratch harness to all reported digits
(prediction arrays content-identical), so **no published corrected number
moves**; the authoritative values are the exact ones above. External arrays
for this rerun: `/private/tmp/bil636-fold4/arrays-{v1,v2}.npz` (SHA-256 in its
`evidence.json`); audit evidence: `/private/tmp/bil636-audit3/evidence.json`
(428,265 forecast + 467 scoring-only, 0 rejected, 0 loader mismatches).

## Affected-path exposure (#549 / #550 / #570 / #607)

All four consume the #548 ratings (or its prior components), so exposure is
the prior-coefficient change above — daily skill features at primary eval
origins are unchanged *under the pins' condition* (no fit-season row has an
observed date on/after the 2021-07-01 refit origin; see scheme note). The
per-player Δpred values below are measured on **prior-training rows only**;
they do not bound per-player rating changes at eval origins, minutes-weighted
game netdiffs, or downstream metrics, which are **inferred/not yet measured**
(downstream folds were not rerun).

| Path | Consumes | Gold 2023–24 | Gold 2024–25 | Silver 2025–26 |
| --- | --- | --- | --- | --- |
| #549 defensive swaps | #548 off/def components | both prior seasons affected (inferred from prior-row Δpred; def prior near-zero) | two of three | two of four |
| #550 ablations | #548 ratings/priors | same (inferred) | same | same |
| #570 direct margin | #548 ratings CSV + pace | exposure via prior components only; game netdiff shift **not yet measured** (prior-row Δpred mean 0.17 / max 0.92 pp100 does not bound it) | not yet measured | not yet measured |
| #607 possession grading | #548 ratings CSV pin vs ten-arm | identical keys; BIL prediction shift inferred, not measured | same | same |

Downstream folds were not rerun (bounded scope); the table is the analytical
exposure from the code trace (`prior_season_exposure`) plus prior-row
prediction diffs — downstream headline movements are **inferred, not
measured**. The exploratory 2022–23 fold (1 of 1 prior seasons affected by the
v1 fit, per `prior_season_exposure`) was **not rerun** and no corrected
numbers are reported for it; it remains excluded for its pre-existing reason
— its global exclusion list is retrospectively dev-informed — which is
distinct from the post-cutoff admissibility of that same list in the primary
folds.

## Limitations

* Retrospective proxies throughout (observed = played in the pins); nothing
  here is prospective. Alias identity stays snapshot-pinned.
* Cadence is seasonal: params freeze at the July-1 refit within a season;
  legitimately-known mid-season targets enter at the next season's refit.
* Corrected contrasts/intervals not recomputed (draws bounded at 1,000;
  ΔMSEs reported). Downstream #549/#550/#570/#607 numbers are exposed but not
  rerun; any claim that their headlines inherit the #548 possession-MSE
  corrections (≤1.9 prior-arm, ≤0.24 combined-arm) is **inferred, not measured**
  — those studies use different metrics (defense/defensive-swap targets,
  ablation contrasts, game-margin RMSE, possession grading), to which #548
  MSE corrections do not transfer directly.
* Cadence conservatism: the July-1 refit drops the 2019–20 bubble seeding
  games (2020-07-30–2020-08-14), which were known before the 2020-12-22 origin
  and would have been eligible (Δ = 0 by reviewer probe). This is a
  conservative omission (less data at the 2020 refit), not a leak.
* v1 evidence files and hashes are untouched; corrected arrays are external
  (scratch: `/private/tmp/bil636-*.npz`, SHA-256 in the evidence JSON;
  repair rerun: `/private/tmp/bil636-fold4/arrays-*.npz`, SHA-256 in its
  `evidence.json` there). Exploratory 2022–23 fold: affected 1/1, not rerun,
  no corrected numbers reported.
