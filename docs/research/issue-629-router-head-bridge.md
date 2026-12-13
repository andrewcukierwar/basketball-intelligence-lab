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
appearance yields NULL with coverage retained. A percentage whose summed
denominator is zero (e.g. `fg3_pct` for a player with zero recorded 3PA) is
likewise NULL -- recorded zero attempts, not missing data -- and the row
routes per-row (§2) to a head that does not need that percentage.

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
  are absent from the source). Routing is per-row as well as per-mask: each
  side routes to the most specific trained ladder head whose features are
  **all present for that row** (a zero-3PA player routes from the full head
  to `no3pa_per36_offense`, not to an intercept). The flagged intercept is
  used only when no non-intercept head is complete for the row. Training
  fits every ladder head eligible under the mask, listwise-complete on that
  head's own features only: a row is excluded only from heads whose features
  it lacks, counted per head (`n_excluded_train`), never filled.
- Every prediction carries `mask_class`, both routed head ids, both bases,
  fallback flags, and the primary head's missing-feature list for the row
  (why routing descended; empty when the primary head scored it).
- A model trained for one mask refuses a mask that selects different
  primary heads (`ValueError`: train the fallback head; never borrow a
  fuller head).
- Pre-minutes seasons (season-start < 1951, i.e. 1946–47..1950–51) use the
  per-game-count head only: per-36 features are NULL by construction, never
  synthesized. Training weights are the caller's SPM possession-exposure
  weights `x/(x+1000)` for **every** head, pre-minutes heads included; the
  appearances-vs-possessions switch applies only to band decile exposure
  (appearances pre-minutes, possessions afterward), not to training weights.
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
`game_xwalk` source-key uniqueness, plus a canonical-row cross-check. A gate
is `passed` only on an explicit `pass`; each gate is `not_provided` -- and
fails the overall verdict (`overall_ok` requires every gate passed) -- when
its artifact is absent, so no-artifact calls can never report ok. Gate C
additionally **fails when no …2740 row is present** in the supplied
`team_season_dim` input: the recorded Charlotte decision requires the row,
not merely the absence of a wrong mapping. ABA canaries (Erving, Barry) are
always emitted, recorded `untested` with the reason "no ABA
source_player_xwalk rows supplied (no ABA data)" whenever no ABA rows are
present, including when no xwalk rows are supplied at all.

## 4. Box-withholding bridge results (contract §6 frozen design, executed)

Runner: `scripts/historical_bridge_v3.py` (new; the v2 script is untouched;
refuses to overwrite its output). Primary window: SPM-pinned player-log
seasons 2005, 2006, 2007, 2015, 2016, 2018–2022 (played appearances only),
labels = LEBRON RAPM v3 `classic_A` off/def, both-side possessions ≥ 1000:
**n = 3,356 player-seasons, 1,055 players**. LOSO training per mask;
paired player-cluster bootstrap CIs, 2,000 draws, seed 535. Runtime 6.1 s
(repair rerun; see the routing correction note below the table).
Zero-baseline RMSE: offense 2.382, defense 1.892, total 2.935.

| Mask class | Offense ΔRMSE vs full [95% CI] | Defense ΔRMSE [CI] | Total ΔRMSE [CI] | Band ratio O/D/T | LOSO cov. O/D/T |
| --- | --- | --- | --- | --- | --- |
| 1979_full (reference) | 0 (ref, RMSE 1.351) | 0 (1.131) | 0 (1.933) | 1.000 / 1.000 / 1.000 | .950 / .953 / .949 |
| 1977_tov_no_3pa | +0.002 [−0.018, +0.022] | 0.000 [0, 0]¹ | −0.016 [−0.037, +0.005] | 1.002 / 1.000 / 0.992 | .947 / .953 / .948 |
| 1973_split_reb_no_tov_no_3pa | +0.121 [+0.098, +0.145] | 0.000 [0, 0]¹ | +0.126 [+0.099, +0.153] | 1.090 / 1.000 / 1.065 | .950 / .953 / .952 |
| 1951_minutes_total_reb | +0.136 [+0.112, +0.161] | +0.271 [+0.229, +0.315] | +0.324 [+0.275, +0.372] | 1.101 / 1.240 / 1.167 | .948 / .949 / .948 |
| 1950_total_reb_pre_minutes | −0.031 [−0.065, +0.002] | +0.385 [+0.336, +0.435] | +0.136 [+0.069, +0.204] | 0.977 / 1.340 / 1.070 | .950 / .948 / .944 |
| 1946_pre_minutes_no_reb | −0.031 [−0.065, +0.002] | +0.562 [+0.499, +0.626] | +0.278 [+0.198, +0.350] | 0.977 / 1.497 / 1.144 | .950 / .950 / .947 |

¹ Defense heads are identical from 1973 up (the defense ladder is already full
in 1973), so defense deltas there are exactly zero by construction.

**Repair note (review of b6338a7):** the first bridge run routed every row
missing any full-head feature to the full head's intercept. All 133 such
fallbacks were zero-3PA players (`fg3_pct` undefined at 3PA = 0, recorded
zero attempts, 8 of 9 offense inputs present), which manufactured the
previous 1977 Δ −0.082 and the "dropping 3PT helps" reading. Per-row ladder
routing (above) sends those rows to `no3pa_per36_offense`: fallbacks are now
0 in every mask, routed counts are recorded per mask in the evidence, and
the 1979 reference itself improves (offense RMSE 1.435 → 1.351). A
programmatic diff against the b6338a7 evidence confirms only B1-affected
offense/total numbers moved: every masked-side RMSE and every defense
number is byte-identical, because the masked heads and their training rows
did not change — only the reference's per-row routing did.

Reading against the preregistered §6 expectations (failures are findings):

- **LOSO coverage passes everywhere**: every side × mask cell is in
  [0.944, 0.953] ⊂ [0.90, 0.98].
- **Defense widening is cleanly monotone** in mask strictness
  (1.000 → 1.240 → 1.340 → 1.497 as recording thins 1973 → 1951 → 1950 → 1946),
  and the pre-minutes classes are the widest defense bands, as §5 requires.
- **Offense vs the ≥1.00 expectation, restated:** at 1977 the ratio is now
  1.002 with Δ +0.002 [−0.018, +0.022] — dropping the 3PT features neither
  helps nor hurts measurably (the previous "helps" claim was the routing
  artifact above). At 1973/1951 the offense losses are now larger against
  the repaired reference (+0.121 / +0.136, CIs exclude 0). The per-game-count
  offense head's point ratio is still below 1 (0.977) but its Δ CI now spans
  zero (−0.031 [−0.065, +0.002]): per-game counts absorbing role volume
  remains a plausible mechanism, but on this evidence the per-game head is
  **not shown better** than the full head. Era-1 offense bands must be
  published from these empirical mask-class bands, not assumed wider.
- Total is non-monotone in the middle (1951 ratio 1.167 > 1946 ratio 1.144)
  because the 1951 offense head loses to both neighbors while its defense
  loss is smaller than the per-game defense loss.

Extension (two-season temporal holdout, heads trained on the primary window;
2023–24 **and** 2024–25 `issue-52-v1` logs, n = 703 player-seasons across
both seasons): defense ordering unchanged (1.796 @1946 → 1.158 @1979-full
defense heads). Offense ordering restated post-repair: 1977 no-3PA lowest
(1.355), then per-game masks (1.398), then full (1.412; was 1.458 before the
routing repair — 13 of 703 extension rows are zero-3PA and now route to
no3pa instead of intercept), then 1973 (1.472), then 1951 (1.485). Total
ordering: 1977 (1.933) < 1979 (1.988) < 1973 (2.100) < 1950 (2.242) < 1951
(2.302) < 1946 (2.381). Intercept fallbacks in the extension are 0 in every
mask on both sides (per-mask routed-head counts are in the evidence JSON).
No CIs are claimed for the extension.

W2 audit (2013–17 / 2023–26): canonical `model_row.parquet` builds exist for
every requested season **including 2017-18** (newer row builds), but 2017-18
has no `classic_A` descriptive label and sat outside the frozen bridge-v2
canonical set, so it stays excluded with that reason recorded in the runner
output. 2015/2016 are inside the primary bridge; 2023-24 and 2024-25 are the
temporal extension via their pinned `issue-52-v1` snapshot choice. 2025-26
is **not** scored for a different, stated reason: its player logs exist in
two snapshots (`issue-133-r3-v1`, `r1-v1`) with no pinned choice between
them in the SPM pins or `EXTENSION_LOGS` -- inventing a choice would be an
unpinned decision, so 2025-26 is inventoried in the W2 audit (with this
reason in the evidence JSON) but no 2025 bridge number is claimed. This is a
box-withholding bridge, not a refit of the v2 Era2-vs-Era3 tracking arms
(those remain as executed in bridge-validation-v2).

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

## 6. Verification (this run, incl. b6338a7 review repairs)

- `tests/test_historical_tier.py` (bronze tests preserved; router tests
  appended): **28 passed** -- mask boundaries vs `FIRST_RECORDED`, precedence
  per sub-era, banned-path source assertion, masked-feature exclusion,
  per-row ladder routing (zero-3PA row routes to the no3pa head, never
  intercept; intercept only when no head is complete), fuller-head borrowing
  refusal, pre-minutes per-game aggregation (no fabricated per-36), total-REB
  path, canonicalizer row flow-through, synthetic band unit test **plus** a
  real-path widening test (masked vs full bands through the actual
  fit/predict bridge), identity gates (no-artifact `overall_ok` is false and
  canaries always present; Charlotte row required; game key 0 is a real
  key), FS-free import without the database driver.
- Existing historical suites unaffected: `test_historical_box`,
  `test_historical_box_era1`, `test_historical_tier`,
  `test_historical_bridge_validate`, `test_capture_era1` -- **94 passed**.
- `ruff check` clean repo-wide; `ruff format` applied to touched files;
  `mypy` strict clean on the touched module/script (and, at first delivery,
  all 297 source files).
- Layout sims: tier tests pass in a clean copy (no `data/`, 28 passed) and
  the module imports from a copied package-only layout. A true
  pip-installed layout could not be built here (the venv has no pip), so
  the package-copy layout is the evidence.
- Real bridge rerun after repairs: 6.1 s to a new `/tmp` path, refuse-
  overwrite verified on second run; output JSON under `/tmp` (not
  committed), numbers above. Programmatic diff vs the b6338a7 evidence:
  all masked-side RMSEs and all defense numbers identical; only the 1979
  offense/total reference (and every Δ/ratio against it) moved, as the
  repair note in §4 states. Full-suite totals from first delivery
  (2,727 passed, 4 skipped excl. tier file) are not reclaimed here; the
  repair changes are covered by the 94-test historical subset above.
