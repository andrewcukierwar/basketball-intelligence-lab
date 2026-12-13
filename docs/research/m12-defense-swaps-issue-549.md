# Defensive component swaps and correction evidence (#549)

**December 12, 2026 · Original design · retrospective development replay on pinned historical artifacts · no prospective claim**

Module: `src/bil/models/m12_defense_swaps.py` (`bil.models.m12_defense_swaps`, version
`m12-defense-swaps-issue-549-v1`). Tests: `tests/test_m12_defense_swaps.py` (15 synthetic
tests). Evidence JSON (outside the repo):
`/private/tmp/opencode-549/evidence-repair.json`, SHA-256 `31819df7…598a2`, runtime 10.6 s,
peak RSS 2.44 GiB (this replay reuses the cached #548 ratings CSV; see Reproduce).

**Repair note (PR #604 review, blocker B1).** The first revision's correction ridge had
no intercept, so β absorbed the train residual level (fold residual means −1.26…−1.68).
The fit now centres design and residual over the training window (unpenalised intercept;
inner-fold α selection centred likewise). Non-correction arms are unchanged (pooled
deltas/CI identical to the pre-repair run, verified programmatically); correction-arm
pooled Δvar moved darko-playmaking +1.58 → +0.91, epm-playmaking +2.66 → +1.83,
darko-tracking +0.81 → +0.49, epm-tracking +1.69 → +1.37. All correction arms still
retain the base defense; headline swap verdicts are unaffected.
Inputs are reused, not modified: frozen M11 adapters/heads via
`bil.evaluation.m11_final`/`m11_inputs`/`m12_reference` (#349/#520/#536 pins), the #548
BIL ratings CSV, the #486 remediation matchup build
(`data/processed/matchups-v2-remediation`), and the #487 lagged tracking release
(`data/processed/lagged-tracking-v2-1-release`).

This study follows the corrected #520 comparison
([`m11-final-supplement-v1.md`](m11-final-supplement-v1.md) §5–6): defense is tested as a
**component swap inside a working two-way model**, never ranked in isolation. The #520
robust reading — "DARKO's defensive component is the weak one; no single alternative
defense is better in both references and both cohorts" — is the hypothesis under test,
now with the level re-centring #520 said a real swap needs.

## STEP-0 API and coverage map (verified before coding)

| Source | Access path | Fields used | Clock / coverage |
| --- | --- | --- | --- |
| DARKO (`darko_dpm`) | `load_rating_adapter` → `replay.duckdb` DailyRatings (M9.6 archive) | `o_impact` (fixed offense), `d_impact` (base defense) | Daily pregame snapshots, seasons 2021–25 (161–165 days/season); two Cup-date carries handled by `replay_ratings` |
| EPM v2 (`epm_v2`) | canonical combined parquet via `canonical_parquet` under `m11_final.loaders` | `o_impact`, `d_impact` | Daily pregame snapshots Oct–Jul, seasons 2021–25; `fit_through = as_of − 1` |
| xPM (`xpm`) | canonical native parquet | `d_impact` (donor) | Game-day pregame snapshots, seasons 2021–25 (~160–165 days/season); `fit_through = as_of − 1` |
| ARC (`arc`) | canonical validation-v3 parquet | `d_impact` (donor) | Game-day pregame snapshots, seasons 2021–25 (~209–215 days/season, 365-day activity universe); `fit_through = as_of − 1` |
| BIL defense (#548) | ratings CSV read by `read_bil_ratings` (no API export existed; reader added here, `m12_impact.py` untouched) | `def_per100` (donor); `off_per100` only in the correction-fit residual | Per-origin rows for every eval-season game date (universe ∪ appearing players); folds 2022 (exploratory), 2023, 2024, 2025; file SHA-256 pinned (`7cdfb3f4…a8f06de6`, enforced at load), `net = off+def` and `residual_fit_through < origin_date` verified per row (2.5e-6 tolerance for 6-decimal CSV rounding) |
| Possessions | `load_rows` (M11 Rows) + registered Gold/Silver selections re-matched season-restricted from the #349 captures | `y` (points per 100), 5v5 player ids, day, playoff flag, context | Regular selections reproduce the frozen cohorts; base-arm calibrated MSE reproduces the benchmark **exactly** (gap 0.0, asserted ≤1e-4) |
| #486 playmaking | `matchups-v2-remediation/{season}.parquet` defender-game counts | trailing-365-day rates: assist, potential-assist, FTA, foul, TOV per 100 partial possessions | Rates use only games with `game_date < origin` in `[origin−365, origin)`; NaN counts fill 0 (the #486 builder rule) |
| #487 lagged tracking | `lagged-tracking-v2-1-release/lagged_{season}.parquet` | season-lagged per-36 rates: contests, deflections, charges, boxouts, loose balls | Row for target season S carries `source_season = S−1` (enforced at load: `source < target`); nothing same-season |

Sign/scale conventions were verified against #346/#548 before coding: `d_impact` /
`def_per100` are positive for better defense, player `net = off + def`, and a possession
prediction is `base + Σ offense − Σ defense` (points per 100 possessions). Donor support
on train defender appearances is 99.69–99.89% for xPM (minimum exact: 99.69% in the
2023 fold), 99.79–99.81% for ARC, and 100% for BIL (BIL rows cover every appearing
player by construction); on eval cohorts the family common panel keeps ≈98.7% of
registered possessions — ARC's activity universe accounts for ≈59–63% of the dropped
possessions per fold (2023: 1,646 of 2,625), the remainder being reference/donor
presence gaps.

## Design

**Arms (12).** Per reference family (`darko`, `epm`), the unchanged base plus five swaps
with offense held fixed: `+xpm_def`, `+arc_def`, `+bil_def`, and the two labelled BIL
corrections `+bil_def_playmaking_486`, `+bil_def_tracking_487`.

**Folds and training window.** Eval seasons 2023 (Gold 2023–24), 2024 (Gold 2024–25),
2025 (Silver 2025–26) on the registered regular-season selections. For fold Y the train
window is all regular possessions in BIL-coverage seasons strictly before Y
(2022 for Y=2023; 2022+2023 for Y=2024; 2022+2023+2024 for Y=2025). The 2022 season is
#548's labelled exploratory pre-cutoff fold; it is used only as strictly-earlier training
data here (centers/fits), never as an eval fold. Eval outcomes train nothing in their fold.

**Recentering.** Each substituted defense is recentered per fold so its
exposure-weighted mean over train defender appearances is zero (appearances where the
donor is present; centers recorded in the evidence). Base arms keep the exact M11 matched
view (per-snapshot centering), which the sanity check above proves byte-equivalent.

**Calibration.** Primary: frozen M11 possession heads — shared context head
(level + 8 gammas, fit through the pre-2023-07-01 development set) plus the reference
arm's frozen development intercept from the #349 benchmark manifest, applied to the
swapped net signal. Sensitivity (labelled): per-arm intercept refit on the fold train
window. The level-free `var_mse` view is invariant to either intercept and decides;
calibrated-view disagreements are reported, never used to override it.

**Corrections (separate labelled arms).** A ridge correction `gate · z·β` is added to the
BIL defense per defender. `z` uses train-only standardization; `β` is fit by possession-
level ridge on train residuals of the BIL-only prediction with an **unpenalised
intercept** (design and residual centred over the training window before the ridge;
α chosen by an inner chronological split centred the same way, relative grid
1e-4…1e-1 × mean diag X′X); no eval outcome touches the fit. Playmaking uses the #486
gate (pseudo-exposure 2500) over trailing 365-day evidence; tracking uses the
season-lagged build with gate = row present. Missing evidence ⇒ gate 0 ⇒ the
player-varying part of the correction is exactly zero (only the constant intercept
level remains, invisible to the level-free metric; verified on real data:
fallback-only possessions have Δvar vs the BIL-swap arm of exactly 0.0). One
consequence of the residual basis: corrections are fit against BIL-offense residuals
but scored under reference offense, so the intercept absorbs any train level misfit
of the whole BIL model (offense included) — only the player-varying part is a defense
signal, and calibrated deltas partly reflect that basis change.

**Panels, slices, intervals.** Each family is scored on its common panel: registered
possessions where the reference offense, reference defense, and every donor defense are
present for all ten players (n per arm-pair reported in the JSON; identical within a
family by construction). Paired week-cluster bootstrap, 10,000 draws, seed 535, for both
MSE and level-free deltas; improvement p-values feed the Holm correction on the primary
family (the two BIL swaps, 2 tests, pooled). Slices: opening-day (first registered date
of the season, n≈300 — descriptive only) vs in-season rest; low-minute harm slice
(any defender with <500 cumulative possessions before the origin in the loaded window);
playoffs separately under held regular-season checkpoint snapshots (the #520 protocol,
including BIL held at its last regular-season origin).

**Falsification (implemented in `verdict_for_swap`).** A swap is `supported` only if the
pooled level-free interval lies below zero, every per-season point estimate is ≤0,
the low-minute slice shows no significant harm, and (primary family) Holm rejects.
Level-shift-only gains (calibrated gain, level-free interval spanning zero), mixed-season
gains, and subgroup harm all retain the base defense.

## Results

### Pooled primary (level-free decides; calibrated MSE under the primary head)

**darko family, pooled n=619,239**

| Swap | Δvar_mse (level-free) [95% week] | ΔMSE calibrated | p(improve) | Low-minute Δvar |
| --- | ---: | ---: | ---: | ---: |
| `darko_plus_xpm_def` | -2.24 [-3.24, -1.21] | -3.08 | 0.0001 | -2.77 |
| `darko_plus_arc_def` | -2.22 [-3.44, -1.02] | -3.21 | 0.0003 | -2.63 |
| `darko_plus_bil_def` | +1.62 [+0.79, +2.47] | +0.62 | 1.0000 | -0.28 |
| `darko_plus_bil_def_playmaking_486` | +0.91 [-0.10, +1.95] | +1.08 | 0.9613 | -0.76 |
| `darko_plus_bil_def_tracking_487` | +0.49 [-0.63, +1.63] | +0.12 | 0.8063 | -0.90 |

**epm family, pooled n=619,186**

| Swap | Δvar_mse (level-free) [95% week] | ΔMSE calibrated | p(improve) | Low-minute Δvar |
| --- | ---: | ---: | ---: | ---: |
| `epm_plus_xpm_def` | -1.36 [-2.19, -0.49] | -2.74 | 0.0013 | -1.58 |
| `epm_plus_arc_def` | -1.08 [-2.13, -0.02] | -1.99 | 0.0238 | -1.51 |
| `epm_plus_bil_def` | +2.50 [+1.74, +3.28] | +1.61 | 1.0000 | +0.78 |
| `epm_plus_bil_def_playmaking_486` | +1.83 [+1.03, +2.64] | +8.06 | 1.0000 | +0.35 |
| `epm_plus_bil_def_tracking_487` | +1.37 [+0.51, +2.25] | +6.01 | 0.9991 | +0.18 |

### Per-season level-free deltas (primary calibration; sign pattern = stability)

**darko**

| Swap | 2023–24 | 2024–25 | 2025–26 |
| --- | ---: | ---: | ---: |
| `darko_plus_xpm_def` | -1.98 [-3.96, +0.05] | -2.30 [-4.16, -0.44] | -2.22 [-3.58, -0.92] |
| `darko_plus_arc_def` | -1.66 [-3.32, +0.05] | -2.00 [-3.92, +0.02] | -3.19 [-5.72, -0.65] |
| `darko_plus_bil_def` | +1.69 [+0.54, +2.92] | +1.92 [+0.21, +3.70] | +1.49 [+0.12, +2.90] |
| `darko_plus_bil_def_playmaking_486` | +1.41 [+0.27, +2.62] | +0.56 [-1.51, +2.59] | +0.51 [-1.20, +2.25] |
| `darko_plus_bil_def_tracking_487` | +0.54 [-0.81, +2.03] | +0.26 [-2.06, +2.40] | +0.19 [-1.68, +2.19] |

**epm**

| Swap | 2023–24 | 2024–25 | 2025–26 |
| --- | ---: | ---: | ---: |
| `epm_plus_xpm_def` | -1.57 [-3.39, +0.20] | -1.63 [-2.82, -0.48] | -0.63 [-1.97, +0.70] |
| `epm_plus_arc_def` | -1.16 [-2.63, +0.35] | -1.07 [-2.88, +0.68] | -1.30 [-3.42, +0.73] |
| `epm_plus_bil_def` | +2.12 [+0.82, +3.43] | +2.64 [+1.36, +3.93] | +2.99 [+1.57, +4.39] |
| `epm_plus_bil_def_playmaking_486` | +1.97 [+0.70, +3.26] | +1.26 [-0.10, +2.59] | +1.96 [+0.53, +3.34] |
| `epm_plus_bil_def_tracking_487` | +0.95 [-0.37, +2.26] | +0.87 [-0.69, +2.40] | +1.67 [+0.15, +3.19] |

### Sensitivity (train-window intercept refit) calibrated MSE deltas

**darko**

| Swap | 2023 | 2024 | 2025 |
| --- | ---: | ---: | ---: |
| `darko_plus_xpm_def` | -1.99 | -2.22 | -2.52 |
| `darko_plus_arc_def` | -1.66 | -1.86 | -3.07 |
| `darko_plus_bil_def` | +1.72 | +1.78 | +1.33 |
| `darko_plus_bil_def_playmaking_486` | +1.51 | +0.42 | +0.57 |
| `darko_plus_bil_def_tracking_487` | +0.51 | +0.59 | +0.28 |

**epm**

| Swap | 2023 | 2024 | 2025 |
| --- | ---: | ---: | ---: |
| `epm_plus_xpm_def` | -1.58 | -1.59 | -1.13 |
| `epm_plus_arc_def` | -1.06 | -1.00 | -0.98 |
| `epm_plus_bil_def` | +2.36 | +2.58 | +2.81 |
| `epm_plus_bil_def_playmaking_486` | +2.46 | +1.19 | +2.19 |
| `epm_plus_bil_def_tracking_487` | +0.56 | +1.06 | +1.95 |

### Playoff level-free deltas (held regular-season checkpoints; descriptive)

**2023 darko family, common panel n=12,940**

| Swap | Δvar_mse [95% week] |
| --- | ---: |
| `darko_plus_arc_def` | +3.22 [-3.38, +10.03] |
| `darko_plus_bil_def` | +2.51 [-1.32, +6.10] |
| `darko_plus_xpm_def` | +1.02 [-5.09, +8.20] |

**2023 epm family, common panel n=12,940**

| Swap | Δvar_mse [95% week] |
| --- | ---: |
| `epm_plus_arc_def` | +5.65 [-1.23, +12.26] |
| `epm_plus_bil_def` | +4.75 [+0.30, +7.70] |
| `epm_plus_xpm_def` | +3.14 [-3.84, +11.01] |

**2024 darko family, common panel n=13,785**

| Swap | Δvar_mse [95% week] |
| --- | ---: |
| `darko_plus_arc_def` | +0.09 [-7.11, +10.90] |
| `darko_plus_bil_def` | +2.83 [-2.29, +7.56] |
| `darko_plus_xpm_def` | -2.54 [-9.94, +4.57] |

**2024 epm family, common panel n=13,785**

| Swap | Δvar_mse [95% week] |
| --- | ---: |
| `epm_plus_arc_def` | +1.06 [-4.60, +8.62] |
| `epm_plus_bil_def` | +3.81 [+1.16, +7.69] |
| `epm_plus_xpm_def` | -1.80 [-7.89, +2.44] |

**2025 darko family, common panel n=13,678**

| Swap | Δvar_mse [95% week] |
| --- | ---: |
| `darko_plus_arc_def` | -3.51 [-14.48, +7.41] |
| `darko_plus_bil_def` | -1.07 [-4.03, +1.11] |
| `darko_plus_xpm_def` | -4.06 [-13.08, +2.53] |

**2025 epm family, common panel n=13,678**

| Swap | Δvar_mse [95% week] |
| --- | ---: |
| `epm_plus_arc_def` | -0.30 [-5.32, +5.68] |
| `epm_plus_bil_def` | +1.28 [-4.53, +7.04] |
| `epm_plus_xpm_def` | -1.93 [-8.28, +1.56] |

### Opening-day vs rest (darko family, level-free point deltas; opening n≈300, descriptive only)
- 2023 `opening_day` n=337: {'darko_plus_arc_def': 16.2, 'darko_plus_bil_def': -13.3, 'darko_plus_bil_def_playmaking_486': -8.6, 'darko_plus_bil_def_tracking_487': -14.0, 'darko_plus_xpm_def': -35.4}
- 2023 `in_season_rest` n=207362: {'darko_plus_arc_def': -1.7, 'darko_plus_bil_def': 1.7, 'darko_plus_bil_def_playmaking_486': 1.4, 'darko_plus_bil_def_tracking_487': 0.6, 'darko_plus_xpm_def': -1.9}
- 2024 `opening_day` n=228: {'darko_plus_arc_def': 6.5, 'darko_plus_bil_def': 14.1, 'darko_plus_bil_def_playmaking_486': 6.0, 'darko_plus_bil_def_tracking_487': 16.5, 'darko_plus_xpm_def': 22.6}
- 2024 `in_season_rest` n=205058: {'darko_plus_arc_def': -2.1, 'darko_plus_bil_def': 1.9, 'darko_plus_bil_def_playmaking_486': 0.5, 'darko_plus_bil_def_tracking_487': 0.2, 'darko_plus_xpm_def': -2.3}
- 2025 `opening_day` n=298: {'darko_plus_arc_def': 17.7, 'darko_plus_bil_def': 6.5, 'darko_plus_bil_def_playmaking_486': 8.7, 'darko_plus_bil_def_tracking_487': -4.3, 'darko_plus_xpm_def': 1.6}
- 2025 `in_season_rest` n=205956: {'darko_plus_arc_def': -3.2, 'darko_plus_bil_def': 1.5, 'darko_plus_bil_def_playmaking_486': 0.5, 'darko_plus_bil_def_tracking_487': 0.2, 'darko_plus_xpm_def': -2.2}

### Verdicts
- `darko_plus_arc_def`: **supported_gain_development_evidence** (pooled Δvar -2.22, per-season {'2023': -1.66, '2024': -2.0, '2025': -3.19}, low-minute -2.63)
- `darko_plus_bil_def`: **retain_base_no_supported_level_free_gain** (pooled Δvar +1.62, per-season {'2023': 1.69, '2024': 1.92, '2025': 1.49}, low-minute -0.28)
- `darko_plus_bil_def_playmaking_486`: **retain_base_no_supported_level_free_gain** (pooled Δvar +0.91, per-season {'2023': 1.41, '2024': 0.56, '2025': 0.51}, low-minute -0.76)
- `darko_plus_bil_def_tracking_487`: **retain_base_no_supported_level_free_gain** (pooled Δvar +0.49, per-season {'2023': 0.54, '2024': 0.26, '2025': 0.19}, low-minute -0.90)
- `darko_plus_xpm_def`: **supported_gain_development_evidence** (pooled Δvar -2.24, per-season {'2023': -1.98, '2024': -2.3, '2025': -2.22}, low-minute -2.77)
- `epm_plus_arc_def`: **supported_gain_development_evidence** (pooled Δvar -1.08, per-season {'2023': -1.16, '2024': -1.07, '2025': -1.3}, low-minute -1.51)
- `epm_plus_bil_def`: **retain_base_no_supported_level_free_gain** (pooled Δvar +2.50, per-season {'2023': 2.12, '2024': 2.64, '2025': 2.99}, low-minute +0.78)
- `epm_plus_bil_def_playmaking_486`: **retain_base_no_supported_level_free_gain** (pooled Δvar +1.83, per-season {'2023': 1.97, '2024': 1.26, '2025': 1.96}, low-minute +0.35)
- `epm_plus_bil_def_tracking_487`: **retain_base_no_supported_level_free_gain** (pooled Δvar +1.37, per-season {'2023': 0.95, '2024': 0.87, '2025': 1.67}, low-minute +0.18)
- `epm_plus_xpm_def`: **supported_gain_development_evidence** (pooled Δvar -1.36, per-season {'2023': -1.57, '2024': -1.63, '2025': -0.63}, low-minute -1.58)

### Correction fits and coverage

| Fold | Kind | α | Resid mean (intercept) | Train resid MSE before → after | Mean gate |
| --- | --- | ---: | ---: | ---: | ---: |
| 2023 | playmaking_486 | 4,536.3 | −1.68 | 14033.3 → 14030.3 | 0.54 |
| 2023 | tracking_487 | 33,541.3 | −1.68 | 14033.3 → 14030.0 | 0.91 |
| 2024 | playmaking_486 | 9,890.8 | −1.26 | 14096.8 → 14094.6 | 0.54 |
| 2024 | tracking_487 | 62.9 | −1.26 | 14096.8 → 14093.8 | 0.89 |
| 2025 | playmaking_486 | 14.5 | −1.34 | 14184.6 → 14181.9 | 0.52 |
| 2025 | tracking_487 | 102,261.8 | −1.34 | 14184.6 → 14181.3 | 0.89 |

- Playmaking: every common-panel defender has some trailing-365-day exposure (fallback
  population is empty in all folds; the gate itself averages only ≈0.52–0.54, so the
  correction is heavily shrunk). `potential_assists` is identically zero in the
  remediation build, so `potential_assist_rate` carries no signal (β = 0 in every fold) —
  a data limitation of the build, recorded rather than repaired.
- Tracking: 89–91% mean defender coverage (row present), 60–66% of possessions fully
  covered; fallback-only possessions are 0.04–0.05% of the panel and their level-free
  corrected-vs-BIL delta is exactly 0.0 (only the constant intercept remains there),
  so no tracking-subset-only gain can qualify: verdicts are taken on the full panel
  with fallback included. Descriptively, the tracking correction moves the BIL swap
  toward the base (darko Δvar +1.62 → +0.49; epm +2.50 → +1.37) but does not cross it.
  Against the BIL swap itself (darko family, point estimates), fully-supported
  possessions improve in every fold (−1.25/−1.32/−2.14) and partial possessions
  improve in 2023–24 (−1.13/−2.51) but not 2025–26 (+0.15): the gain is not
  subset-only, it is simply insufficient.
- Playmaking moves the BIL swap toward the base in both families (darko +1.62 → +0.91;
  epm +2.50 → +1.83; epm 2023 fold +2.12 → +1.97) but remains worse than the base in
  every fold. Neither correction is supported in either family. (Pre-repair, without
  the intercept, these arms read +1.58/+2.66/+0.81/+1.69 — the level soak inflated
  their error; see the repair note at the top.)

### Reading against #520

- **Replicated with recentering.** xPM and ARC defense improve DARKO level-free in all
  three seasons here, matching #520's Gold+Silver swaps (−2.32/−2.21 and −1.75/−2.98
  there; −2.24 and −2.22 pooled here), now after train-window re-centring and with
  week-cluster intervals. With EPM v2 as reference, xPM defense again improves
  (pooled −1.36 [−2.19, −0.49]; #520 found it significant in Gold only), and ARC
  defense is now marginally significant pooled (−1.08 [−2.13, −0.02]) where #520's
  per-cohort game-clustered intervals spanned zero — treat the EPM-family ARC result
  as borderline secondary evidence, not a primary claim.
- **BIL defense does not beat either base.** The #548 defense (box prior with steals
  held back + on-court residual) is *worse* level-free than both DARKO
  (+1.62 [+0.79, +2.47]) and EPM v2 (+2.50 [+1.74, +3.28]): both pooled week intervals
  exclude zero on the positive side. (The Holm-corrected improvement-direction
  p-values are 1.0 — Holm tests improvement and finds none; the "worse" reading rests
  on the intervals, not on Holm.) This is consistent with #548's own finding that the
  defense prior is near-empty (SD ≈ 0.08 pp100 without steals) and that its gain over
  on-court-only was offense-driven. Retain both base defenses over the BIL defense.
- **Multiplicity (secondary context, recorded in the evidence as
  `secondary_multiplicity`).** Holm over the four secondary xPM/ARC swaps rejects all
  four (epm+ARC p_holm = 0.024); Holm over all ten non-base arms retains the other
  three but epm+ARC fails (p_holm = 0.167), consistent with its borderline-secondary
  labelling above. The primary family (2 BIL tests) is corrected separately.
- **Sensitivity mostly agrees.** Train-window intercept refits leave every verdict
  unchanged, but two near-zero calibrated deltas in the 2025 darko family do change
  sign under the refit (BILdef primary ΔMSE −0.81 vs sensitivity +1.33; tracking
  −0.004 vs +0.28) — trivial magnitudes, reported for completeness; no verdict is a
  level artifact of the frozen intercept.
- **Playoffs decide nothing** (held checkpoints, 12.9–13.8k possessions/season): most
  intervals span zero, and the two exceptions exclude zero toward *worse* —
  epm+BILdef 2023 +4.75 [+0.30, +7.70] and 2024 +3.81 [+1.16, +7.69]. No playoff gain
  is claimed for any arm.

## Limitations

- Gold 2023–25 was previously inspected and Silver 2025–26 is development-exposed:
  every number here is retrospective development evidence on exposed folds.
- Train windows start at the 2022 season because BIL ratings begin with #548's
  exploratory fold; centers and correction fits for the 2023 fold rest on that single
  pre-cutoff season. Donor centers for xPM/ARC use the same BIL-coverage window for
  comparability, though those donors have 2021 snapshots.
- Tracking evidence is season-lagged (source season = target − 1) and its clock is the
  build's retrospective season clock, not a witnessed pregame timestamp; playmaking
  evidence is trailing-365-day strictly-earlier but equally retrospective as a build.
- Opening-day slices are ~300 possessions: the wild point estimates there (e.g.
  −35.4 for xPM-into-DARKO in 2023) are noise-shaped and carry no verdict weight.
- The common panel is set by the strictest donor (ARC's activity universe); ≈1.3% of
  registered possessions — disproportionately cold/low-minute players — are excluded
  from scoring, so panel claims do not automatically extend to unsupported players.
  The low-minute slice is defined within the loaded 2021–25 window, not career totals.
- Correction α selection uses a single inner chronological split; with one train
  season (2023 fold) that split is coarse. Corrections are labelled exploratory arms,
  not tuned candidates.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src PATH="$ROOT/.venv/bin:$PATH" OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
python -m pytest tests/test_m12_defense_swaps.py -q
EV=$(mktemp -d /private/tmp/bil549.XXXXXX)
# BIL ratings come from the cached #548 run (regenerate with bil.models.m12_impact if absent):
python -m bil.models.m12_defense_swaps \
  --data "$ROOT/data" \
  --bil-ratings /private/var/folders/3v/1hxvmw1s3_sdqzk17lv2bmgc0000gn/T/opencode/m12548/ratings.csv \
  --output "$EV/evidence.json"   # must not exist; outside the repo
```

Reference run (this note): evidence JSON SHA-256 `31819df7…598a2`, module SHA-256
`2a526720…ef873` (recorded in the JSON), 10.6 s, peak RSS 2.44 GiB, 10,000 draws seed 535.
Pre-repair evidence (correction arms without intercept): `/private/tmp/opencode-549/evidence-final.json`.
The #548 ratings reuse is legitimate here: BIL defense values are frozen inputs fitted
without eval-fold outcomes in their own fold (#548 scheme), the swap evaluation reads no
eval outcome into any center, calibration, or correction fit, and the CSV hash is recorded
in the evidence. Regenerating it costs ≈263 s (see `m12-impact-issue-548.md`).
