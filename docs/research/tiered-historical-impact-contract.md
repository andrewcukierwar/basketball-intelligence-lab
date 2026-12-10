# Three-era tiered impact and uncertainty contract

Normative contract under [ADR-0069](../DECISIONS.md#adr-0069--three-era-tiered-impact-and-uncertainty-contract) for [#492](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/492). It defines how one model family rates players from 1946–47 to the present without fabricating precision across data-availability cliffs. Bronze PBP admission is governed by [ADR-0068](../DECISIONS.md#adr-0068--bronze-historical_pbp-tier-for-19962002-pbp-seasons-491); source rights and pinning by [pre-1996-box-source-audit.md](pre-1996-box-source-audit.md).

Every published rating carries: `era` (1/2/3), `tier` (`gold`/`silver`/`bronze_historical_pbp`/`box_only`), the input heads actually used, and an uncertainty width. A rating may never silently borrow inputs from a later era.

## 1. Eras and available inputs

| Era | Seasons | Inputs | Head |
| --- | --- | --- | --- |
| 1 — Box-only | 1946–47–1995–96 | Player/team game boxes at the column eras of §2; no PBP lineups | Box prior only (prior-centered RAPM with no on-court term, §3) |
| 2 — PBP + shot + box | 1996–97–2012–13 | Canonical PBP rows, `shotdetail`, box prior; 1996–2002 under `bronze_historical_pbp` (ADR-0068) | Prior-centered RAPM; box-only seasons inside Era 2 (bronze failures) fall back to the Era-1 head and are labeled `box_only`, never upgraded silently |
| 3 — Full modern | 2013–14–present | Era 2 + SportVU/Second Spectrum tracking, `BoxScoreMatchupsV3` (2017+), combine, pregame availability | Prior-centered RAPM + tracking residual heads |

Era boundaries are input-availability boundaries, not quality claims: an Era-2 season that fails bronze (ADR-0068 falsification) is reported with Era-1 inputs and labeled accordingly.

## 2. Era-1 column eras and missing-stat fallbacks

Official recording starts (NBA lineage; §3 of the audit): FG/FGA/FT/FTA/AST/PF/PTS 1946–47 · REB 1950–51 · MIN 1951–52 · GS 1970–71 · STL/BLK/OREB/DREB 1973–74 · TOV 1977–78 · 3PM/3PA 1979–80. Plus/minus is treated as unavailable pre-1996 unless a source proves otherwise per season (both pinned 1993–96 mirrors store placeholder zeros).

**Null semantics (binding).** A structurally absent column is NULL and propagates as NULL: `bil.features.box` semantics (a metric is computed over appearances where both components are known; no covered appearance → NULL value with coverage counts retained). The BPM/PIPM SQL pattern `coalesce(rate, 0)` is banned for Era 1 — it converts "not recorded" into a false observed zero and is the single largest Era-1 distortion risk found in audit.

**Availability-mask router.** Each player-season carries an availability mask (which of STL/BLK/TOV/OREB/DREB/3PA/MIN/REB are recorded for that season). The box head routes to the fallback head trained without the masked inputs (the `without_*` candidates of the box-SPM), rather than mean-imputing modern values into a 1960s player. If every selected input for a side is missing, the prediction is that side's intercept, flagged — never 0-by-coalesce. Derived columns degrade explicitly: pre-1979 `fg2_pct = fgm/fga` (3P unknown), possessions pre-1973 estimated without a TOV term and flagged as estimated. Partial-season missingness (a stat recorded mid-career) uses the componentwise box contract, not the router.

**Sub-eras for reporting.** Era 1 is reported in five recording sub-eras (1946–50, 1950–51, 1951–72, 1973–79, 1979–96) so users see which inputs a rating could not have used.

## 3. Heads

- **Box prior (all eras).** Box-SPM ridge structure (separate O/D heads, fit-only standardization, ≥250-possession label floor where labels exist), trained only on labels from its own era or earlier — Era-1 deployment before 1996 is backward extrapolation of coefficients fit on 1996+ labels and must be labeled as such until Era-1-native labels exist. The defensive box head is historically weak (box-SPM defense did not beat its controls); see the scale rule in §5.
- **On-court residual (Era 2/3).** Prior-centered RAPM (ADR-0014): box ratings enter as priors, ridge residuals fit canonical stable-lineup possessions, unobserved roles retain their priors. A missing prior is never the bare 0 default of the original protocol where a replacement-level prior exists for the era; era-specific replacement priors are required (§4).
- **Tracking residual (Era 3).** Tracking-SPM candidate pattern, defense-first. Existing evidence (tracking-SPM #38, shrinkage #249) found tracking did not beat the box head on defense unshrunk (+0.089 RMSE) and only matched it shrunk — Era 3 must preregister its withholding expectations accordingly (§6), not assume tracking helps.

## 4. Centering and scale continuity

**Centering (binding).** Cross-era levels use possession-weighted per-season centering over the contract's own strictly-prior exposure (box minutes in Era 1; canonical-row exposure in Era 2/3), zero-mean per role under those weights — the RAPM-targets convention, with the raw→centred conversion shifting the intercept by `5·(mean_off_raw − mean_def_raw)` under target-season exposure weights. ADR-0058 rejected minutes-weighting *across competing adapters sharing one snapshot* ("no common, leakage-free exposure weight across all adapters"); a single-owner all-era model defines its own weight (own minutes strictly before the rating date), which is exactly the leakage-free quantity ADR-0058 lacked. Every use must state this justification. **Unweighted snapshot-mean centering (M11 matched views) is banned for cross-era level claims**: the snapshot universe changes definition at each era boundary, which manufactures level bias of order `5·Δ(mean_O − mean_D)` (ADR-0058 measured ≈5.3/100 for BPM).

**Scale.** No existing artifact standardizes rating spread across eras, and the W1 bridge (§6) shows why it cannot be assumed: box-only defensive spread is only ≈55% of RAPM defensive spread. Rule: each head/side must publish its bridge-estimated scale (SD ratio and OLS slope vs the next era on the overlap window, frozen per model version). If a side's SD ratio falls outside [0.85, 1.18], that side's ratings are either (a) linearly recalibrated to the bridged scale with the frozen bridge coefficients, disclosed as recalibrated, or (b) shown only within-era (percentile/rank), never pooled cross-era. Silence is not an option.

## 5. Uncertainty

Widths follow the DARKO diagonal-posterior form: predictive variance = residual variance (floored) scaled by a Kalman-style variance ratio, equal to the box-only variance at zero on-court exposure and monotone decreasing in exposure — Era 1 therefore automatically receives the widest, box-only bands, and withholding PBP widens bands by construction. Where no posterior exists (box-SPM/BPM-style heads), the reporting vehicle is the empirical bridge band: RMSE(head vs next-era label) within (side × possession-decile) cells, with ±1.96·band coverage required in [0.90, 0.98] pooled per side before bands are published as calibrated. The DARKO widening cap (`clip(var_ratio, 0.05, 2.0)`) is unvalidated for the Era-1 regime and must be re-proven per era. Split-half reliability by era/stratum is the cross-check on implied SEs.

## 6. Bridge validation (preregistered protocol; W1 executed)

Protocol (frozen before bronze numbers were computed; thresholds from [bridge-validation-v1.json](bridge-validation-v1.json)): descriptive clock, player-season joins on NBA `player_id`, primary cohort ≥1,000 possessions (all-players/no-floor sensitivity, n = 3,638, conclusions unchanged), possession-weighted moments, player-cluster bootstrap (2,000 draws, seed 2023). The 2004–13 window uses the 8 intersection seasons (2011–12 has box ratings but no RAPM side).

- **W1 (Era 1 box vs Era 2 PBP), 2004–13 overlap, executed:** BPM v4 `lead_off` (pure box) vs LEBRON RAPM v3 `classic_A`, 2,643 primary player-seasons. Offense: offset +0.114 [0.036, 0.189]/100, SD ratio 0.990 [0.959, 1.021], r = 0.889 — **pass**. Total: +0.153 [0.047, 0.253], 0.948 [0.912, 0.984], r = 0.843 — **pass**. Defense: offset +0.039 [−0.069, 0.149] and r = 0.703 pass, but **SD ratio 0.550 [0.523, 0.579] fails** [0.85, 1.18] in every season (0.529–0.574). Consequence per §4: Era-1 defense is recalibrated-or-within-era-only until a head passes the defense scale gate; offense/total bridge cleanly. Box RMSE beats the zero baseline on all sides (total 1.577 vs 2.813).
- **W1 bronze extension (protocol, not yet executed):** extend pure-box ratings to 1996–2002 mechanically (box logs already pinned; the frozen BPM package is read-only under ADR-0055, so extension is a new versioned build, `pos3` arm primary where listed positions are unavailable), build canonical rows from bronze pilots, fit frozen-spec descriptive RAPM per bronze-eligible season, and rerun §6 tables on 1996–2013. Seasons failing ADR-0068 floors enter as box-only sensitivity rows only.
- **W2 (Era 2 PBP vs Era 3 tracking), 2018–23 folds:** reuse frozen tracking-SPM/box-SPM opening priors; preregistered expectation-free criterion — withholding tracking is acceptable iff paired defense-RMSE delta (box − tracking) ≤ +0.05 with CI excluding > +0.10 (the #249 guardrail). Prior evidence (+0.089 unshrunk, ≈0 shrunk) predicts no widening is justified for tracking withholding, while PBP→box withholding must widen (band ratio ≥ 1.15 below 2,000 possessions, ≥ 1.00 everywhere). 2017–18 has no canonical rows and is excluded with a stated sensitivity note.

Failures are findings, not tuning targets: a failed gate bounds what the UI may claim for that era/side.

## 7. Identity gates (blocking for cross-era joins)

Ratings join across eras only through pinned artifacts, each with manifest + SHA-256 under `data/raw/`: (A) `player_dim` (one row per person; NBA `person_id` nullable only with explicit status; seeded/validated from the pinned player index — Mikan 600012 is the canary); (B) `source_player_xwalk` (source key + league + season window → `person_id`, global 1-to-1, conflicts quarantined, never name-only fuzzy; sample rows that must resolve: Mikan, Fulks, Erving ABA+NBA, Barry, plus boundary Jordan/Malone); (C) `team_season_dim` (franchise ids through relocations, defunct teams captured from NBA data at build time, pseudo-teams flagged, and an explicit Charlotte …2740/…2766 decision row); (D) `game_xwalk` preserving source game keys. Every canonical row retains its source keys. Known modern gates that must be era-parameterized before Era-1 ingest: 30-team rosters, age-ledger birth floor 1950, season-from-game-id for pre-1990 years, SDV rosters (2002+ only).

## 8. Verification

```sh
uv run pytest tests/test_historical_box.py tests/test_capture_era1.py tests/test_historical_tier.py -q
# W1 bridge recomputation: see bridge-validation-v1.json (script kept with the run artifacts)
```

Bridge JSON: [bridge-validation-v1.json](bridge-validation-v1.json). Source audit: [pre-1996-box-source-audit.md](pre-1996-box-source-audit.md). Bronze outcomes: [historical-backfill-1996-2002.md](historical-backfill-1996-2002.md).
