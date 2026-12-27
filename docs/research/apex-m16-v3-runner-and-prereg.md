# APEX v3 (`apex-m16-v3`): Tracked End-to-End Runner, Live T-0 Confirmed Lineups, Issue #996 Closure & 2027 Prospective Pre-Registration

**Original** model, **Experimental** result. `retrospective_exposed` for `2024–26` & `2026-27` YTD (`prospective_claim: false`); **prospective protocol registered** (`apex-preregistration-2027-v1`) for unexposed games **`2027-01-01` – `2027-04-11`** (`725` regular-season games, `15` weeks).
[ADR-0144](../DECISIONS.md#adr-0144--apex-m16-v3-tracked-runner-live-t-0-tipoff-rescoring-issue-996-closure-and-2027-prospective-pre-registration) · [Prior v2 report](apex-m16-v2-2026-27.md)

## 1. Issue #996 Final Closure Items

Building on PR #997 (`apex-m16-v2`), this release completes the remaining two open items on **Issue #996** and moves the full pipeline into tracked library code (`src/bil/models/apex/`):

1. **Restored `head_coach_id` via `game-context-v4-coach-two-column-r3` + strict `>= 90%` guard:**
   - `bil.models.apex.runner.build_calendar()` reads `data/processed/game-context-v4-coach-two-column-r3/game_context.parquet` (`99.69%` coach coverage across `2016–2024` DEV, `100%` across `2024–26` RS+PO including all `11/11` previously missing Playoff games, and `100%` through `2026-12-08`), coalesces `2026-12-09+` live games from `game-context-v3-release`, and chronologically forward-carries each team's most recent known coach ID strictly from prior dates (`coach_coverage_2016_plus = 1.000` across `14,593` games).
   - `bil.models.apex.totals.build_h4_totals_features()` tightened its default coach-coverage floor from `0.50` to **`min_valid_coach_frac = 0.90`** and `runner.run_h4_totals()` raises loudly on any missing `pl_od` or `tm_od` (eliminating silent `.fillna(0.0)`).

2. **DEV (`<= 2023-24`) RS Totals scoring-environment drift calibration (`env_halflife_games = 30.0`):**
   - With `game-context-v4` coaches restored and forward-carried (`100.0%` coverage on `2016–24`), sweeping `env_halflife_games` strictly on DEV (`2019–24`, `n = 7,058` RS / `n = 503` PO, reproduced by `/Volumes/Mini SSD/bil-nextgen-out/apex_v3_replay/dev_totals_and_playoffs_sweep.py`) yielded a smooth U-curve with a clear global H4 DEV optimum at **`env_halflife_games = 30.0`** (keeping `TOTALS_HL_DAYS = 600.0`, which outperformed `365.0` and `240.0`):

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

   - **Out-of-sample Totals verification (`v3`: `hl=30` + `v4` coaches vs. `v2`: `hl=90` + null coaches; `retrospective_exposed`):**

| Cohort (`n`) | Vegas Close | `apex-m16-v2` (`hl=90`) | `apex-m16-v3` (`hl=30` + `v4`) | ΔRMSE `v3 − v2` [95% CI] | ΔRMSE `v3 − Close` [95% CI] | `v3` Bias |
|---|---:|---:|---:|---:|---:|---:|
| DEV RS `2019–24` (7,058) | 18.2277 | 18.5090 | **18.4873** | −0.0217 [−0.046, +0.000] | +0.2596 [+0.177, +0.348] | +0.16 |
| Eval RS `2024–26` (2,460) | 17.9735 | 18.1984 | **18.1897** | −0.0087 [−0.040, +0.018] | +0.2162 [+0.094, +0.345] | −0.63 |
| Eval PO `2024–26` (169) | 17.5811 | **17.4535** | 17.4717 | +0.0182 [−0.055, +0.088] | −0.1094 [−0.510, +0.279] | −0.81 |
| Live RS `2026–27` (460) | 17.8332 | 18.0022 | **17.9597** | −0.0425 [−0.102, +0.023] | +0.1265 [−0.134, +0.358] | +0.65 |

   - On `2026–27` RS Totals (`n = 460`), `v3` improved `−0.0425` pts over `v2` (`18.0022 -> 17.9597`), halved bias from `+1.25 -> +0.65` (matching DraftKings Close bias `+0.64`), and narrowed the gap to Vegas Close to `+0.1265 [−0.134, +0.358]`, while remaining `−0.1094` ahead of Vegas Close on `2024–26` Playoff Totals (`17.4717` vs. `17.5811`).

3. **Playoff Multi-Arm Ensembling (`src/bil/models/apex/playoffs.py`) — honest mixed result:**
   - Because `JALEN v1/v2/v3`, `BIL-Joint`, and `v10` all emit `0` Playoff forecasts, we built a strictly causal, orthogonal **Pure-PBP 3-Year Playoff-Weighted Ridge RAPM** Playoff arm (`ridge_lambda = 3500.0`, `season_decay = 0.65`, `po_poss_weight = 2.0`, zero box/Four-Factor/bilinear priors, fit strictly on `day < po_start_ord`) and locked `75/25` blending (`ENSEMBLE_PO_WEIGHTS = (0.75, 0.25)`) strictly on DEV Playoffs (`2019–24`, `n = 503`, `90` series):

| Cohort (`n`, series) | Vegas Close | APEX H2 | Pure-PBP 3yr RAPM | 75/25 PO Ensemble | ΔRMSE `Ens − H2` [95% CI] | ΔRMSE `Ens − Close` [95% CI] |
|---|---:|---:|---:|---:|---:|---:|
| DEV PO `2019–24` (503, 90) | 13.9592 | 13.9283 | 14.1435 | **13.9010** | −0.0273 [−0.090, +0.032] | −0.0582 [−0.295, +0.173] |
| Eval PO `2024–26` (169, 30) | **15.8755** | **16.1552** | 16.5550 | 16.2117 | +0.0565 [−0.042, +0.161] | +0.3363 [−0.111, +0.823] |

   - **Decision:** Preserving strict out-of-sample discipline (ADR-0087/0092), **`APEX H2` (`16.1552`) remains the primary Playoff forecast**, while `playoffs.py` (`po_rapm_margin`, `apex_po_ens_margin`) is retained as a tracked secondary diagnostic rather than promoted over H2 on `2024–26`.

4. **RS Margin parity check:** Tracked `runner.py` reproduces `apex-m16-v2` RS Margins identically (`2024–26` `n = 2,450`: H2 `13.6371`, `APEX+v1` `13.6357`; `2026–27` `n = 459`: H2 `14.2566`, `APEX+v1` `14.2496`), with exact ledger closure across all `14,593` games (`max_m = 1.42e-14`, `max_t = 1.42e-13`).

---

## 2. Tracked End-to-End Runner & Live T-0 Confirmed-Lineups Integration

- **Tracked modules added under `src/bil/models/apex/`:**
  - `head.py`: Added `H2SeasonState`, `fit_diagonal_matchup_params`, `score_diagonal_matchup_single`, and `fit_h2_head_with_states` (zero change to `fit_h2_head` math).
  - `playoffs.py`: Strictly causal 3-year FT-aware Playoff-weighted PBP Ridge RAPM + expanding-season Bayesian ridge head + 75/25 combiner.
  - `tipoff.py`: Reuses `bil.models.starting_fives.Fives`, `bil.live.tipoff.fives`, and `bil.live.tipoff.inactives`; trains `Fives` starter history strictly on prior days (`fit_fives_prior_from_panels`, `day < target_day`); refuses any post-tip (`observed_utc >= tip_utc`) or stale (`> 20 min` live) lineup; recomputes exact H2 margin, total, win prob, 50/50 Shapley matchup delta, `< 1e-12` closing player ledger, and optional T-0 `APEX + JALEN v1` ensemble; writes standalone T-0 receipts alongside (never overwriting) T-30 forecasts with optional pre-tip RFC 3161 signing.
  - `runner.py` + `scripts/apex_daily_run.py`: Tracked end-to-end replay (`replay`), pre-tip daily slate sealer (`seal_daily_slate`, refusing already-tipped games), and live T-0 tipoff batch re-scorer (`tipoff-replay`).
- **Live `2026-12-26` verification (`scripts/apex_daily_run.py tipoff-replay`):**
  - T-30 parity (`score_h2_game_from_state` vs. `fit_h2_head` across all 8 games): `max |Δmargin| = 2.44e-15`, `max |Δprob| = 1.11e-16`, `max |Δtotal| = 6.54e-08`.
  - Re-scored all `8/8` live confirmed-lineup receipts in `/Volumes/Mini SSD/bil-live-865/tipoff/2026-12-26/` using causally trained `Fives` (`day < 2026-12-26`): mean minutes L1 shift `12.14` min (`7/8` games updated; max margin shift `−0.792` pts on `0022600445`, `+0.627` pts on `0022600441`), **`max_t0_closure_err = 1.78e-15`**.

---

## 3. Prospective `2027-01-01` – `2027-04-11` Pre-Registration (`apex-preregistration-2027-v1`)

- **Tracked CLI & wrapper:** `src/bil/models/apex/preregistration.py` + `scripts/apex_enroll_freeze.sh` (additive; touches zero M12 v2 or PULSE frozen files).
- **Registered protocol:**
  - **Window:** Regular-season (`002`) ET dates `2027-01-01` – `2027-04-11` (`15` Monday–Sunday weeks, `725` games referencing the RFC 3161-verified `2026-12-14` schedule denominator pin; first enrolled tip `2027-01-01 17:00 ET` = `2027-01-01T22:00:00Z`).
  - **Arms:** Primary RS Margin `APEX + JALEN v1 (50/50)` at T-30 (primary clock) and T-0 confirmed lineups (secondary clock); Standalone `APEX H2` at T-30 & T-0; incumbent control `JALEN v1`; RS Totals `APEX Totals v3 (75/25 H4+H2, hl=30)` vs. `M12 Totals (full)`; eval-only ADR-0084 closing market diagnostic (zero decision weight, structurally barred from features).
  - **Gates & inference:** Fixed stopping at `2027-04-11`, `>= 13` weeks, `>= 500` paired games, `>= 95%` sealed coverage, 10,000-draw Monday-week cluster bootstrap (`seed=535`), safeguards from `m12_preregistration`.
  - **Fail-closed freeze & offline verify:** Exclusive-create outside the repo, pins SHA-256 of all `10` tracked `src/bil/models/apex/*.py` modules + git HEAD + clean-tree check + all frozen hyperparameters + verified denominator pin + RFC 3161 timestamp (`freetsa -> sectigo -> digicert`). Refuses at/after `2027-01-01 17:00 ET`, on dirty git trees (non-dry), or with `--no-tsa` (non-dry).
- **Verified real-TSA dry-run rehearsal (2026-12-27):** Signed by FreeTSA (`2026-12-27T15:48:55Z`) and verified offline (`ok: true`, `tsa_verified: true`, `pinned_modules_verified: 10`, `window_games: 725`, `window_weeks: 15`).
- **Post-merge freeze commands (run from merged `main`):**
  - Baseline prospective freeze immediately after PR merge (before Jan 1):
    `scripts/apex_enroll_freeze.sh`
  - Enrollment-eve freeze on `2026-12-31` aligned with M12 v2's re-pin:
    `scripts/apex_enroll_freeze.sh --repin-dir <m12_enroll_run>/repin`

---

## 4. Artifact SHA-256 Digests (`/Volumes/Mini SSD/bil-nextgen-out/apex_v3_replay/`)

- `apex_v3_forecasts_2027.parquet`: `afb6725179b8ed5a721429abcc5cc0a95d86a1196919b93491aa7d800c34b86a`
- `apex_v3_ledger_2027.parquet`: `6a6b3c9620b7d0d3139ba3f696943b8d53fa725a0a63ac657a4adb242dd121c7`
- `apex_v3_calendar_2027.parquet`: `9ea0eb11ed3515ebce1669068395e8252d37417fc75608fb622cebf65c64fcbe`
- `dev_totals_and_playoffs_sweep.py`: `c341606380ba08f86fff5b9ae2db279d5417e8f75778538f33c3e7f6b31466c0`
- `dev_totals_and_playoffs_sweep.json`: `bf910f87a1ef049efdfb4a446ef42311a81b0274f2ed06c54c3b4d0f5e50df6a`
