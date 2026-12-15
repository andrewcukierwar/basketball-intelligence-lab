# M12 v2 prior features (#682, parent #666)

- **Date:** 2026-12-15. **Branch:** `claude/issue-682-core-features`.
- **Spec:** #666 core spec section 4 (lead-frozen). Scouts S02 (box history), S03
  (holdbacks), S04 (birthdates), S05 (draft/tracking) read in full.
- **Labels:** Documented = code/docs; Experimental = ran it this run; Inferred = reasoned.

## What shipped

Additive module `src/bil/models/m12_v2_features.py` (no existing file under
`src/` modified; v1 and freeze-pinned modules byte-identical):

- `FeaturesV2` (wrapped v1 `SkillFeatures` + finite 54-vector), `V2_COLUMNS`,
  `V2_INDEX`, `PriorExampleV2`.
- `V2FeatureProvider.features(player_id, origin) / universe(origin) /
  evict_before(origin) / fit_at(origin) / diagnostics()`, wrapping
  `PastOnlySkillProvider` (#636) with an explicit `SkillsConfig`.
- `build_prior_examples_v2(panel_base, provider, targets_by_season, seasons)`
  mirroring v1 `build_prior_examples` (same origin rule, same exposure skip),
  returning `PriorExampleV2` with the V2 vector in `.features`.
- Pinned-artifact loaders `load_draft_records` / `load_combine_records` /
  `load_tracking_by_season` (explicit calls only; nothing touches the
  filesystem at import).

### Columns (`V2_COLUMNS`, 54, frozen order; 53 at r1, +`hustle_present` in r2 per lead decision)

| Block | Columns | Rule |
|---|---|---|
| 17 channel rates | the 17 #546 channel names, ALL channels (no holdbacks) | wrapped skill rate; `None` → league rate, else 0.0 |
| 17 fallbacks | `<channel>_fallback` | wrapped arm fallback flag as 0/1 |
| Age (3) | `age_centered`, `age_centered_sq`, `age_gate` | ADR-0078 gate: ≥20 prior regular-season appearances AND verified pinned birthdate; else 0/0/0 |
| Draft (4) | `drafted`, `log_pick` = `log1p(pick)`, `second_round`, `years_since_draft` (cap 10) | admissible iff `known_as_of < origin`; undrafted/not-yet → all 0 |
| Combine (3) | `height_minus_league_mean`, `wingspan_minus_height`, `combine_present` | latest row with `known_as_of < origin`; league mean = prefix mean of combine heights known before origin |
| Tracking (10) | `usage_share`, `touches_36`, `drives_36`, `contests_36`, `deflections_36`, `boxouts_36`, `rim_def_fg_pct_diff`, `pullup_share`, `tracking_present`, `hustle_present` | `lagged_<origin season>.parquet` only, provenance fail-closed (both season fields present, source = season−1); `rim_def_fg_pct_diff` = `rim_fg_pct` − that file's league mean; `pullup_share` = `pullup_fga_36/(pullup_fga_36+catch_fga_36)`; `tracking_present` = kept-row presence; `hustle_present` = 1 iff row present AND hustle trio fully populated in that season file (each column ≥1 finite nonzero among kept rows), else 0; missing → 0 |

C4 consumption notes (Documented from core spec section 4): veteran model =
`prior_appearances > 0`, all columns; rookie model = draft + combine columns
(`ROOKIE_COLUMNS` / `ROOKIE_INDICES`) + intercept only. The provider always
returns all 54 columns; model-side column selection is C4's job.

## Fit window decision and cost (Experimental)

`v2_skills_config()` = `SkillsConfig(history_start_season=2003,
fit_seasons=tuple(range(2003, 2021)))` — all pre-dev (< 2021), so the
past-only July-1 refit at any origin uses only fit targets already known by
then (targets = seasons 2003…2020 played and observed before the refit).
Defaults elsewhere unchanged (S02 blast-radius warning honoured: explicit
config at #666 call sites only).

Benchmark at the 2021-07-01 refit on real 2003–2020 rows, no zones,
`fit_params_past_only` (script `/Volumes/Mini SSD/bil-m12v2-out/682/bench_fit.py`):

| fit_seasons | eligible games | time |
|---|---|---|
| (2019, 2020) | 45,447 | 12.5 s |
| 2014–2020 | 175,853 | 21.6 s |
| **2003–2020 (chosen)** | **446,319** | **40.5 s** |

The expanding window was chosen over a trimmed window because every origin
from 2004 onward then gets a genuinely past-fitted parent (2003-only at the
2004 refit, growing each July), matching the spec's `2005..2020` example
spirit without discarding the 2003 season. Cost control is structural, not
window-trimming: once a refit origin passes the last fit-season row's
played/observed date (2021-05-16 on the pins), every later refit has the
identical eligible target set, and the inner provider subclass reuses that
saturated fit (origin/refit fields rewritten) instead of refitting — exact,
and tested against direct `fit_params_past_only` calls. In the real run
below, refits 2022–2025 therefore cost ~0 s and per-origin features for
~680 players cost 0.26–0.30 s (in-season dev origins); the expanding
refit sequence 2004–2021 dominates the one-off warm cost (~465 s of the
492 s total). **C4 guidance (Inferred): share one provider instance across
folds** so this warm cost is paid once; a fresh provider per fold repaid it
in full each time.

## Leakage contract (Documented in code, Experimental in tests)

Every quantity is computed from information known strictly before the
origin: box games played AND observed before origin (wrapped walk, July-1
past-only fits); draft/combine rows with `known_as_of < origin`; tracking
only from the lagged file of the origin's own season (source season completed
before that season opener; provenance fails closed — rows are kept only with
both `source_season`/`target_season` present and matching source = season−1,
missing/None/absent/non-integer rows dropped and counted in constructor and
loader via one helper; 0 dropped on the pins); birthdate *values* only inside the
≥20 gate under ADR-0078. Two interpretation notes, flagged for review:

1. **Birthdates (ADR exception, explicit).** The pinned ledger's `known_at`
   is a Nov-2026 capture at every historical origin. ADR-0078 admits the
   static value inside the gate, so "mutating a birthdate changes nothing"
   holds for (a) capture-time mutations at any gate status and (b) value
   mutations below the gate; inside the gate a value mutation moves only
   the three age columns, by design. Tests assert exactly this.
2. **Combine `< origin` vs `< season opener`.** The spec parenthetical says
   `known_as_of < season opener`; the provider uses the stricter-for-this-
   purpose `< origin`. On the pins `known_as_of` is July 1 of the draft year
   except the 2020 draft class (44 of 1,464 rows at 2020-11-18; verified by
   DuckDB in r2), which is still before that season's opener (2020-12-22), so
   the two rules coincide on real data; `< origin` is what the mutation
   tests pin.

Tests (`tests/test_m12_v2_features.py`, 15 tests, synthetic, data-free):
column finiteness/positions; box same-day/future/observed-late mutations
inert; draft on-origin vs before, future draft inert, second-round +
10-year cap; combine gate, league-mean arithmetic, future combine inert
(mean included); tracking next-season-file inert, source-mismatch dropped,
partial-row missing→0 with presence; tracking provenance missing/None/absent
fails closed (constructor + loader, rim-mean contamination) and
`hustle_present` structural-missing encoding (review r2); age gate
below/at/without birthdate;
capture-time inert + below-gate value inert + inside-gate age-columns-only;
rookie draft/combine columns; universe/evict/cache; saturated-refit reuse
equals direct past-only fit; `build_prior_examples_v2` shape + v1-provider
rejection; pre-dev config enforcement.

## Holdback diagnostic: the v1 holdback was an interval-shape artefact (Experimental)

`scripts/m12_v2_holdback_intervals.py` (reuses the S03 records cache at
`/tmp/bil666/scratch/S03-holdbacks/records.pkl`; rebuilds the identical walk
if absent). Output:
`/Volumes/Mini SSD/bil-m12v2-out/682/holdback-intervals.json`
SHA-256 `e319cfbd7c03f76dc2021bc0a1232352d4ba0f900ee3c138a7dae1761c5eb446`.
Exact beta-binomial (`ft_pct`) / NB (`stl_per_36`) 90% predictive intervals
vs the v1 normal rule, identical dev rows:

| channel | bucket | n | normal (v1) | exact |
|---|---|---|---|---|
| ft_pct | cold_0 | 187 | 0.850 (159/187) | **0.989** |
| ft_pct | 1_4 | 604 | 0.909 | **0.987** |
| stl_per_36 | cold_0 | 213 | 0.897 (191/213) | **0.962** |
| stl_per_36 | 1_4 | 755 | 0.931 | **0.984** |

Warm buckets also over-cover exact (ft 5_19 0.985 / 20+ 0.981; stl 0.978 /
0.977, same JSON) — atoms at tiny exposures force conservative exact
intervals; the point is the gate failure is explained by interval shape,
not talent dispersion (S03: pre-dev population tau ft 0.080 / stl 0.358 vs
current cold SDs 0.126 / 0.340). Both gate buckets pass the 0.90 nominal
under exact intervals, which is why v2 restores both channels with no
holdback. Diagnostic only — no v1 artifact changed.

## ADR-0078 and re-verified birthdate numbers (Experimental)

Appended to `docs/DECISIONS.md`: "Static birthdates admissible at historical
origins under a ≥20-prior-appearance gate (#666/#682)". Re-verified myself
(script `/Volumes/Mini SSD/bil-m12v2-out/682/verify_birthdates.py`, output
`.out`, 5.5 s): ledger 2,408 players all `verified`; m12 regular-season
2004–2025 universe 2,328 players / 553,716 appearances, birthdate coverage
91.84% player-grain, 99.71% appearance-grain. Key contrasts: <20 games
296/468 = **63.25%** vs ≥200 games 937/937 = **100%**, Fisher p = **8.2e-94**
(plain admission fails the maintainer's no-outcome-dependent-presence
condition); <20 vs ≥20: 63.25% vs 99.03% (1,842/1,860), p ≈ 9.2e-110.
Origin-relevant appearance grain (prior in-window appearances before that
appearance): 20–199 → **99.89%** (228,011/228,388), 200+ → **100%**
(284,258/284,258); combined ≥20 prior → 99.95%. These are the numbers
quoted in ADR-0078, with grains labelled (player-grain totals vs
prior-appearance conditioning are different cuts; the gate conditions on
the latter).

## Real-run evidence (Experimental)

Run: one provider, rows 2003–2025 from `load_player_games` (577,610 regular
appearances, 7.6 s load; zone gaps 2003, 2011, 2013, 2017 as documented),
pinned ages/draft (1,773 records, manifest SHA verified)/combine (1,464
rows, 1,406 players)/tracking 2004–2025 (0 rows dropped; pre-2014 files
absent → tracking all-zero there). Features built for the prior-evidence
universe at every origin, plus the debut cohort (first regular-season
appearance in that season, retrospective cohort label for coverage
reporting only) at season openings, and universe-only at 8 in-season dev
origins (2021-11-15…2023-02-15, all before the 2023-07-01 dev cutoff).
Rerun in r2 after the B1/`hustle_present` fixes (coverage table below
unchanged on the pins — 0 provenance rows dropped — plus the new column:
`hustle_present|vet` = 0.0 for openings 2014–2017, 1.0 from 2018;
populated seasons {2018…2025}). Total wall 499.4 s, peak RSS 0.88 GiB
(macOS `ru_maxrss`), 18,231 feature calls, 22 refit entries (18 computed +
4 saturated reuses; eligible games 446,319 constant from the 2021 refit).
Evidence JSON (r2):
`/Volumes/Mini SSD/bil-m12v2-out/682/features-evidence-r2.json` SHA-256
`6954f098dd35a65a5d863549381a479c5f9c6e57a9c70a58a7b4cc03d6213032`
(r1 JSON `features-evidence.json`, sha `df670e3e…`, superseded).

Season-opening coverage (cohort = universe ∪ debuts; percentages as labelled):

| season | n (universe+debut) | prior=0 | age_gate \| prior≥20 | drafted \| prior=0 | combine \| prior=0 | tracking \| vet | zone fallback mean |
|---|---|---|---|---|---|---|---|
| 2004 | 526 | 84 | 100.0% | 66.7% | 57.1% | 0.0% | 1.000 |
| 2005 | 553 | 89 | 99.8% | 59.6% | 61.8% | 0.0% | 0.167 |
| 2006 | 540 | 82 | 98.8% | 68.3% | 54.9% | 0.0% | 0.158 |
| 2007 | 522 | 64 | 99.5% | 78.1% | 60.9% | 0.0% | 0.125 |
| 2008 | 514 | 63 | 99.8% | 81.0% | 57.1% | 0.0% | 0.124 |
| 2009 | 503 | 58 | 100.0% | 79.3% | 67.2% | 0.0% | 0.116 |
| 2010 | 509 | 67 | 100.0% | 74.6% | 65.7% | 0.0% | 0.135 |
| 2011 | 533 | 81 | 99.8% | 67.9% | 53.1% | 0.0% | 0.156 |
| 2012 | 556 | 78 | 100.0% | 73.1% | 64.1% | 0.0% | 0.288 |
| 2013 | 547 | 78 | 100.0% | 60.3% | 64.1% | 0.0% | 0.147 |
| 2014 | 564 | 82 | 100.0% | 63.4% | 53.7% | 100.0% | 0.288 |
| 2015 | 565 | 73 | 100.0% | 69.9% | 53.4% | 100.0% | 0.137 |
| 2016 | 564 | 88 | 100.0% | 61.4% | 54.5% | 100.0% | 0.160 |
| 2017 | 606 | 120 | 100.0% | 50.0% | 45.0% | 100.0% | 0.201 |
| 2018 | 645 | 105 | 100.0% | 55.2% | 47.6% | 100.0% | 0.354 |
| 2019 | 648 | 118 | 99.8% | 50.8% | 59.3% | 100.0% | 0.194 |
| 2020 | 623 | 94 | 100.0% | 62.8% | 46.8% | 100.0% | 0.159 |
| 2021 | 666 | 126 | 100.0% | 46.0% | 46.8% | 100.0% | 0.193 |
| 2022 | 690 | 85 | 99.2% | 57.6% | 71.8% | 100.0% | 0.141 |
| 2023 | 640 | 101 | 99.6% | 59.4% | 61.4% | 100.0% | 0.167 |
| 2024 | 676 | 104 | 99.6% | 53.8% | 63.5% | 100.0% | 0.160 |
| 2025 | 672 | 103 | 100.0% | 55.3% | 56.3% | 100.0% | 0.160 |

Findings (Experimental):

- Age gate inside ≥20 prior: 98.8–100% every season — presence near-constant
  inside the gate, as ADR-0078 requires. (Prior appearances here count from
  2003 history only; pre-2003 veterans are under-counted at early openings,
  which affects the ≥20 denominator at 2004, not the coverage statement.)
- Tracking: veterans 100% present from 2014 (lagged file covers every
  prior-season player, S05), 0% before 2014. Hustle coverage by target
  file (verified by DuckDB in r2; nonzero-row counts): `contests_36` /
  `deflections_36` are entirely zero/null in the 2014 and 2015 targets and
  populated from 2016 (484/576 and 476/576 nonzero rows; ~82–84% of
  present rows), while `boxouts_36` is structurally zero through the 2017
  target file (0/576 in `lagged_2016`, 0/486 in `lagged_2017`) and nonzero
  only from the 2018 target. Those channels are therefore missing (value
  0), not true zeros, for those seasons: `hustle_present = 0` until the
  2018 target (trio fully populated), 1 for present rows from 2018.
  C4 standardisation sees zero-variance `boxouts_36` for the 2014–2017
  example seasons and zero-variance contests/deflections for 2014–2015.
  Second gap (r1 B2b): in `lagged_2016`, `usage_share`/`touches_36`/
  `drives_36` are NULL for 100/576 rows (17%); the provider 0-fills those
  under `tracking_present = 1` (row presence) — `hustle_present` does not
  flag that partial-null cluster, only trio population.
- Zone fallback mean spikes where the prior season lacks shot charts
  (2012: 0.288 after 2011, 2014: 0.288 after 2013, 2018: 0.354 after 2017;
  2004: 1.000, history is the zone-less 2003 season). The fallback
  indicators carry this; no silent zeros.
- In-season dev origins (universe only): age_gate share 0.79–0.84,
  tracking|vet 0.79–0.89 (debuted-this-season players have no prior-season
  tracking row), 0.26–0.30 s per origin. Feature calls after warm fits are
  ~0.4 ms/player; `evict_before` + caches keep daily C4 calls at that rate.

## Verification (Experimental)

- `PYTHONPATH=src .venv/bin/python -m pytest -q tests/test_m12_v2_features.py`
  — 15 passed (r2: +3 provenance/hustle tests).
- Holdback diagnostic script run end-to-end (numbers above).
- Real-run evidence script run end-to-end under a heavy-run slot (above).
- Birthdate re-verification script run end-to-end (numbers above).
- Full-suite / ruff / mypy results: recorded in the #682 handoff
  (`docs/agent-runs/2026-12-15-issue-682.md`) from the actual runs.

## Open risks / follow-ups for C4

- Cold-start channel parameters before 2005 rest on 1–2 fit seasons (by
  design, past-only); 2004-opening zone channels are pure fallback.
- Tracking values are a single retrospective capture (S05): source-season
  ordering is leak-free by construction, point-in-time revision
  admissibility is asserted by convention — label downstream claims
  retrospective.
- `log_pick` uses `log1p(pick)`; undrafted encodes 0 with `drafted = 0`
  distinguishing it from pick 1 (`log1p(1) ≈ 0.693`).
- No-aged and age-gated variants are C4 ablation arms; this issue only
  guarantees the columns and the gate.
