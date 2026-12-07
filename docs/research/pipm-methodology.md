# PIPM: methodology specification and unknowns register (M10b.1, #329)

**Status:** Specification only, nothing implemented yet. It pins the PIPM reference estimands, the BIL input mapping and clocks, the unknowns, and the #332 evaluation, before any fitting. [ADR-0054](../DECISIONS.md#adr-0054--pipm-reference-and-use-of-published-pipm-values) records the decisions.

**Labels:**
- **Documented:** stated by Goldstein in S5 or S6, including the arithmetic of S6's worked example.
- **Inferred:** a reading of indirect or ambiguous evidence.
- **Experimental:** a BIL test arm.
- **Original:** a BIL choice where the sources are silent.
- **Unknown:** not published.

Nothing here may be fit, selected or tuned against published PIPM values (ADR-0054). The project plan's rules 1 and 5 apply to PIPM outputs as they do to EPM and LEBRON.

## 1. Sources

S5 and S6 are the same articles as in the [LEBRON specification](lebron-methodology.md#1-sources), which recorded the SHA-256 of S5's three equation images (box table, combination table, Wins Added). Their text was retrieved again on 2026-12-06 for the PIPM-specific mechanics that LEBRON does not use: shrinkage, the on/off and AVG components, and the team adjustment.

| ID | Source | Used for |
| --- | --- | --- |
| S5 | Goldstein, [Introducing Player Impact Plus-Minus](https://fansided.com/2018/01/11/nylon-calculus-introducing-player-impact-plus-minus/), Nylon Calculus, 2018-01-11 | Components, box prior, combination, the two shrinkage steps, team adjustment, Wins Added |
| S6 | Goldstein, [Defining and calculating luck-adjusted ratings](https://fansided.com/2018/01/08/nylon-calculus-calculating-luck-adjusted-ratings/), Nylon Calculus, 2018-01-08 | Player-level luck adjustment, with the 2016–17 Kawhi Leonard worked example |
| S7 | Medvedovsky, [stabilization rates and padding](https://kmedved.com/2020/08/06/nba-stabilization-rates-and-the-padding-approach/), 2020 (retrieved 2026-12-03 for #313) | As-of padding constants only (§4), as in #314 |

S5 links PIPM tools hosted as shared spreadsheets. They hold published PIPM values and are not read (§6).

## 2. Estimands

PIPM reports O-PIPM, D-PIPM and PIPM in points per 100 possessions, plus Wins Added (WA) (**Documented**, S5). **Inferred** from S5's examples (Roberson +3.09, Williams −3.58): PIPM = O + D, and positive values are good on both sides.

- **Descriptive (Original, following S5):** single-season, regular-season player ratings with every input on a season-long clock. WA is computed for descriptive player-seasons only.
- **Forecasting (Original):** daily as-of O-PIPM, D-PIPM and PIPM before each cutoff date, from regular-season games strictly before that date. Early-season and rookie handling is in §4. Only this estimand enters the #332 outcome benchmark.

**Configurations.** Both share one pipeline and differ only in the second-stage and box coefficients.
- `pipm-classic` (primary): S5's published box and combination coefficients, not refit.
- `pipm-refit` (**Experimental**): both sets of coefficients refit on BIL's independent RAPM targets before 2023-07-01 (§3.4).

**Cadence.** S5: "a league wide database that updates daily." BIL builds descriptive ratings per season and as-of ratings daily (**Original**, consistent with S5).

**Out of scope:** multi-year PIPM, age-curve projections, the trade machine, and seasons before 2004–05.

## 3. Pipeline specification

S5: "There are three components of Player Impact Plus-Minus: a box-score prior, luck-adjusted on-off data, and luck-adjusted net rating."

### 3.1 Luck adjustment (player level)

All of this is **Documented** in S6 and checked against its worked example. It is applied per player *i*, team *t* and season, to the possessions with *i* on court.

**Offense.**
- **Free throws.** Teammates' on-court free throws are revalued at the teammates' FT% ("the average teammate of Leonard shot 76.3 percent"): ΔFT = FTA_on,tm · p_FT,tm − FTM_on,tm. Player *i*'s own free throws are not adjusted ("an individual player cannot control if their teammates make or miss").
  - **Inferred:** p_FT,tm is the team's season FT% excluding player *i*'s own attempts.

- **Threes.** Teammates' on-court 3P% is regressed to the season-long teammate pool, weighted by attempts:
  p̃ = (3PA_on,tm · p_on,tm + 3PA_season,tm · p_season,tm) / (3PA_on,tm + 3PA_season,tm),
  where the season pool is every teammate's season attempts ("Spurs players not named Kawhi shot 1533 3s"). It therefore contains the on-court attempts too. Δ3 = 3 · (3PA_on,tm · p̃ − 3PM_on,tm). Player *i*'s own threes are not adjusted.
- Adjusted on-court points = actual + ΔFT + Δ3.

**Rate ledger (Original).** Every rate (teammate FT% and 3P%, the teammate 3P pool, opponent FT% and 3P%) is computed over owned attempts on the team's canonical model rows. These are the same rows that supply the on-court attempts. The teammate pool is the team's model-row attempts minus player *i*'s own.
- **Why not box logs:** box-log season rates on model-row attempts shifted LEBRON's offense level by about −1 per 100 per team (#382). ADR-0053 moved LEBRON to model-row p̂ for that reason. Under PIPM's off-court identity, such a shift would move to the off-court side with the opposite sign and bias On/Off by an amount that depends on minutes share.
- S6's pool contains the on-court attempts, so a single ledger also keeps p̃ internally consistent.
- Box logs enter only for prior-season rates in the as-of padding (§4), as in `lebron-luck-v4`.

**Defense.** Opponents' on-court FT% and 3P% are replaced by the team's season opponent FT% and 3P%: ΔFT = FTA_on,opp · p_FT,opp − FTM_on,opp and Δ3 = 3 · (3PA_on,opp · p_3,opp − 3PM_on,opp).

**Not adjusted (Inferred, as in LEBRON §3.1):** two-point shots and offensive rebounds after misses. S6 mentions neither.

**Off-court side (Documented by S6's arithmetic).** The adjustment is not applied separately to off-court possessions. Off-court points are the team's season total minus the adjusted on-court points: "the Spurs scored 8,637 points in total … 5,522.6 points when Kawhi was on-court and 3,114.4 points when he was on the bench." The team's season total is therefore conserved, and the adjustment moves to the off-court rating.

**Worked example (S6, Kawhi Leonard 2016–17).** S6 rounds at intermediate steps, so recomputing from its inputs alone misses some of its figures by up to 0.45 points (for example the FT adjustment: 642 × 0.763 − 482 = +7.85, against S6's +7.7). #330's fixture is therefore pinned as follows:
- **Inputs:** S6's stated intermediates (489.7 FTM, regressed 3P% 40.3% → 314.3 made, 413.5 opponent 3PM, 785.9 opponent FTM). Also the team's season points allowed, about 8,047. S6 does not state it; it is implied by S6's 102.79 off-court rating, so it is pinned as an input rather than checked.
- **Exact checks:** the adjustments +7.7, −35.1 and −18.1, and the adjusted totals 5,522.6 and 3,114.4.
- **Checks within ±0.1:** the defense 3P adjustment, −115.6. The pinned 413.5 gives −115.5; S6's figure comes from an unrounded rate.
- **Checks within ±0.1:** offense on and off (114.86 / 106.15) and defense on (104.11). S6's possession shares are rounded to 0.1%. The defense off rating is not checked, because the pinned points-allowed total is derived from it.
- **Identity checks:** the offense rating moves about 1.5 points from raw to adjusted. On defense, the raw D-On/Off is −8.6 and the change is 7.3; both depend on the pinned total.

The fixture is arithmetic only. S6's values are never a selection criterion (§6).

| Side | Inputs | Adjustments | On / off rating |
| --- | --- | --- | --- |
| Offense | 7,742 team possessions, 62.1% on; 5,550 on-court points; 8,637 team points; teammates on court 642 FTA at 75.1% (482 made), teammate FT% 76.3%; 780 on-court teammate 3PA at 41.8% (326 made); 1,533 season teammate 3PA at 39.5% | FT +7.7; regressed 3P% 40.3%, 314.3 made, 3P −35.1; adjusted 5,522.6 | 114.86 / 106.15; O-On/Off +8.71 |
| Defense | 7,767 possessions, 61.9% on; 5,136 on-court points allowed; opponents on court 1,202 3PA at 37.6% (452 made), team opponent 3P% 34.4%; 1,019 FTA at 78.9% (804 made), team opponent FT% 77.1% | 3P −115.6; FT −18.1 | 104.11 / 102.79; D-On/Off −1.32 |

**Defense off-court identity (Inferred).** S6 does not state the team's season points allowed. Its 102.79 off-court rating implies about 8,047, which gives a raw D-On/Off of −8.6 ("8.6 points per 100 possessions better … when Kawhi was on the bench") and a change of 7.3 ("7.3 points better than the true value"). Both match the off-court identity, so BIL applies it to defense as well.

### 3.2 Plus-minus components

- **O-On/Off** = ORTG_on − ORTG_off, from luck-adjusted points per 100 possessions (**Documented**, S6).
- **D-On/Off** = DRTG_off − DRTG_on, so positive means better defense (**Documented**: S6 calls Kawhi's 102.79 − 104.11 = −1.32 his "defensive on-off rating").
- **O-AVG** = ORTG_on − league ORTG, and **D-AVG** = league DRTG − DRTG_on. S5: "the player's luck-adjusted on-court ORTG and DRTG relative to league average." The sign of D-AVG is **Inferred** from its positive combination weight.
  - The league rating is the season's unadjusted points per 100 on the same possession ledger (**Original**). League ORTG equals league DRTG.
- **Possession ledger (Original).** On and off possessions are BIL's canonical model rows for team *t* in that regular season, the rows LEBRON uses (#314). Possessions dropped from those rows, mainly mid-possession substitutions, enter neither side, so the team total in the off-court identity is the canonical-row total.
- **Traded players (Original).** Ratings are computed per team stint, each against that team's off-court baseline. A player-season's four components are the possession-weighted means of the stint values, and MP is the sum.
- **Unadjusted ablation (`raw`).** The same four components without §3.1, from the same ledger.

### 3.3 Box prior (boxPIPM)

- **Documented (S5):** "I use pace adjusted per 36 minute statistics." The OPI Box and DPI Box coefficients are those in [LEBRON §3.2](lebron-methodology.md#32-box-prior) (GS%², PTS, TRB, AST, STL, BLK, TOV, PF, FTA, 2PA and 3PA per 36, plus intercepts −5.621 and −3.521). They "were calculated via a weighted regression against a 15-year RAPM … sample provided by Jeremias Engelmann."
- **Inferred, as in LEBRON:** GS% is games started divided by games played. Per-36 inputs are per-possession rates times the league's possessions per 36 player-minutes.
- **Original:** inputs are regular-season box totals. GS% comes from the pilot's opening lineups. Unlike LEBRON's box prior, there is no padding: S5 describes none, and PIPM's shrinkage acts on the plus-minus components and the total (§3.5). It matches LEBRON's padding variant (iv) in form only. LEBRON's (iv) columns include playoffs and are re-centered, so #331 recomputes the box prior and does not reuse those columns.
- **Re-centering (Unknown):** whether the 2018 intercepts are re-centered each season. `pipm-classic` does not re-center the box prior (S5 describes no centering). The team adjustment fixes the league mean of the final ratings anyway. Possession-weighted re-centering of the box prior per side and season is an ablation (**Experimental**).
- **Reuse:** #331 may import `bil.models.lebron.box_prior` helpers read-only. It must not edit `src/bil/models/lebron/`: `lebron-freeze-v2.json` hashes `luck.py`, `rapm.py`, `roles.py`, `validation.py` and the box-prior artifacts, and LEBRON v2 must stay reproducible.

### 3.4 Second-stage combination

**Documented (S5 combination image, coefficients as recorded in LEBRON §3.4):**

- O-PIPM₀ = 0.24714 · O-On/Off′ + 0.47893 · OPI Box + 0.20545 · O-AVG′ − 0.29177
- D-PIPM₀ = 0.42754 · D-On/Off′ + 0.50307 · DPI Box + 0.29603 · D-AVG′ + 0.00504

The primes mark the first shrinkage (§3.5).

**`pipm-refit` (Experimental).** BIL refits both the box coefficients and the second-stage weights by possession-weighted least squares against BIL's independent RAPM targets (#28's `issue-28-v1` labels). The rules:
- Inputs are descriptive player-season components. Targets are #28's labels, keyed by (origin, target season, player). Players need at least 250 possessions per side, as in #30 and LEBRON's box prior (`load_targets`).
- Dated parents follow the [LEBRON box prior's table](lebron-box-prior.md#box-mappings): each output season *s* uses the fit at the latest origin closing *s*−1 or earlier. Seasons from 2023–24 onward use the fit at `extended@2023-06-13`, which uses data before 2023-07-01 only. 2004–05 and 2005–06 have no `pipm-refit` value.
- The box coefficients are fit first. The second stage is then fit with the refit box values as an input; those values are in-sample for that parent.
- A parent at origin *o* fits on every (target season, player) label of *o*, with the input season matched to the target season, as LEBRON's `lebron-2026` box parents do.
- Second-stage regressors are the √(MP/3936)-shrunk components (§3.5), as in S5's equation.
- Each side's regression is weighted by that side's possessions in the label.
- The shrinkage constants (3936, 350, 450, −1.7, −0.3) are kept, not refit.
- Nothing is fit to published PIPM, LEBRON or EPM values.

### 3.5 Shrinkage

S5: "There are two regressions within the metric."

1. **Documented:** "All four plus-minus components multiplied by the square root of a player's minutes played divided by 3936, the theoretical maximum minutes available if a player played 48 minutes a game for all 82 games."
   - **Inferred:** the factor is √(MP / 3936), applied to O-On/Off, D-On/Off, O-AVG and D-AVG before the combination. The alternative reading, √MP / 3936, caps the factor at 0.016 and would remove the plus-minus terms, so it is rejected.
   - **Original:** MP is regular-season minutes. Overtime can push MP slightly above 3936; the factor is not capped.
2. **Documented:** "Offense is regressed by 350 minutes of -1.7 level offensive play and defense is regressed by 450 minutes of -0.3 level defensive play."
   - **Inferred:** O-PIPM₁ = (MP · O-PIPM₀ + 350 · (−1.7)) / (MP + 350) and D-PIPM₁ = (MP · D-PIPM₀ + 450 · (−0.3)) / (MP + 450), applied after the combination ("regress the overall offensive and defensive components").

### 3.6 Team adjustment

- **Documented (S5):** "The last aspect of PIPM is a team adjustment in the same way of Box Plus-Minus. These adjustments are usually less than 0.5 points overall." S5 also describes the box-only historical PIPM as adjusted "to sum to the schedule and opponent adjusted net rating for a team."
- **Primary `T-raw` (Original):** a BPM-style shift with no 1.2 multiplier, reusing LEBRON's `_team` box-prior rule. S5 names BPM but not the target, and its only explicit target (pre-2000) is schedule-adjusted, so this is a BIL choice.
  - For each team stint and side, every player with MP > 0 in the stint gets the same shift *c*, so that 5 · Σ_i (MP_i · PIPM_i,side) / Σ_i MP_i equals the team's rating per 100 relative to the league for that side.
  - The relative rating is ORTG − league for offense and league − DRTG for defense, on unadjusted points over the canonical ledger.
  - The final O-PIPM and D-PIPM are O-PIPM₁ and D-PIPM₁ plus their shifts. For a traded player, each stint's shift is applied to that stint and the results are averaged by minutes.
  - **Invariant:** within each team stint, 5 × the minute-weighted mean of each side equals the team's relative rating. The league mean is therefore 0 only up to the difference between team minutes and possession weights.
- **Variant `T-sos` (Experimental):** the same rule, with a schedule-adjusted target per side (S5's pre-2000 sentence). It is a single pass on the same clock:
  - offense = (ORTG_t − league) + w̄(league − DRTG_opp)
  - defense = (league − DRTG_t) + w̄(ORTG_opp − league)

  Here w̄ is the mean over the team's games, weighted by possessions, of each opponent's relative rating on the same clock. On the as-of clock, the opponents' ratings also come only from games before the cutoff.
- **Variant `T-off`:** no team adjustment.
- **Variant `T-luck` (Experimental).** The `T-raw` rule, with a team-level luck-adjusted target: the team's own and its opponents' FT% and 3P% are replaced by league rates on the same clock (as-of: league rates before the cutoff). S6 links separate team-level luck-adjusted ratings without defining them, so this reading is **Inferred**. Applying S6's player-level rules to a whole team would instead leave team totals unchanged (team attempts at team rates), which reduces to `T-raw`.
- **Final re-centering.** Under `T-raw`, `T-sos` and `T-luck` the team adjustment already fixes the league level, so there is no final re-centering. Under `T-off`, #332 reports both the uncentered ratings and the ratings re-centered to a minute-weighted league mean of 0 per side. That covers #332's "boxPIPM / final PIPM" re-centering criterion.

### 3.7 Wins Added

**Documented (S5 image, as recorded in LEBRON §3.5):**

WA = [ (r̄ + PIPM/2)^13.98 / ((r̄ + PIPM/2)^13.98 + (r̄ − PIPM/2)^13.98) − 0.426 ] × MP/48,

where r̄ = Average(onORTG, onDRTG), and 0.426 is the per-48 replacement level chosen so "a replacement level team would win 10 games."
- **Inferred:** onORTG and onDRTG are the player's luck-adjusted on-court ratings, which are S5's AVG inputs before differencing.
- WA is descriptive only and is not evaluated as a forecast.

### 3.8 Degenerate and early-season cases (Original)

- **MP = 0** (no current-season minutes as of the cutoff): the box inputs and the four plus-minus components are not computed. O-PIPM₁ and D-PIPM₁ equal the second regression's targets (§4).
- **On-court or off-court possessions = 0 for a stint** with MP > 0: the On/Off components for that stint are 0. If on-court possessions are 0, the AVG components are 0 too. The box prior and the shrinkage are unchanged.
- **GS%:** games started divided by games played, defined whenever MP > 0.
- **Team adjustment with no team games before the cutoff:** *c* = 0. Players with MP = 0 are never shifted.
- **Opening day of the as-of clock:** every rating equals its second-regression target.

## 4. BIL inputs, clocks and leakage

| Step | BIL input | Descriptive clock | As-of clock |
| --- | --- | --- | --- |
| Possessions, lineups, points | Canonical model rows: `gold` 2004–25 (#171) and `silver` 2025–26 (#166), as in `lebron-luck` (#314) | That regular season | Regular-season possessions before the cutoff date |
| Attempts (on-court 3PA/FTA by side, shooter) | #314's `<season>.attempts.parquet`, joined to model rows. No new event parsing. | That season | Before the cutoff |
| Luck rates (teammate FT% and 3P% and the 3P pool, team opponent FT% and 3P%) | Owned model-row attempts (§3.1). Prior-season rates come from pinned regular-season box logs, as in `lebron-luck-v4`. | Season totals over model rows (S6) | Pooled model-row counts before the cutoff, padded with S7's X (24.11 FTA, 242.61 3PA) toward a prior-season rate, which is itself padded toward the prior-season league rate (**Original**, as #314). The prior-season rate is the team's own pooled FT% or 3P% (all players, no exclusion), or for defense the team's prior-season opponent rate. The padded teammate pool rate serves as p_FT,tm and as p_season,tm in p̃, weighted by the pool's attempts before the cutoff. |
| Box rates, GS%, MP, pace | Regular-season box logs and opening lineups | That season | Games before the cutoff |
| S5 coefficients and shrinkage constants | External constants from 2018 | Fixed | Fixed. Fit on seasons overlapping BIL's pre-2023 development period, so `pipm-classic` development metrics carry that label. They predate all 2023–26 evaluation seasons. |
| `pipm-refit` coefficients | #28 labels | Dated parents (§3.4) | Same dated parents |
| Team ratings for the adjustment | Canonical rows | That season | Before the cutoff |

**Early season and rookies (forecasting estimand).** S5 describes no prior-season input to the daily database. **Inferred:** on opening day every player would sit at the second regression's replacement targets.
- **Primary (Original): prior-season carry.** The as-of rating replaces the second regression's targets (−1.7 and −0.3, over 350 and 450 minutes) with the player's season *s*−1 descriptive O-PIPM and D-PIPM. The 350 and 450 minutes are kept.
  - **Same arm:** the target is computed under the same configuration as the arm (coefficients, luck or `raw`, team rule including `T-off`, re-centering, box-only), so an ablation changes its carry target too.
  - **Seasons without canonical rows** (2003–04, 2011–12, 2013–14, 2017–18): the target is that season's box-only rating (§7's form, which includes the second regression) from the pinned box logs (`BOX_PINS` cover 2003–04 onward). For `T-sos`, opponent ratings also come from the team box logs.
    - Its GS% proxy is the share of the player's games in which his minutes ranked in his team's top five that game. The box logs carry no starter flag.
    - Its `T-raw` team ratings come from the team box logs' points and `poss`.
  - **No prior target:** a player who did not play in season *s*−1, including a rookie, keeps S5's replacement targets. So does every player whose arm has no value for *s*−1, such as `pipm-refit` in 2006–07.
- **Experimental ablation `T-pad`:** the as-of team target is padded per side toward the team's prior-season relative rating with S7's `pm_100` X = 1,007.21 possessions. This tests whether the unshrunk season-to-date team rating dominates the first weeks.
- **Ablation `carry-none`:** S5's replacement targets for everyone, the literal reading.

**Leakage guardrails.**
- Every as-of value for date *d* uses only games dated before *d*. A test must show that appending later games leaves earlier as-of values unchanged.
- Prior-season targets use only ended seasons.
- `pipm-refit` parents use labels at origins closing *s*−1 or earlier, and evaluation-season parents use data before 2023-07-01 only.

## 5. Unknowns register

1. Whether the teammate FT% "average teammate" excludes player *i* (BIL: excluded) and whether it is attempt-weighted (BIL: ratio of team totals).
2. The off-court identity for defense. S6 shows it only for offense; BIL applies the same identity.
3. How Goldstein handled traded players and which possessions counted as "on".
4. The exact form of both shrinkage steps (§3.5), and whether the four components or only on/off are shrunk. S5 says "all four."
5. Whether the box intercepts are re-centered each season.
6. The team adjustment's target (raw or schedule-adjusted, luck-adjusted or not) and whether it is split by side. `T-luck` registers the league-rate reading.
7. Whether the WA constants and r̄ use luck-adjusted ratings.
8. How the daily database treats early-season and rookie samples beyond S5's two shrinkage steps.
9. Whether published PIPM history was restated after 2018.

Competing readings that could change results enter #332 as preregistered ablations: 4 (shrinkage), 5 (re-centering), 6 (`T-raw`, `T-sos`, `T-luck`, `T-off`) and 8 (`carry-none`). Readings 1 and 2 are fixed by the Inferred rules above, and reading 3 by the Original stint rule (§3.2). They are tested by S6's worked example where it covers them.

## 6. Published PIPM values (ADR-0054)

- Published PIPM values are agreement diagnostics only, after #332 commits its freeze record. This covers Goldstein's spreadsheets, BBall Index tables and archived snapshots (#333). They never enter fitting, shrinkage, re-centering, team-adjustment choice, calibration, or the choice between configurations.
- S5's coefficients and constants are documented method inputs, not PIPM outputs, and may be used directly. S5's in-text examples (for example Curry's 2016–17 +12.1) are not targets either. The one carve-out is S6's Kawhi arithmetic, used as a unit-test fixture of the formulas (§3.1) and never as a selection criterion.
- This specification does not authorize any capture, so #333 stays blocked until a capture route is approved. #333 must follow ADR-0051 and ADR-0054, store raw files privately, and commit only aggregate statistics with attribution.
- **Update (2026-12-06):** the ADR-0054 amendment approved #333's archive and GitHub-copy routes after the #332 freeze. The capture recovered a primary-tier 2017–18 table and a secondary-tier copy covering 1973–74 to 2017–18. See the [data-source ledger](../data-sources.md). The post-freeze agreement diagnostic (#405) is in [pipm-agreement.md](pipm-agreement.md). With 500+ minutes, `pipm-classic` total r = 0.942. `T-raw` and `T-sos` cannot be told apart by agreement, and centering is not isolated. Across all rows, D-PIPM r is 0.899, below #405's 0.90 threshold. The published MP column appears to include playoff minutes (Inferred).

## 7. Preregistered evaluation for #332

- **Data periods:**
  - Every selection is made before 2023-07-01, on #305's corrected folds (#310). `pipm-classic` has nothing to select. `pipm-refit` has only its dated parents.
  - 2023–24 and 2024–25 `gold`: labeled previously inspected.
  - 2025–26 `silver`: labeled development-exposed.
  - `pipm-classic` development metrics are labeled as using external 2018 constants fit on overlapping earlier seasons.
- **Freeze first:** before any 2023+ outcome is scored, commit a freeze record with the manifest hashes of the PIPM builds and every configuration and parameter, following `lebron-freeze-v2.json`.
- **Primary arms:** as-of daily `pipm-classic` and `pipm-refit`, each with luck adjustment, `T-raw`, no re-centering and prior-season carry. Both are reported; `pipm-classic` is the documented reference.
- **Comparators:** frozen `ei_daily`, DARKO DPM on corrected folds (#310), LEBRON v2 (`lebron-classic`, `lebron-2026`; ADR-0053), `team_daily` and `hca`.
- **Possession predictor (fixed now, not selected later).** Each scored possession is predicted as level + Σ_offense O-PIPM − Σ_defense D-PIPM, per 100 possessions, from the as-of ratings before the game's date.
  - The level is LEBRON v2 `classic`'s rule, `recent:30` (ADR-0053), reused without reselection.
  - Context and home-court effects enter only through the harness's matched calibration, exactly as for LEBRON v2.
  - Every PIPM arm and ablation uses this same predictor. No PIPM-specific parameter is selected on any fold.
- **Harness:** the M11 shared scorer (`src/bil/evaluation/`, #346/#347) if it is merged before #332 starts. Otherwise use LEBRON v2's path: matched #39 daily margin heads fit on 2021–23 development games, with minutes and pace held fixed, on DARKO's exact scored possessions and games. The freeze record names the harness.
- **Primary metric:** regular-season possession MSE against unadjusted actual points, overall and for days 0–14. The paired difference gets a game-clustered 95% bootstrap interval. An arm or ablation "improves" only if that interval lies entirely below 0.
- **Secondary metrics:**
  - Team-game margin RMSE and win log loss, with game- and week-clustered intervals.
  - Calibration.
  - Year-to-year stability of the descriptive ratings.
  - Prediction of next-season independent RAPM.
  - Split-half and year-to-year stability of the luck-adjusted against the `raw` components, on development seasons (#330's falsification check).
- **Ablations, each run against `pipm-classic`:**
  - Luck adjustment: on vs `raw`.
  - Box only: the box prior "used by itself" (S5's pre-2000 form, **Inferred**) in place of the combination, then the second regression and the arm's team adjustment. S5 does not say whether its pre-2000 values were regressed. BIL keeps the second regression so that low-minute values stay finite and the §3.8 rules apply unchanged (**Original**). S5's own pre-2000 target is schedule-adjusted, so box only under `T-sos` is its closest reading.
  - Plus-minus only: the combination without the box term.
  - Team adjustment: `T-raw` vs `T-sos` vs `T-luck` vs `T-off`.
  - Box re-centering: off vs on.
  - First shrinkage: √(MP/3936) vs none.
  - Early season: carry vs `carry-none`, and `T-raw` vs `T-pad` as of.
  - Coefficients: `pipm-classic` vs `pipm-refit`.
  - Clocks: descriptive vs as-of, for stability only.
  - Structural head-to-head: `pipm-classic` vs `lebron-classic` v2.
- **Falsification:**
  - Report every negative ablation.
  - If full PIPM does not improve on box only, or if the luck adjustment or the team adjustment worsens possession MSE, report that directly. `pipm-classic` keeps the documented method regardless (project plan rule 3).
  - If `pipm-classic`'s minute-weighted league mean before the team adjustment drifts by more than 0.5 points per 100 in 2023–26 (#331), report the drift. Re-centering and `pipm-refit` are already in the grid, and `pipm-classic` is not altered.
- **Agreement diagnostic:** only after the freeze, and only if #333 captured snapshots (§6).
