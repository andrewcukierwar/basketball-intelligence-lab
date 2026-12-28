# APEX v3 (`apex-m16-v3`): Tracked Downstream Runner, Live T-0 Confirmed Lineups, Totals/Playoffs Study & 2027 Prospective Pre-Registration

**Original** model, **Experimental** result. `retrospective_exposed` for `2024–26` & `2026–27` YTD (`prospective_claim: false`); **prospective protocol registered** (`apex-preregistration-2027-v1`) for unexposed regular-season (`002`) games **`2027-01-01` – `2027-04-11`** (`725` games, `15` weeks).
`Relates to #996` (keeps Issue #996 open for rebuilding upstream `stage41a` `minutes_v2` with `v4` coaches and migrating upstream `minutes_v2`/`ratings`/`team`/`enrich` builders into `src/bil`).
[ADR-0144](../DECISIONS.md#adr-0144--apex-m16-v3-tracked-downstream-runner-live-t-0-tipoff-rescoring-totalsplayoffs-study-and-2027-prospective-pre-registration) · [Prior v2 report + real-finals Erratum](apex-m16-v2-2026-27.md)

## 1. Issue #996 Progress & Remaining Scope

Building on PR #997 (`apex-m16-v2`), this release resolves the downstream H4 coach-ID restoration, DEV Totals drift calibration, Playoff multi-arm study, stand-in box-score protection, and tracked downstream runner + live T-0 CLI, while keeping **Issue #996 open (`Relates to #996`)** because upstream `minutes_v2_2027.parquet` (from untracked `stage41a`) still carries null coaches (`coach_top5`/`coach_top7` constant) and upstream `stage41a`–`stage42` builders are not yet tracked in `src/bil`.

1. **Stand-in slate protection (`read_live_slate`):**
   - `bil.models.apex.runner.read_live_slate()` parses `live_refresh_dir/season/extension.json` (`slate.games`, written by `bil.data.live_slate`). Any unplayed stand-in game is flagged `is_standin = True`, has its copied outcomes (`pts`, `pace`, `rate3`, `luck`, `ortg`, `drtg`, `fans`, `late`) nulled **before** rolling features or win/played counters, and is excluded from box logs, H2 training, and H4 online updates.
   - Re-running against `nightly-20261227T153806Z` (`--max-game-date 2026-12-26`, `standin_unplayed_games: 0`) replaces the 9 non-final rows in `refresh-20261227T030806Z` (`0022600432` Dec 23 partial box `82–93` vs. `96–104`, plus all 8 Dec 26 stand-in games `0022600438`–`0022600445`, 3 of which entered `n = 459`/`460`; see also the Erratum on [apex-m16-v2-2026-27.md](apex-m16-v2-2026-27.md)).

2. **Restored `head_coach_id` for H4 Totals via `game-context-v4-coach-two-column-r3` + strict `>= 90%` guard:**
   - `runner.build_calendar()` reads `data/processed/game-context-v4-coach-two-column-r3/game_context.parquet` (`99.69%` directly observed across `2016–2024` DEV, `100%` across `2024–26` RS+PO including all `11/11` recovered Playoff games, and `100%` through `2026-12-08`), coalesces `2026-12-09+` live games from `game-context-v3-release`, and causally forward-carries each team's last observed coach ID.
   - **Stale-coach disclosure:** `manifest.json` reports observed vs. forward-carried coverage explicitly: **`coaches_observed_frac_2016_plus = 0.9891`** (`98.91%` directly observed), **`coaches_after_ffill_frac_2016_plus = 1.0000`**, and **`coaches_carried_forward_team_games = 318`** (including all post-`2026-12-08` live rows because `game-context-v3-release` lacks coach IDs; mid-season coaching changes after Dec 8 will not be reflected until live context populates `head_coach_id`).
   - `bil.models.apex.totals.build_h4_totals_features()` tightened its default coach-coverage floor from `0.50` to **`min_valid_coach_frac = 0.90`**, and `runner.run_h4_totals()` raises loudly on any missing `pl_od` or `tm_od` rows (note: unknown/rookie players absent from `ratings_apex_daily` still receive `UNKNOWN_PLAYER_DEFAULTS`, and H2 still zero-fills absent enrichment/team-residual joins; `0` rating/enrichment/team rows are missing in the evaluated tables).

3. **DEV (`<= 2023-24`) RS Totals scoring-environment drift calibration (`env_halflife_games = 30.0`):**
   - With `game-context-v4` coaches restored (`99.69%` directly observed on `2016–24`), sweeping `env_halflife_games` strictly on DEV (`2019–24`, `n = 7,058` RS / `n = 503` PO; reproduced by `/Volumes/Mini SSD/bil-nextgen-out/apex_v3_replay/dev_totals_and_playoffs_sweep.py` -> `dev_totals_and_playoffs_sweep.json`) yielded a smooth U-curve with a global H4 DEV optimum at **`env_halflife_games = 30.0`**:

| `env_halflife_games` (DEV `<= 2023-24`) | DEV RS H4 ↓ | DEV RS Combined (75/25) ↓ | DEV RS Bias | DEV PO Combined ↓ |
|---:|---:|---:|---:|---:|
| `180.0` | 18.5671 | 18.5296 | +0.26 | 18.8440 |
| `90.0` (`apex-m16-v2`) | 18.5506 | 18.5114 | +0.20 | 18.8398 |
| `60.0` | 18.5410 | 18.5004 | +0.18 | 18.8399 |
| `45.0` | 18.5354 | 18.4935 | +0.17 | 18.8426 |
| **`30.0` (`apex-m16-v3` DEV optimum)** | **18.5319** | **18.4873** | **+0.16** | 18.8476 |
| `20.0` | 18.5362 | 18.4873 | +0.15 | 18.8500 |
| `15.0` | 18.5443 | 18.4911 | +0.15 | 18.8493 |
| `10.0` | 18.5615 | 18.5008 | +0.15 | 18.8474 |

   - **Weekly ridge decay (`TOTALS_HL_DAYS`) DEV sensitivity at `env_halflife_games = 30.0`** (recorded in `dev_totals_and_playoffs_sweep.json` -> `dev_totals_hl_days_sweep_2019_24`): `600.0` (`18.5319` H4 / **`18.4873`** combined) outperforms `365.0` (`18.5435` / `18.4925`) and `240.0` (`18.5615` / `18.4991`), confirming `TOTALS_HL_DAYS = 600.0`.

   - **Out-of-sample Totals verification on real finals (`v3`: `hl=30` + `v4` coaches vs. `v2`: `hl=90` + null coaches; `2026–27` scored on `nightly-20261227T153806Z` real finals; all 95% CIs via 10,000-draw Monday-week cluster bootstrap, `seed=535`; `retrospective_exposed`):**

| Cohort (`n`) | Vegas Close | `apex-m16-v2` (`hl=90`) | `apex-m16-v3` (`hl=30` + `v4`) | ΔRMSE `v3 − v2` [95% CI] | ΔRMSE `v3 − Close` [95% CI] | `v3` Bias |
|---|---:|---:|---:|---:|---:|---:|
| DEV RS `2019–24` (7,058) | 18.2277 | 18.5090 | **18.4873** | −0.0217 [−0.046, +0.000] | +0.2596 [+0.177, +0.348] | +0.16 |
| Eval RS `2024–26` (2,460) | 17.9735 | 18.1984 | **18.1897** | −0.0087 [−0.040, +0.018] | +0.2162 [+0.094, +0.345] | −0.63 |
| Eval PO `2024–26` (169) | 17.5811 | **17.4535** | 17.4717 | +0.0182 [−0.044, +0.084] | −0.1094 [−0.514, +0.272] | −0.81 |
| Live RS `2026–27` (460, real finals) | 17.6858 | 17.8507 | **17.8100** | −0.0407 [−0.102, +0.026] | +0.1242 [−0.141, +0.358] | +0.61 |

   - On `2026–27` RS Totals real finals (`n = 460` all DraftKings), `v3` improved `−0.0407` pts over `v2` (`17.8507 -> 17.8100`), halved bias from `+1.20 -> +0.61` (matching DraftKings Close bias `+0.62`), significantly beat Vegas Open (`18.3095`) by **`−0.4995 [−0.776, −0.241]`**, and narrowed the gap to Vegas Close to `+0.1242 [−0.141, +0.358]`. On `n = 459` matched with `M12 Totals`, `v3` (`17.8162`) beat `M12 Totals (full)` (`18.0372`) by `−0.2210 [−0.566, +0.116]` and Vegas Open (`18.3201`) by **`−0.5039 [−0.778, −0.248]`**.

4. **Playoff Multi-Arm Ensembling (`src/bil/models/apex/playoffs.py`) — honest mixed result:**
   - Because `JALEN v1/v2/v3`, `BIL-Joint`, and `v10` emit `0` Playoff forecasts, we built a strictly causal, orthogonal **Pure-PBP 4-Season (3-Year Lookback) Playoff-Weighted Ridge RAPM** Playoff arm (`ridge_lambda = 3500.0`, `season_decay = 0.65`, `po_poss_weight = 2.0`, raising `FileNotFoundError` loudly if any required panel file is missing, zero box/Four-Factor/bilinear priors, fit strictly on `day < po_start_ord`) and locked `75/25` blending (`ENSEMBLE_PO_WEIGHTS = (0.75, 0.25)`) strictly on DEV Playoffs (`2019–24`, `n = 503`, `90` series):

| Cohort (`n`, series) | Vegas Close | APEX H2 | Pure-PBP 4-Season RAPM | 75/25 PO Ensemble | ΔRMSE `Ens − H2` [95% CI] | ΔRMSE `Ens − Close` [95% CI] |
|---|---:|---:|---:|---:|---:|---:|
| DEV PO `2019–24` (503, 90) | 13.9592 | 13.9283 | 14.1435 | **13.9010** | −0.0273 [−0.090, +0.032] | −0.0582 [−0.295, +0.173] |
| Eval PO `2024–26` (169, 30) | **15.8755** | **16.1552** | 16.5550 | 16.2117 | +0.0565 [−0.042, +0.161] | +0.3363 [−0.111, +0.823] |

   - **Decision:** Preserving strict out-of-sample discipline (ADR-0087/0092), **`APEX H2` (`16.1552`) remains the primary Playoff forecast**, while `playoffs.py` (`po_rapm_margin`, `apex_po_ens_margin`) is retained as a tracked secondary diagnostic rather than promoted over H2 on `2024–26`.

5. **RS Margin parity & real-finals `2026–27` check:**
   - Through `2026-12-23`, tracked `runner.py` reproduces `apex-m16-v2` RS Margins identically (`max |Δ| = 0.0`; `2024–26` `n = 2,450`: H2 `13.6371`, `APEX+v1` `13.6357`). Fixing Dec 23 `0022600432`'s partial box (`82–93 -> 96–104`) shifted Dec 25–26 lagged features by at most `0.022` pts.
   - On `2026–27` real finals (`n = 459`, `2026-10-20`–`2026-12-26`), **`APEX + JALEN v1 (50/50)`** achieved **`14.2271`** RMSE (`MAE 11.0521`, `Win LL 0.6148`, `ATS 52.1%`, `+0.1110 [−0.091, +0.316]` vs. Vegas Close `14.1161`, `−0.0579 [−0.320, +0.201]` vs. Vegas Open `14.2850`, `−0.0475 [−0.133, +0.025]` vs. `JALEN v1` `14.2746`), and **`APEX H2`** achieved **`14.2293`** (`MAE 11.0703`, `Win LL 0.6156`, `−0.0453` vs. `JALEN v1`). Exact ledger closure holds across all `14,593` games (`max_m = 1.42e-14`, `max_t = 1.42e-13`).

---

## 2. Tracked Downstream Runner & Live T-0 Confirmed-Lineups Integration

- **Tracked modules under `src/bil/models/apex/` & `scripts/apex_daily_run.py`:**
  - `head.py`: `H2SeasonState`, `fit_diagonal_matchup_params`, `score_diagonal_matchup_single`, and `fit_h2_head_with_states` (guarding `np.isfinite(y)` so unplayed stand-in rows never enter training; zero change to `fit_h2_head` math).
  - `playoffs.py`: Strictly causal 4-season (3-year lookback) FT-aware Playoff-weighted PBP Ridge RAPM + expanding-season Bayesian ridge head + 75/25 combiner (raises `FileNotFoundError` on missing panels).
  - `tipoff.py`: Reuses `bil.models.starting_fives.Fives`, `bil.live.tipoff.fives`, and `bil.live.tipoff.inactives`; trains `Fives` starter history strictly on prior days (`fit_fives_prior_from_panels`, `day < target_day`); refuses post-tip (`observed_utc >= tip_utc`) or stale (`> 20 min` live) lineups; enforces `1e-8` algebraic closure (`< 1e-14` empirical) on both margin and total (`t30_closure_err_total`, `t0_closure_err_total` written to receipts); writes and RFC 3161-signs atomically inside a temp directory before moving `.json`/`.tsq`/`.tsr` into `out_dir` (a late signature never leaves an unsigned file behind).
  - `runner.py` & `scripts/apex_daily_run.py`: Four CLI subcommands covering every downstream live and replay path:
    - `replay`: Full walk-forward H2 + H4 + Playoff RAPM replay over completed games.
    - `seal-day`: Produces and atomically seals strictly pre-tip T-30 forecasts for `--day` using real `tip_utc` from `extension.json`, supporting per-game (`--game-id`), T-30 wave (`--max-lead-minutes`), and `--skip-tipped` modes (recording `already_tipped`/`too_early` skips so late games can be sealed at T-30 after early games tip), requiring finite `h2_*`, `apex_total`, `jalen_v1_margin`/`prob`, and `apex_ens_v1_margin`/`prob` on every sealed game (refusing missing/null primary or control forecasts), with optional atomic RFC 3161 signing.
    - `live-tipoff`: Re-scores `--day` from a live `lineups/<day>.json` file with **`enforce_live_freshness=True`** (`bil.live.tipoff.usable`, `0 <= now - observed <= 20 min`, `now < tip_utc`), per-game error isolation (a malformed inactive/starter list skips only that game instead of aborting the batch), full `load_day_player_lookup()` ratings for unlisted confirmed starters, optional `--jalen-t0-dir` pairing for T-0 `APEX + JALEN v1`, and optional atomic RFC 3161 signing.
    - `tipoff-replay`: Offline historical replay over `bil-live-865/tipoff/<day>/` (`enforce_live_freshness=False`, still enforcing `observed_utc < tip_utc` and full `player_lookup`).
  - **Scope boundary:** Upstream `minutes_v2`, `ratings_apex_daily`, `team_apex_daily`, and `enrich_v2` builders currently run outside `src/bil` (`phase4_996/stage41a`–`stage42`); automating and tracking those upstream daily builders is required before live prospective enrollment and remains tracked on Issue #996.
- **Live `2026-12-26` verification (`scripts/apex_daily_run.py tipoff-replay` on real finals):**
  - T-30 parity (`score_h2_game_from_state` vs. `fit_h2_head` across all 8 games): `max |Δmargin| = 1.78e-15`, `max |Δprob| = 2.22e-16`, `max |Δtotal| = 6.54e-08`.
  - Re-scored all `8/8` live confirmed-lineup receipts in `/Volumes/Mini SSD/bil-live-865/tipoff/2026-12-26/` using causally trained `Fives` (`day < 2026-12-26`) and `load_day_player_lookup()`: mean minutes L1 shift `12.14` min (`7/8` games updated; max margin shift `−0.792` pts on `0022600445`, `+0.627` pts on `0022600441`), **`max_t0_closure_err = 1.78e-15`**, **`max_t0_closure_err_total = 2.84e-14`**.

---

## 3. Prospective `2027-01-01` – `2027-04-11` Pre-Registration (`apex-preregistration-2027-v1`)

- **Tracked CLI & wrapper:** `src/bil/models/apex/preregistration.py` + `scripts/apex_enroll_freeze.sh` (additive; imports `validate_repin_record`, `REPIN_EARLIEST`, `REPIN_PIN_KIND` read-only from `m12_preregistration_v2.py` without modifying any M12 v2 or PULSE frozen file).
- **Registered protocol:**
  - **Window:** Regular-season (`002`) ET dates `2027-01-01` – `2027-04-11` (`15` Monday–Sunday weeks, `725` games pinned in `2026-12-14` schedule denominator; first enrolled tip `2027-01-01 17:00 ET` = `2027-01-01T22:00:00Z`). (2027 `004` Playoffs are explicitly excluded until live `004` ingestion is implemented.)
  - **Superseded on December 28, 2026:** the decision rule, the pinned files and the totals control are now those of protocol version 2 (ADR-0145, [rule and chances](m15-apex-scorer.md)). The text below describes version 1.
  - **Arms:** Primary RS Margin `APEX + JALEN v1 (50/50)` at T-30 (primary clock) and T-0 confirmed lineups (secondary clock); Standalone `APEX H2` at T-30 & T-0; incumbent control `JALEN v1`; RS Totals `APEX Totals v3 (75/25 H4+H2, hl=30)` vs. `M12 Totals (full)`; eval-only ADR-0084 closing market diagnostic (zero decision weight, structurally barred from features).
  - **Retraining & rolling-update policy:** `code_and_hyperparameters: "frozen_at_manifest_sha256"`, `no_human_or_spec_changes_from_window_outcomes: True`, with explicitly registered scheduled causal rolling updates (H2 daily ratings on strictly prior dates, H4 weekly Monday totals head on strictly prior days, `Fives` starter history on strictly prior dates).
  - **Fail-closed freeze & offline verify:**
    - Exclusive-create outside the repo; refuses at/after `2027-01-01 17:00 ET`, on dirty git trees (non-dry), or with `--no-tsa` (non-dry).
    - **Pins `19` tracked files individually:** `src/bil/models/apex/*.py` (10), `scripts/apex_daily_run.py`, `scripts/apex_enroll_freeze.sh`, `starting_fives.py`, core `JALEN v1` model modules (`bil_joint.py`, `bil_joint_context.py`, `bil_xrapm_pure.py`, `bil/live/joint.py`, `bil/live/tipoff.py`), and `rfc3161_receipts.py` — plus explicit `upstream_dependency_boundary` disclosure (noting that transitive evaluation helpers imported by `bil/live/joint.py` and `M12 Totals` control modules are covered by the pinned git commit rather than individually listed in `code_sha256`) and validated `--last-inspected-date` (`YYYY-MM-DD < 2027-01-01`).
    - Enforces `window_games >= 500`, `window_weeks >= 13`, and baseline exact `725` games / `15` weeks (`enforce_window_gates=True` mandatory for non-dry freezes).
    - Validates any `--repin-dir` via M12 v2's `validate_repin_record` (rejecting baseline-as-repin, Dec 15 rehearsal pins, wrong `pin_kind`, out-of-window timestamps, and bad signing order). Without `--repin-dir`, non-dry status is `spec_frozen_awaiting_eve_repin` (never `enrollable_prospective_frozen`).
- **Verified persistent real-TSA dry-run rehearsal (2026-12-27):**
  - Directory: `/Volumes/Mini SSD/bil-nextgen-out/apex_v3_replay/prereg-dryrun/20261227T162707Z-dryrun`
  - Signed by FreeTSA (`2026-12-27T16:27:08.601000+00:00`, `manifest_sha256: c18f77d94c21084fe3573c479bbc75d85845e3f23713bdefe55d1cdec47b36a9`, `tsr_sha256: 083f01087f24c7039efe4692f2d970bc32af21a4619191a04a3a407a8d7c77b5`) and verified offline (`ok: true`, `tsa_verified: true`, `pinned_modules_verified: 19`, `window_games: 725`, `window_weeks: 15`).
- **Post-merge freeze commands (run from clean merged `main`):**
  - Spec freeze immediately after PR merge (`status: spec_frozen_awaiting_eve_repin`):
    `scripts/apex_enroll_freeze.sh`
  - Enrollment-eve freeze on `2026-12-31` once upstream daily automation is in place (`status: enrollable_prospective_frozen`):
    `scripts/apex_enroll_freeze.sh --repin-dir <m12_enroll_run>/repin`

---

## 4. Artifact SHA-256 Digests (`/Volumes/Mini SSD/bil-nextgen-out/apex_v3_replay/`)

- `apex_v3_forecasts_2027.parquet`: `8f69b69b6c8bd72d63837c913f6a7ec715b4fec429fa5b4e546b8965f3500435`
- `apex_v3_ledger_2027.parquet`: `8d44c6bdf7b77788cb6d400cc150ae0f4777d4b4e19aabf6d6e5f186810850c0`
- `apex_v3_calendar_2027.parquet`: `a82cabe48ac34f26715d7bcc040cd3872ca0b51c53f50b1a37df519d2252f723`
- `dev_totals_and_playoffs_sweep.py`: `eeffd1b7b345d4c8b8587dc0c81d6f0d244664c4e0a8380e98c2f0a671fc2a9a`
- `dev_totals_and_playoffs_sweep.json`: `39800f569266cd93cd8f2fa43f62dc29e9bc3b595c3cdd6434296e95b7d356f1`
- `prereg-dryrun/20261227T162707Z-dryrun/manifest.json`: `c18f77d94c21084fe3573c479bbc75d85845e3f23713bdefe55d1cdec47b36a9`
