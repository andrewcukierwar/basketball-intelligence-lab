# Issue #629: Era-1 mask router, masked box head, and box-withholding bridge

Implements item 5 of the #492 tractable scope (specified in PR #626, contract
`docs/research/tiered-historical-impact-contract.md` §§2, 4, 5, 6, 7 as amended
by ADR-0077) in additive new code only: `src/bil/models/historical_tier.py`
and `scripts/historical_bridge_v3.py`. The #626 canonicalizer
(`bil.data.historical_box_era1`), `bil.models.spm`, and all frozen modules are
untouched. No network access, no capture execution.

## 1. Canonicalizer input schema (STEP-0 map, verified against source)

`canonicalize_league_game_log` (`era1-leaguegamelog-v1`) emits per-game rows:

`schema_version, season_start_year, season_type, grain (player|team),
person_id, player_name, team_id, team_name, franchise_team_id,
team_mapping_state (mapped|dim_not_provided), team_abbr, opp_abbr, home_away,
game_id, game_date, is_win, games_started, minutes, minutes_state
(recorded|missing_not_recorded), feature_rate_basis
(recorded_minutes|per_game_count), fgm, fga, fg3m, fg3a, ftm, fta, oreb, dreb,
reb, reb_state (missing_not_recorded|total_only|split_recorded), ast, tov,
stl, blk, pf, pts, fg_pct, fg2_pct, fg3_pct, ft_pct, plus_minus (always NULL),
plus_minus_raw, plus_minus_state (era1_unavailable_null), missing_fields`.

The era null-map is imported, never copied: `FIRST_RECORDED` (reb 1950, minutes
1951, games_started 1970, oreb/dreb/stl/blk 1973, tov_player 1977, tov_team
1973, fg3m/fg3a 1979) and `era_recorded_fields(season, grain)` from the
canonicalizer. Structurally absent columns are NULL and propagate as NULL.

Feature definitions align with `bil.features.box`: per-36 rates are ratios of
summed counts to summed minutes over covered appearances; percentages are
ratios of summed components over appearances where both are known; no covered
appearance yields NULL with coverage retained.

## 2. Router as implemented (contract §2)

`mask_from_season(season)` derives the availability mask over
`{minutes, reb, oreb, dreb, stl, blk, tov, fg3a}` from the canonicalizer
null-map. `select_side_head(side, mask)` picks, per side independently, the
first head in the fixed `SIDE_HEADS` precedence ladder whose required mask is
a subset of the available mask:

| Side | Precedence (most specific first) |
| --- | --- |
| Offense | `full_per36_offense` (1979+, all box features) → `no3pa_per36_offense` (1977+) → `pre_tov_per36_offense` (1973+) → `totalreb_per36_offense` (1951+) → `per_game_count_offense` (1946–51) → `intercept_only_offense` |
| Defense | `full_per36_defense` (1973+) → `totalreb_per36_defense` (1951–72, total REB only) → `per_game_count_defense_with_reb` (1950–51) → `per_game_count_defense` (1946–49, PF/game only) → `intercept_only_defense` |

Sub-era mask classes: `1946_pre_minutes_no_reb`, `1950_total_reb_pre_minutes`,
`1951_minutes_total_reb`, `1973_split_reb_no_tov_no_3pa`, `1977_tov_no_3pa`,
`1979_full`.

Binding rules enforced in code:

- **No mean-filling on this path.** `historical_tier.py` never imports the
  box-SPM prior module (a test asserts the banned class name and module path
  are absent from the source). Missing features are handled by routing to a
  head that does not need them, or -- when a selected feature value is absent
  for a player -- by that side's flagged intercept. Training is
  listwise-complete per head (excluded rows counted on the trained head),
  never filled.
- Every prediction carries `mask_class`, both head ids, both bases, fallback
  flags, and missing-feature lists.
- A model trained for one mask refuses a mask that selects different heads
  (`ValueError`: train the fallback head; never borrow a fuller head).
- Pre-minutes seasons (season-start < 1951, i.e. 1946–47..1950–51) use the
  per-game-count head only: per-36 features are NULL by construction, never
  synthesized. Exposure for centering/bands is appearances there, minutes
  afterward (the §4 switch, versioned by mask class).
- Total-REB path (1950–73): `reb_per_game` pre-minutes, `reb_per_36` after;
  `oreb`/`dreb` splits stay NULL for the whole span and are never imputed
  from the total. A modern `reb` total is recomputed from `oreb+dreb` only
  where both are present. Pre-1979 `fg2_pct = fgm/fga`.

## 3. Head training honesty

There are **no Era-1-native labels** (1946–93 game data remains blocked on the
#502 maintainer pilot). Every head trained through this module therefore
carries `training_label = masked_modern_simulation_no_era1_native_labels`:
modern player-seasons with sub-era masks applied, fit with an SPM-style
weighted ridge (exposure weights `x/(x+1000)`, ridge 0.05, fit-only
standardization) but with mask-excluded features absent from the head rather
than filled. Deployment on real Era-1 rows before #502 would be backward
extrapolation of modern coefficients and must be labelled as such (contract §3).

Uncertainty (§5): empirical bands in cells of side × exposure decile ×
mask class, with leave-one-season-out ±1.96 coverage (the gated quantity;
in-sample coverage is a diagnostic). The module implements its own minimal
parallel band code mirroring bridge-validation-v2 semantics -- importing the
v2 *script* would drag its database-driver imports into this
filesystem-free module.

Identity gates (§7) are wired as `validate_identity_gates(...)` over supplied
artifacts: (A) `player_dim` uniqueness/positivity with Mikan 600012 canary,
(B) `source_player_xwalk` 1-to-1 conflicts, (C) `team_season_dim` mapping
conflicts plus the recorded Charlotte …2740 → …2766 decision, (D)
`game_xwalk` source-key uniqueness, plus a canonical-row cross-check. Each
gate is `not_provided` -- and fails the overall verdict -- when its artifact
is absent. ABA canaries (Erving, Barry) are recorded `untested` with the
reason "no ABA source_player_xwalk rows supplied (no ABA data)".

## 4. Box-withholding bridge results (contract §6 frozen design, executed)

Runner: `scripts/historical_bridge_v3.py` (new; the v2 script is untouched;
refuses to overwrite its output). Primary window: SPM-pinned player-log
seasons 2005, 2006, 2007, 2015, 2016, 2018–2022 (played appearances only),
labels = LEBRON RAPM v3 `classic_A` off/def, both-side possessions ≥ 1000:
**n = 3,356 player-seasons, 1,055 players**. LOSO training per mask;
paired player-cluster bootstrap CIs, 2,000 draws, seed 535. Runtime 5.1 s.
Zero-baseline RMSE: offense 2.382, defense 1.892, total 2.935.

| Mask class | Offense ΔRMSE vs full [95% CI] | Defense ΔRMSE [CI] | Total ΔRMSE [CI] | Band ratio O/D/T | LOSO cov. O/D/T |
| --- | --- | --- | --- | --- | --- |
| 1979_full (reference) | 0 (ref, RMSE 1.435) | 0 (1.131) | 0 (1.977) | 1.000 / 1.000 / 1.000 | .953 / .953 / .949 |
| 1977_tov_no_3pa | −0.082 [−0.114, −0.051] | 0.000 [0, 0]¹ | −0.060 [−0.087, −0.032] | 0.943 / 1.000 / 0.970 | .947 / .953 / .948 |
| 1973_split_reb_no_tov_no_3pa | +0.037 [+0.002, +0.070] | 0.000 [0, 0]¹ | +0.083 [+0.050, +0.113] | 1.026 / 1.000 / 1.042 | .950 / .953 / .952 |
| 1951_minutes_total_reb | +0.051 [+0.015, +0.085] | +0.271 [+0.229, +0.315] | +0.280 [+0.228, +0.332] | 1.036 / 1.240 / 1.142 | .948 / .949 / .948 |
| 1950_total_reb_pre_minutes | −0.116 [−0.155, −0.078] | +0.385 [+0.336, +0.435] | +0.092 [+0.024, +0.161] | 0.919 / 1.340 / 1.047 | .950 / .948 / .944 |
| 1946_pre_minutes_no_reb | −0.116 [−0.155, −0.078] | +0.562 [+0.499, +0.626] | +0.235 [+0.152, +0.309] | 0.919 / 1.497 / 1.119 | .950 / .950 / .947 |

¹ Defense heads are identical from 1973 up (the defense ladder is already full
in 1973), so defense deltas there are exactly zero by construction.

Reading against the preregistered §6 expectations (failures are findings):

- **LOSO coverage passes everywhere**: every side × mask cell is in
  [0.944, 0.953] ⊂ [0.90, 0.98].
- **Defense widening is cleanly monotone** in mask strictness
  (1.000 → 1.240 → 1.340 → 1.497 as recording thins 1973 → 1951 → 1950 → 1946),
  and the pre-minutes classes are the widest defense bands, as §5 requires.
- **Offense fails the ≥1.00 expectation at the extremes**: the per-game-count
  offense head is *better* than the full per-36 head on modern masked data
  (ratio 0.919, CI excludes 0), and dropping the 3PT features also helps
  (0.943). Plausible causes, recorded not tuned away: per-game counts absorb
  minutes/role volume that per-36 rates discard, and the full head pays for
  133 intercept fallbacks (players with a missing required percentage, e.g.
  no covered FTA base) that the per-game head does not. The §6 expectation
  "bands widen per mask" therefore holds for defense/total at severe masks
  but **not** as a blanket offense claim; Era-1 offense bands must be
  published from these empirical mask-class bands, not assumed wider.
- Total is non-monotone in the middle (1951 ratio 1.142 > 1946 ratio 1.119)
  because the 1951 offense head loses to both neighbors while its defense
  loss is smaller than the per-game defense loss.

Extension (temporal holdout, heads trained on the primary window; 2023–24 +
2024–25 `issue-52-v1` logs, n = 703): RMSE order matches the primary window
(defense 1.796 @1946 → 1.158 @1979; offense best at the per-game masks,
1.398 vs 1.458 full). No CIs are claimed for the extension.

W2 audit (2013–17 / 2023–26): canonical `model_row.parquet` builds exist for
every requested season **including 2017-18** (newer row builds), but 2017-18
has no `classic_A` descriptive label and sat outside the frozen bridge-v2
canonical set, so it stays excluded with that reason recorded in the runner
output. 2015/2016 are inside the primary bridge; 2023/2024 are the temporal
extension; 2025 (`issue-133-r3` rows exist) has labels but no pinned
player-log snapshot in the SPM pins, so no 2025 bridge number is claimed.
This is a box-withholding bridge, not a refit of the v2 Era2-vs-Era3
tracking arms (those remain as executed in bridge-validation-v2).

## 5. Remaining gaps

- **1946–93 data blocked on #502**: no Era-1 rows can be routed for real
  until the pilot capture lands; the canonicalizer + router are ready for it.
- **ABA canaries untested** (Erving/Barry): no ABA xwalk data; gate B reports
  `untested` by design.
- **Bronze 1996–2002 L-tier**: the W1 bronze extension (contract §6) still
  needs the versioned BPM bronze build; nothing here supplies it.
- Era-1-native labels, when they exist, must replace the masked-modern
  simulation label before any Era-1 rating is published as calibrated.
- Offense mask-class band ratios < 1 (above) bound any claim that withholding
  box inputs mechanically widens offense error in this simulation.

## 6. Verification (this run)

- `tests/test_historical_tier.py` (bronze tests preserved; router tests
  appended): **23 passed** -- mask boundaries vs `FIRST_RECORDED`, precedence
  per sub-era, banned-path source assertion, masked-feature exclusion,
  flagged-intercept fallback, fuller-head borrowing refusal, pre-minutes
  per-game aggregation (no fabricated per-36), total-REB path, canonicalizer
  row flow-through, synthetic monotone band widening, identity-gate
  pass/failures + ABA canaries, FS-free import without the database driver.
- Existing historical suites unaffected: `test_historical_box`,
  `test_historical_box_era1`, `test_historical_tier`,
  `test_historical_bridge_validate`, `test_capture_era1` -- **89 passed**.
  Tier + bridge + box-features subset: **56 passed**.
- Full suite (excluding the tier file, run separately above):
  **2,727 passed, 4 skipped** in 159 s.
- `ruff check` + `ruff format --check` clean on touched files; `mypy` strict
  clean on all 297 source files.
- Layout sims: new test file passes in a clean copy (no `data/`) and against
  a copied installed-package layout (23 passed each). A true pip-installed
  layout could not be built here (the venv has no pip), so the package-copy
  layout is the evidence.
- Real bridge run: 5.1 s, refuse-overwrite verified; output JSON under `/tmp`
  (not committed), numbers above.
