# BPM 2.0: methodology specification and unknowns register (M10c.1, #336)

**Status:** Specification only, nothing implemented yet. It pins the BPM 2.0 reference estimands, the BIL input mapping and clocks, the unknowns, and the #338 evaluation, before any build. [ADR-0055](../DECISIONS.md#adr-0055--bpm-20-reference-and-use-of-published-bpm-values) records the decisions.

**Labels:**
- **Documented:** stated by Myers in S8, including the arithmetic of S8's worked examples.
- **Inferred:** a reading of indirect or ambiguous evidence.
- **Experimental:** a BIL test arm.
- **Original:** a BIL choice where the source is silent.
- **Unknown:** not published.

Nothing here may be fit, selected or tuned against published BPM values (ADR-0055). The project plan's rules 1 and 5 apply to BPM outputs as they do to EPM, LEBRON and PIPM. BPM 2.0 has no refit arm: refitting box coefficients on BIL's RAPM is the M3 box SPM's role (#335, out of scope).

## 1. Sources

| ID | Source | Used for |
| --- | --- | --- |
| S8 | Daniel Myers, [About Box Plus/Minus (BPM)](https://www.basketball-reference.com/about/bpm2.html), "Box Plus/Minus, Version 2.0", Basketball-Reference, February 2020. Retrieved 2026-12-06. | Every formula and constant below |
| S7 | Medvedovsky, [stabilization rates and padding](https://kmedved.com/2020/08/06/nba-stabilization-rates-and-the-padding-approach/), 2020, as in #314 and #331 | The as-of `T-pad` constant only (§4) |

**Retrieval (2026-12-06).** One agent read of S8, which `basketball-reference.com/robots.txt` allows (`/about/` is not disallowed and Claude agents are not named). It is a documentation page, not a data table. No other Sports Reference page was requested. The read returned the first 39,939 of 56,536 characters verbatim; the rest came back only as a tool summary. Everything below rests on the verbatim part. The 1974–77 turnover estimator appeared only in the summary and is not used (BIL starts in 2003–04). S8 links a Google Sheet and shows player lists; both hold published BPM values and are not read (§6).

**Second read (#414, 2026-12-08).** The #414 review flagged that the first read was truncated, so the lead made one more request for the same page (robots.txt checked again: `/about/` is allowed, and Claude agents are not named), with no other Sports Reference request. The text was extracted locally and checked against every item the review raised. **Findings:**
- **There is no 120% team-rating multiplier in BPM 2.0.** The full text's calculation sums "RawBPM * % of minutes played" (its earlier team-adjustment paragraph says possessions) to the lead-corrected adjusted team rating, with no multiplier: the worked example sums Cleveland to +3.24, not 1.2 × 3.24. S8 never mentions a 120% factor. That it comes from BPM 1.0 is **Inferred** from outside knowledge, not stated in S8. Nothing changes.
- **Baseline B is still unpublished.** The full text gives only the step ("compare this to the baseline points per adjusted shot attempt used by the regression") and the worked example's "34.9 adjusted to 30.4". Unknown 1 stands. By §3.5 and §6, B is never chosen to reproduce the LeBron cell, so the +0.51 gap between BIL's 2016–17 LeBron (8.11 in v3, 8.13 in v4) and S8's 7.6 is **Inferred** to come from registered unknowns and differing inputs, not from a formula defect. #339's audit supports that inference: the main clean-season difference enters through the adjusted-points term, consistent with an effective B about 0.05 below `pts-fit` (Inferred, not adopted, and never to be used to set B); see [bpm-validation.md](bpm-validation.md#published-bpm-agreement-audit-339).
- **OBPM AST shows a single value (0.476).** The full OBPM table confirms BIL's reading of unknown 2 as one constant. S8's commentary agrees: "For bigs, though, the offensive value of assists is less than the total value", which holds against BPM's position-5 value of 1.034.
- **"Average lead" is the team's lead over the game** ("estimate what the team's average lead was"). That supports the #414 correction of L̄ in §3.6.

## 2. Estimands

S8: BPM is points per 100 possessions above league average (0.0), a pure rate. OBPM is the offensive regression and DBPM = BPM − OBPM, the two having been fit jointly (**Documented**). VORP carries playing time.

- **Descriptive (Original, following S8):** single-season, regular-season `BPM`, `OBPM`, `DBPM` and `VORP` with every input on a season-long clock.
- **Forecasting (Original):** daily as-of `BPM`, `OBPM` and `DBPM` before each cutoff date, from regular-season games strictly before that date, with the low-minute regression of §3.8. **Amended at #414:** the cutoffs are every regular-season game date plus the day after the last one. Without that final cutoff, the last day's games never reached the playoff or end-of-season snapshot. Only this estimand enters the #338 outcome benchmark. VORP is descriptive only.

**Configuration.** One reference configuration, `bpm2`, with S8's published coefficients, never refit. The variants in §3 and §7 are ablations of `bpm2`.

**Out of scope:** BPM 1.0, game-level BPM (S8's post-1985 game-by-game form, other than its small-sample rule in §3.8), the pre-1974 position regression, and seasons before 2003–04.

## 3. Pipeline specification

S8's sequence, per team (stint) and clock: per-100 box rates → position and role → team-context points adjustment → raw BPM and raw OBPM → team adjustment → (as-of only) low-minute regression → DBPM and VORP.

### 3.1 Per-100 rates and possessions

- **Documented (S8):** all statistics are per 100 team possessions.
- **Original:** player per-100 rates are stat × 100 / player possessions, where player possessions are the summed `poss` column of the pinned regular-season player game logs (`BOX_PINS`, the logs PIPM and LEBRON use). That column counts possessions with the player on court (**Inferred**: an offense/defense average, as NBA Stats reports it). Team possessions are the team log's `poss`. S8 does not give a possession estimator; B-Ref's box-derived estimate may differ from the NBA's, which is a known source of difference for #339.
- **Possession share (Original scaling):** sᵢ = 5 · possᵢ / Σⱼ possⱼ, summing over every player of the team on the same clock. It is S8's "% of possessions played" (S8's LeBron VORP example uses 0.70). Raw player `poss` divided by team `poss` sums to about 5.06 per team (2018–19 logs: 5.02–5.11), so it is rescaled to sum to exactly 5. For a traded player, possᵢ is his possessions with that team and the denominator is that team's full total, so stint shares never exceed the team's.
- **Adjusted shot attempts (Inferred):** TSA = FGA + 0.44 · FTA. S8 labels the FTA row "FTA (=0.44*FGA)", and in all four role rows the FTA coefficient equals 0.44 × the FGA coefficient (−0.246 = 0.44 × −0.560, −0.343, −0.145, −0.208 likewise).

### 3.2 Position estimate

**Documented (S8 appendix, "Current" column):**

Pos_reg = 2.130 + 8.668 · %TRB − 2.486 · %STL + 0.992 · %PF − 3.536 · %AST + 1.667 · %BLK

- **Inferred:** the STL and BLK coefficients belong to the "Current" column, because steals and blocks were not recorded before 1973–74, so the "Pre-1974" regression cannot use them.
- **Inferred:** "% of Team X" is the player's share of the team's X while he is on court: **%Xᵢ = Xᵢ / (X_team · sᵢ)**, with sᵢ from §3.1 (X_team · sᵢ estimates the team's X during his possessions). It is 0.2 for a player at the team's per-possession rate, and 0.30 for a player who takes 30% of his team's rebounds while on court. The denominator is the team's own stat, not team plus opponent.
- **Small samples (Documented):** "a weighted average of the results of this regression (weighted by minutes played) and 50 minutes of the player's listed position": Pos₁ = (MP · Pos_reg + 50 · Pos_listed) / (MP + 50).
- **Listed position (Original):** from the SportsDataverse roster `position` field: G = 1.5, G-F or F-G = 2.5, F = 3.5, F-C or C-F = 4.5, C = 5.0, missing = 3.0. The descriptive clock uses season *s*'s roster file. The as-of clock uses season *s*−1's file and 3.0 when the player is absent from it, so no end-of-season roster enters an as-of value.
- **Team normalization and clipping (Documented):** a constant *k* is added to every team player's value before clipping, so the minutes-weighted team mean of clip(Pos₁ + *k*, 1, 5) is 3.0; S8 repeats this because clipping moves the mean. **Original:** *k* is solved exactly by bisection (the clipped mean is monotone in *k*) to |mean − 3| < 1e-9, which is S8's recursion taken to convergence. Weights are minutes in the team stint.

### 3.3 Offensive role estimate

**Documented (S8 appendix):**

Role_reg = 6.00 − 6.642 · %AST − 8.544 · %ThreshPts

- **Threshold points (Documented):** points above a threshold points-per-true-shot-attempt that is 0.33 below the team average. ThreshPtsᵢ = PTSᵢ − TSAᵢ · (PPTSA_team − 0.33), with PPTSA_team = PTS_team / TSA_team. %ThreshPts uses the same share-per-possession scaling as §3.2.
- **Small samples (Documented):** add 50 minutes at role 4.0: Role₁ = (MP · Role_reg + 50 · 4.0) / (MP + 50).
- **Team normalization and clipping (Documented):** as for position, to a minutes-weighted team mean of 3.0, clipped to [1, 5].
- S8 builds the role *target* from play-by-play (assists, shot location, assisted %), but estimates each player's role from these two box features (**Documented**). BIL uses only the box regression.

### 3.4 Coefficients and interpolation

**Documented (S8 tables).** Position coefficients interpolate linearly between position 1 and 5: c(p) = c₁ + (c₅ − c₁)(p − 1)/4. Role coefficients interpolate the same way in role. S8's LeBron 2017 example (position 2.3, role 1.0) reproduces this for AST (0.727), ORB (0.473), DRB (0.137), STL (1.252) and BLK (1.125).

| Variable | BPM pos 1 | BPM pos 5 | OBPM pos 1 | OBPM pos 5 |
| --- | --- | --- | --- | --- |
| Adj. PTS (§3.5) | 0.860 | 0.860 | 0.605 | 0.605 |
| 3PM | 0.389 | 0.389 | 0.477 | 0.477 |
| AST | 0.580 | 1.034 | 0.476 | 0.476 |
| TOV | −0.964 | −0.964 | −0.579 | −0.882 |
| ORB | 0.613 | 0.181 | 0.606 | 0.422 |
| DRB | 0.116 | 0.181 | −0.112 | 0.103 |
| STL | 1.369 | 1.008 | 0.177 | 0.294 |
| BLK | 1.327 | 0.703 | 0.725 | 0.097 |
| PF | −0.367 | −0.367 | −0.439 | −0.439 |

| Variable | BPM role 1 | BPM role 5 | OBPM role 1 | OBPM role 5 |
| --- | --- | --- | --- | --- |
| FGA | −0.560 | −0.780 | −0.330 | −0.472 |
| FTA | −0.246 | −0.343 | −0.145 | −0.208 |

- **Single-value rows (Inferred).** S8's table shows one value for BPM PTS, 3PM, TOV and PF and for OBPM PTS, 3PM, AST and PF. The BPM values are confirmed constant by the LeBron example, whose rows use 0.860, 0.389, −0.964 and −0.367 unchanged at position 2.3 (**Documented**). The OBPM ones are read as constant across positions. For OBPM AST, S8's prose says assists count less for bigs than in total BPM; a constant 0.476 against BPM's 1.034 at position 5 satisfies that, but a lost second cell cannot be excluded (unknown 2).
- **Position constant (Documented):** 0 for positions ≥ 3, falling linearly to −0.818 (BPM) or −1.698 (OBPM) at position 1: −0.818 · (3 − p)/2 for p < 3.
- **Role constant (Documented endpoints, Inferred shape):** −2.774 at role 1, 0 at role 3, +2.774 at role 5 (OBPM: ∓0.860). BIL reads it as linear through all three points: 2.774 · (r − 3)/2. S8's example uses the role < 3 branch.
- **Raw BPM (Documented):** raw = Σ_k c_k(p, r) · x_k + position constant + role constant, with x_k the per-100 rates. Raw OBPM is the same with OBPM coefficients.

### 3.5 Team-context points adjustment

**Documented (S8):** "Calculate the team-average points per adjusted shot attempt and compare this to the baseline points per adjusted shot attempt used by the regression." Then "adding a constant points per adjusted shot attempt to all players on the team."

- **Inferred (form):** Adj. PTSᵢ = PTSᵢ + TSAᵢ · (B − PPTSA_team), per 100. The constant is in points per adjusted shot attempt, so it becomes points through the player's own attempts. S8's LeBron cell ("34.9 adjusted to 30.4") is consistent in direction: an efficient team's players are adjusted down.
- **Unknown (baseline B).** S8 gives no value. **Primary `pts-fit` (Original):** B is the league PTS/TSA over the pinned box logs for 2003–04 to 2015–16, the overlap of BIL's data with S8's fitting window (1996–97 to 2015–16, §6). It is one constant, computed once from box totals and recorded in the build manifest. Like S8's coefficients, it is a fixed fit-era constant: it is pre-cutoff for every 2016–17 and later value, including all 2023–26 evaluation seasons, and it overlaps (uses later seasons for) as-of values in 2003–04 to 2015–16. Development metrics for those seasons carry that label.
- **Ablation `pts-season` (Experimental):** B is the league PTS/TSA on the same clock, which removes era drift in shooting.
- **Ablation `pts-off`:** no adjustment.
- The LeBron cell is not a target and B is never chosen to reproduce it (§6).

### 3.6 Team adjustment

**Documented (S8):** the team-adjustment constant acts as the intercept. Raw BPM weighted by "% of possessions played" is shifted to sum to the team's "adjusted efficiency" per 100. The typical constant is about −8. The rating is "corrected for the effect of leading or trailing": teams play about 0.35 points per 100 worse per point of lead, and half of that is applied to the team.

- **Rule (Documented, possession weights):** for each team stint, one constant *c* for all players with possessions, so that Σᵢ sᵢ · (rawᵢ + *c*) = T. S8's sequence section says "% of minutes"; its team-adjustment section says possessions, which BIL follows (**Inferred**).
- **Lead correction (Documented magnitude, Inferred sign):** T includes + 0.175 · L̄, where L̄ is the team's average score margin at the start of every possession it plays, on offense and on defense. **Amended at #414 (2026-12-08):** through v3, L̄ averaged offensive possessions only. An offense usually starts slightly behind, because the opponent has just scored, so the league-mean L̄ was biased by −0.50 to −0.64. Two-sided averaging makes the possession-weighted league mean exactly 0. This is an implementation correction to S8's "average lead", made after the v1 freeze. It applies from `bpm-rating-v4`, which needs its own freeze (`bpm-freeze-v2`) before any rescoring. S8's example raises a +3.0 rating to +3.24 at a 1.4-point average lead, though its text writes "−0.24"; BIL follows the arithmetic. **Original:** L̄ comes from the canonical model rows (`gold` 2004–25, `silver` 2025–26) on the same clock. Seasons without rows (2003–04, 2011–12, 2013–14, 2017–18) use L̄ = 0 and are flagged.
- **Unknown (meaning of "adjusted").** **Primary `T-sos` (Inferred):** T = net rating per 100 relative to league (ORtg − DRtg, unadjusted points over box-log possessions) plus the possession-weighted mean of opponents' net ratings on the same clock, plus the lead correction. This is PIPM's `T-sos` rule (#331). "Adjusted efficiency" usually means schedule-adjusted on Basketball-Reference.
- **Ablation `T-raw`:** no schedule term. **Ablation `lead-off`:** L̄ = 0. **Ablation `T-off`:** no team adjustment, emitting `raw_bpm`, `raw_obpm` and `raw_dbpm` = raw_bpm − raw_obpm. **Ablation `T-pad` (as of only):** the as-of team target is padded toward the team's prior-season descriptive target with S7's `pm_100` X = 1,007.21 possessions, as in PIPM.
- **OBPM (Unknown, Original):** S8 does not describe OBPM's own constant. BIL applies the same rule with the offensive target T_O = (ORtg − league) + the offensive half of the schedule term + 0.0875 · L̄ (half the lead correction). Then DBPM = BPM − OBPM satisfies Σ sᵢ · DBPMᵢ = T − T_O.
- **Invariant:** within each team stint and on both clocks, the team-adjusted values *before* the as-of low-minute regression (§3.8) satisfy Σ sᵢ · BPMᵢ = T and Σ sᵢ · OBPMᵢ = T_O to 1e-6 (#337's falsification). The regression then moves low-minute players, so final as-of values are not constrained; #337 emits both.
- **No team games before the cutoff:** *c* = 0.

### 3.7 Traded players (Original)

S8 is silent. Position, role, team context and team adjustment are computed per team stint against that team. A player-season's BPM and OBPM are the possession-weighted mean over stints; MP and possessions are sums; VORP is the sum of stint VORPs.

### 3.8 Low-minute regression and VORP

- **Low-minute regression (Documented for S8's game-level ratings):** ReMPG = MP / (G + 4); Est = −4.75 + 0.175 · ReMPG; w = max(0, (450 − MP)/3) minutes; BPM_reg = (MP · BPM + w · Est) / (MP + w).
  - **Descriptive clock:** not applied. S8's season BPM has only the position and role shrinkage.
  - **As-of clock (Original application):** applied after the team adjustment. **Primary `carry`:** Est is replaced by the player's season *s*−1 descriptive BPM (same configuration and ablation as the arm) after S8's small-sample rule applied with his season *s*−1 MP′ and G′ (all teams): target = (MP′ · BPM′ + w′ · Est′) / (MP′ + w′), with w′ = max(0, (450 − MP′)/3) and Est′ = −4.75 + 0.175 · MP′/(G′+4); the current-season regression keeps S8's weight *w*. The OBPM target uses OBPM′ and Est′ · 1.7/2.0. Amended 2026-12-06 before the #338 freeze, after #337's build showed unregressed cameo targets above 100 (Original). Otherwise S8's Est. **Ablation `carry-none`:** S8's Est for everyone.
  - **OBPM (Original):** the same weight, toward the prior-season OBPM under `carry`, otherwise toward Est · 1.7/2.0 (S8's replacement split, −1.7 offense and −0.3 defense, below). DBPM = BPM − OBPM.
  - **MP = 0 before the cutoff** (a carried player who has not yet played this season): BPM and OBPM equal their targets. A player with neither current-season minutes nor a prior-season rating, such as a rookie before his first game, has no as-of row; the #338 predictor gives him the replacement split (§7).
- **VORP (Documented):** (BPM + 2.0) · sᵢ · (team games / 82), per stint, summed. S8's example: (7.6 + 2.0) × 0.70 × 82/82 = 6.7. S8 states replacement level as about −1.7 offense and −0.3 defense.

### 3.9 Worked-example fixture

S8's LeBron 2017 example is a unit-test fixture of §3.4's arithmetic only (as PIPM used S6's Kawhi example): from S8's stated per-100 inputs, position 2.3 and role 1.0, the test checks each unrounded interpolated coefficient to ±0.0015, the position (−0.3) and role (−2.8) constants to ±0.05, and the raw sum (15.6) to ±0.15 (S8 rounds its column total). It never selects B, the team target or any variant (§6).

## 4. BIL inputs, clocks and leakage

| Step | BIL input | Descriptive clock | As-of clock |
| --- | --- | --- | --- |
| Box counts, MP, possessions, G | Pinned regular-season player and team game logs (`BOX_PINS`, 2003–04 onward) | That season | Games dated before the cutoff |
| Listed position | SportsDataverse rosters (ending-year file names: `rosters_2011` is 2010–11) | Season *s* file | Season *s*−1 file, else 3.0. The files are end-of-season or latest-refresh lists, so a season *s*−1 file may carry later corrections; this is a minor caveat for a static attribute that enters with 50 minutes' weight. |
| Team context B, PPTSA | Team logs | `pts-fit` constant; team PPTSA over the season | Same constant; team PPTSA before the cutoff |
| Team ratings and schedule term | Team logs, as PIPM `T-sos` | That season | Before the cutoff |
| Lead correction L̄ | Canonical model rows | That season | Before the cutoff |
| S8 coefficients and constants | External constants from 2020 | Fixed | Fixed. Fit on 1996–97 to 2015–16 RAPM, overlapping BIL's pre-2023 development seasons, so development metrics carry that label. They predate all 2023–26 evaluation seasons. |

**Seasons.** Descriptive values for 2003–04 to 2025–26 (the `carry` targets need 2003–04); as-of values for every season with daily cutoffs in #338's cohort.

**Leakage guardrails.**
- Every as-of value for date *d* uses only games dated before *d*. A test must show that appending later games leaves earlier as-of values unchanged.
- Prior-season targets and positions use only ended seasons.
- `pts-fit`'s B uses 2003–04 to 2015–16 only, and is labeled as overlapping for as-of values in those seasons (§3.5).

## 5. Unknowns register

1. The team-context baseline B and the exact form of the points adjustment (§3.5). Ablations `pts-season`, `pts-off`.
2. The OBPM AST coefficient at position 5 (§3.4): one value shown, read as constant. Not ablatable without a number; #339's post-freeze audit may reveal it.
3. Whether the team target is schedule-adjusted (§3.6). Ablation `T-raw`.
4. The sign of the lead correction (text and arithmetic disagree; BIL follows the arithmetic). Ablation `lead-off`.
5. OBPM's own team constant and the split of the lead correction (§3.6). Not ablated: the lead term is a fraction of a point per 100 for most teams, and BPM itself does not depend on the split.
6. Minutes versus possession weights in the team adjustment (§3.6). Not ablated: after the §3.1 rescaling the two differ only through on-court pace differences between players of one team.
7. How "% of Team X" is scaled (§3.2) and whether the team denominator includes opponents. Not ablated: at the 0.2 scale a team-average player maps to position 2.13 + 0.2 · 5.305 = 3.19 and role 6 − 0.2 · 15.186 = 2.96, both near the 3.0 team mean, while a team-plus-opponent denominator gives position near 2.3. That supports the chosen scale, and the team normalization absorbs any level difference, though not a change in spread.
8. The listed-position mapping and the role-constant shape above role 3 (§3.2, §3.4). Not ablated: the listed position enters with 50 minutes' weight before normalization, and the role constant's endpoints are documented.
9. Whether and how S8's small-sample rule applies to season or daily ratings (§3.8). Ablation `carry-none`.
10. Traded players (§3.7). Not ablated: per-stint context is the natural reading of a team-based method, and traded stints are a small share of possessions.
11. Whether published BPM history has been restated since 2020.

## 6. Published BPM values (ADR-0055)

- Published BPM, OBPM, DBPM and VORP (Basketball-Reference tables, S8's player lists and its linked Google Sheet) are agreement diagnostics only, after #338 commits its freeze record. They never enter fitting, B, the team target, variant choice, calibration or shrinkage.
- S8's coefficients and constants are documented method inputs, not BPM outputs, and are used directly. Myers fit them on four 5-year RAPM regressions covering 1996–97 to 2015–16 (S8). They predate every 2023–26 evaluation season and overlap BIL's pre-2023 development folds.
- S8's LeBron arithmetic is a unit-test fixture only (§3.9).
- **Sports Reference data use.** Sports Reference's [data-use policy](https://www.sports-reference.com/data_use.html) and ADR-0051 rule out automated scraping. #339 may use only a small manually checked or maintainer-supplied audit table (15–25 player-seasons), after the freeze, with attribution. No agent fetches Basketball-Reference data pages.

## 7. Preregistered evaluation for #338

- **Data periods:**
  - Nothing is selected: `bpm2` has no fitted parameter, and every variant is fixed here.
  - 2023–24 and 2024–25 `gold`: labeled previously inspected.
  - 2025–26 `silver`: labeled development-exposed.
  - Development metrics are labeled as using external 2020 constants fit on overlapping 1996–2016 seasons.
- **Freeze first:** before any 2023+ outcome is scored, commit `docs/research/bpm-freeze-v1.json` with the build manifest hashes and every configuration and parameter, following `pipm-freeze-v1.json`.
- **Primary arm:** as-of daily `bpm2`: `pts-fit`, `T-sos` with lead correction, `carry`.
- **Comparators:** frozen `ei_daily`, DARKO DPM on corrected folds (#310), LEBRON v2 (`lebron-classic`), PIPM (`pipm-classic`, #332), `team_daily` and `hca`.
- **Possession predictor (fixed now).** Each scored possession is predicted as level + Σ_offense OBPM − Σ_defense DBPM, per 100 possessions, from the as-of ratings before the game's date. The level is LEBRON v2 `classic`'s `recent:30` head reused without reselection, as in #332. Players with no rating get the replacement split (−1.7, −0.3) (S8). Every arm and ablation uses this predictor.
- **Harness:** the M11 shared scorer (`src/bil/evaluation/`), exactly as #332: native view primary, shared M11 views secondary, on DARKO's exact scored possessions and games. Game metrics use the matched #39 daily margin heads fit on 2021–23 development games, with minutes and pace held fixed, as for LEBRON v2 and PIPM. The freeze record names the harness commit.
- **Primary metric:** regular-season possession MSE against unadjusted actual points, overall and for days 0–14. The paired difference gets a game-clustered 95% bootstrap interval (2,000 resamples, seed 2023). An arm or ablation "improves" only if that interval lies entirely below 0.
- **Secondary metrics:** team-game margin RMSE and win log loss with game- and week-clustered intervals; calibration; year-to-year stability of descriptive BPM; prediction of next-season independent RAPM (#28 labels).
- **Ablations, each against `bpm2`:**
  - Team adjustment: `T-off` (`raw_bpm`), `T-raw`, `lead-off`, `T-pad`.
  - Position and role: fixed position 3.0 and role 3.0 for everyone (no interpolation, zero position and role constants) against full BPM 2.0.
  - Points context: `pts-season`, `pts-off`.
  - Early season: `carry-none`.
  - Clocks: descriptive vs as-of, for stability only.
  - Structural head-to-head: `bpm2` vs `pipm-classic`, the box-plus-on/off step above it.
- **Falsification:**
  - Report every negative ablation.
  - If as-of `bpm2` does not beat `hca` and `team_daily` on possession MSE, or the team adjustment worsens it against `raw_bpm`, report that directly. `bpm2` keeps the documented formula (project plan rule 3).
  - If the minute-weighted league mean of raw BPM before the team adjustment drifts by more than 1 point per 100 across 2003–26, report the drift; `pts-season` is already in the grid.
- **Agreement diagnostic:** only after the freeze, and only from #339's manual table (§6).
