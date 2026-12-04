# LEBRON: methodology specification and unknowns register (M10.1, #313)

**Status:** Specification only, nothing implemented yet. It pins the reference estimands, the two published configurations BIL replicates, the BIL input mapping and clocks, and the #318 evaluation. [ADR-0052](../DECISIONS.md#adr-0052--lebron-reference-versions-and-use-of-published-lebron-values) records the decisions.

**Labels:**
- **Documented:** stated by the LEBRON authors, or in a source they name as the method.
- **Inferred:** a reading of indirect evidence.
- **Experimental:** a BIL test arm.
- **Original:** a BIL choice where the sources are silent.
- **Unknown:** not published.

Nothing here may be fit, selected or tuned against published LEBRON values. The project plan's rules 1 and 5 apply to LEBRON outputs as they do to EPM.

## 1. Sources

All sources were retrieved on 2026-12-03.

| ID | Source | Notes |
| --- | --- | --- |
| S1 | BBall Index, [LEBRON Introduction](https://www.bball-index.com/nba/about/lebron), "Last updated May 24, 2022" | The maintainer read it in a browser and supplied the text and screenshots, because agent fetches return only a client-rendered shell. Includes the FAQ. |
| S2 | BBall Index, [Offensive Roles](https://www.bball-index.com/nba/about/offensive-roles), "Last updated August 19, 2022" | Maintainer-supplied text, as with S1. |
| S3 | BBall Index, [WNBA LEBRON](https://www.bball-index.com/wnba/about/lebron), as displayed on 2026-12-03 | Maintainer screenshots. Undated text on decay RAPM, k-means archetypes and soft GMM assignment, plus a dated "Update - 6/30/2026" and an Expected LEBRON section. |
| S4 | BBall Index NBA home page (screenshot, 2026-12-03) | Shows 2026–27 LEBRON leaders during the season, and labels for position class, offensive role and defensive role. |
| S5 | Goldstein, [Introducing Player Impact Plus-Minus](https://fansided.com/2018/01/11/nylon-calculus-introducing-player-impact-plus-minus/), 2018-01-11 | Text, plus full-size equation images. SHA-256: box table `474c490274f1595c210fa79d40db5bf1b20ff56a98beffff19e3adb8d8b261fb`; combination table `b394b2916d834510b8b31b2361054bf376a2431f4ae1d0799e972c8c35c4f377`; Wins Added `f0f77cf3da6cbcbd24dc59f2a5a6735db852fba83e92faaa0c8d494f2257c41e`. |
| S6 | Goldstein, [Defining and calculating luck-adjusted ratings](https://fansided.com/2018/01/08/nylon-calculus-calculating-luck-adjusted-ratings/), 2018-01-08 | Text, with a worked example: 2016–17 Kawhi Leonard. S1 says the method "deserves credit from both Nathan Walker and Jacob Goldstein." |
| S7 | Medvedovsky, [NBA stabilization rates and the padding approach](https://kmedved.com/2020/08/06/nba-stabilization-rates-and-the-padding-approach/), 2020-08-06 | Text, plus the padding table image (SHA-256 `d19f7a7742d17918f898d17a973a3e7511d98ad65a4aa1e5976d19431194c794`). |
| S8 | Ryan Davis, [`rapm/rapm.py`](https://github.com/rd11490/NBA_Tutorials/blob/008286411d222a9c516dde4d776f9be593530e1b/rapm/rapm.py), commit `0082864` (2022-09-09) | S1: "We utilized Ryan Davis' tutorial script for our RAPM calculations." |
| S9 | BBall Index, LEBRON Box Prior page, [Wayback snapshot 2021-02-24](https://web.archive.org/web/20210224200222/https://www.bball-index.com/lebron-box-prior/) | Methodology text read in full. It precedes the data table, so the capture's truncation at 1 MB does not affect it: "the modified boxPIPM used as a prior for Luck-Adjusted RAPM"; "boxBRON stabilizes/pads each box score input usually used in boxPIPM using padding values calculated for each Offensive Archetype." The page's data table is published values and falls under §6. |

**Not readable live:** the BBall Index terms and conditions and the current app pages, which are client-rendered. S9 is the archived box-prior page. The Thinking Basketball podcast (#74) has not been listened to. The first research pass (comment on #46) relied on search snippets, which are cited only where marked "snippet."

## 2. Configurations, estimands and cadence

BIL replicates two configurations. They share one pipeline and differ only in the switches below. Both are reference configurations, not innovation arms. #318 reports both and does not rank either as "the" reference.

| Switch | `lebron-classic`: S1/S2, the NBA writeups of 2020–22 | `lebron-2026`: the S3 page as displayed 2026-12-03, applied to the NBA |
| --- | --- | --- |
| Plus-minus window | Single season (**Inferred**: published per season, and S1 describes no pooling) | "Pools all possession data over the previous 10 years … via an exponential decay function" (**Documented for the WNBA**, undated S3 text). The half-life is **Unknown**. |
| Box prior | boxPIPM coefficients (**Documented**, S1 + S5) | "Separate offensive and defensive models directly using only model features relevant to that side of the ball" (**Documented for the WNBA**, S3, dated 6/30/2026). The coefficients and features are **Unknown**, so BIL refits them (**Original**). |
| Roles | 12 roles, one per player (**Documented**, S2) | k-means archetypes with "fixed-centroid Gaussian Mixture Model" soft membership (**Documented for the WNBA**, undated S3). The 6/30/2026 update added a Secondary Ball Handler archetype. |
| Role inputs | Synergy play types, "drives per 75 offensive possessions," 3PA rate and an estimated initiation rate (**Documented**, S2) | "Play type profiles" (**Documented for the WNBA**, S3) |

**Why both.** `lebron-classic` is the only version documented for the NBA. S3 describes its tweaks as adapting the method "for use in the WNBA (and other leagues)" given smaller samples. Whether the current NBA product uses decay RAPM, soft roles or the new box prior is **Unknown**. Running both costs only these switches, and the switches double as #318 ablations.

**Reference estimands (Original).** Both configurations report O-LEBRON, D-LEBRON and LEBRON = O + D, in points per 100 possessions.
- `lebron-classic`, descriptive: player-season ratings from that season's luck-adjusted possessions, with every input on a season-long clock.
- `lebron-2026`, descriptive: player-season ratings from decay-pooled possessions over the 10 seasons ending at the end of that season.
- Forecasting variant, for both: daily as-of ratings that use only information before each cutoff (§4). Only these variants enter the #318 outcome benchmark.

**Cadence.** S4, the home page as observed on 2026-12-03, shows 2026–27 LEBRON leaders during the season, so BBall Index updates in season (**Inferred**, from observation). The frequency is **Unknown**. BIL builds descriptive ratings per season and as-of ratings daily, at the #318 cutoffs (**Original**).

**Out of scope:**
- Expected LEBRON. S3 calls it "the predictive counterpart": a particle filter on per-100 rates feeding a box prior, combined with decay RAPM "with parameters optimized for predictive accuracy."
- The age-growth-curve forecasting tools in S1.

Both can be proposed after #318.

## 3. Pipeline specification

### 3.1 Luck adjustment

- **Documented (S1):** "That LEBRON on-off data is also variance/luck adjusted." S1's example: "my teammates shooting better on free throws when I'm in the game … has nothing to do with me." "BRONNY" is the unpublished variant without the adjustment.
- **Documented (S6), season-level player on/off, not RAPM:**
  - **Offense, free throws:** for on-court teammates (the player's own shots excluded), replace their FT% with the teammates' season FT%.
  - **Offense, threes:** regress on-court teammate 3P% to the attempt-weighted pool of on-court and off-court teammate attempts.
  - **Defense:** replace opponent 3P% and FT% with the defending team's season opponent 3P% and FT%.
  - **Adjusted points** = actual + ΔFTM + 3·Δ3PM.
- **Inferred:** S6 adjusts only free throws and threes. It never mentions two-point shots or offensive rebounds after misses, so BIL leaves both unadjusted.
- **Unknown:** what the "tweaked" LEBRON luck adjustment changed. This rests on a snippet from the APBRmetrics forum, not on S1.

**Possession-level adaptation.** RAPM needs one target per row. S6's offense and defense rules give different expected values (p̂) for the same shot, and its "teammates only" exclusion cannot be expressed per row. BIL therefore registers competing readings instead of choosing one silently. For every variant, adjusted points = points + Σ_FTA (p̂_FT − made) + 3·Σ_3PA (p̂_3P − made).

| Variant | p̂ and fitting | Label |
| --- | --- | --- |
| **A `goldstein-split`** (primary) | Fit the RAPM twice:<ul><li>Offense rule: p̂ = the shooter's season FT% and 3P%. This is the player-level reading of "teammates' season average." S6 only partially regresses on-court teammate 3P% toward the teammate pool, whereas A replaces each shooter's 3P% fully with his season rate.</li><li>Defense rule: p̂ = the defending team's season opponent FT% and 3P%, as in S6.</li></ul>Take O coefficients from the first fit and D coefficients from the second. | p̂ rules Inferred; two-fit construction Original |
| **B `shooter-season`** | One target, p̂ = the shooter's season FT% and 3P% | Original |
| **C `shooter-padded`** | One target, p̂ = the shooter's S7-padded rate: FT X = 24.11 FTA and 3P X = 242.61 3PA, toward league means | Inferred, from a snippet |
| **N `none`** | No adjustment (BRONNY) | Documented as an unpublished variant |

**Clocks.** S6 uses season-long averages: within-season look-ahead, acceptable for the descriptive estimand. In the forecasting variant, every p̂ uses only games before the possession's date. Early-season samples are padded with S7's X (24.11 FTA, 242.61 3PA) toward the prior-season rate (**Original**). This applies both to a shooter's own rate and to a defending team's opponent rate. The prior-season rate is itself padded with X toward the prior-season league rate, so a player or team with no prior season starts at the league rate; variant C's as-of form pads toward the prior-season league rate directly (**Original**, #314). The implementation and its ownership rules are in [lebron-luck-adjustment.md](lebron-luck-adjustment.md).

### 3.2 Box prior

- **Documented (S1):** "weighted using boxPIPM's weightings stabilized using Offensive Archetypes." "The coefficients for the boxscore component are as follows in that PIPM writeup page."
- **Documented (S5): boxPIPM.** Inputs are "pace adjusted per 36 minute statistics." The prior was fit by "a weighted regression against a 15-year RAPM … provided by Jeremias Engelmann."

| Input | OPI Box | DPI Box |
| --- | ---: | ---: |
| GS%^2 | 0.632 | 1.924 |
| PTS/36 | 1.144 | 0.049 |
| TRB/36 | 0.143 | 0.259 |
| AST/36 | 0.705 | 0.192 |
| STL/36 | 0.597 | 1.694 |
| BLK/36 | −0.013 | 1.393 |
| TOV/36 | −1.695 | −0.874 |
| PF/36 | −0.059 | 0.251 |
| FTA/36 | −0.308 | 0.055 |
| 2PA/36 | −0.910 | −0.191 |
| 3PA/36 | −0.612 | −0.138 |
| Intercept | −5.621 | −3.521 |

  - **Inferred:** GS% is games started divided by games played.
  - **Unknown:** whether the DPI Box was fit directly or as Total − Offense. S3 calls offense + total, with defense as the residual, the "historical practice."
  - **Unknown:** whether the intercepts, which reflect the league at fitting time, are re-centered each season. BIL re-centers the box prior to a possession-weighted league mean of 0 for each side and season before shrinkage (**Original**). #318 ablates this choice.

- **Team adjustment (Unknown).** S5 contradicts itself. It applies "a team adjustment … to the data for seasons before 2000-01," and also says "the last aspect of PIPM is a team adjustment in the same way of Box Plus-Minus" (usually under 0.5 points). Whether LEBRON's box prior or final ratings are team-adjusted is unpublished. BIL's primary has no team adjustment (**Original**). A BPM-style team adjustment of the box prior is an #316 ablation (**Experimental**).

- **Stabilization (Documented, S1 + S7).** "Combining a technique outlined by Kostya Medvedovsky … with our Offensive Archetypes."
  - S7's padding: padded rate = (count + X·μ) / (denominator + X). For per-100 stats μ is per 100 possessions, so the count added is X·μ/100.
  - S7 fit X by differential evolution on every player-game since 2001, to predict rest-of-season performance. The table has 27 rows. The values relevant here:

    | Stat | X | Denominator | League μ (S7) |
    | --- | ---: | --- | ---: |
    | fg3a_100 | 29.29 | poss | 4.322 |
    | ast_100 | 55.57 | poss | 4.678 |
    | trb_100 | 60.52 | poss | 9.059 |
    | fg2a_100 | 68.39 | poss | 13.256 |
    | fga_100 | 89.62 | poss | 17.578 |
    | blk_100 | 151.22 | poss | 1.045 |
    | fta_100 | 197.58 | poss | 5.114 |
    | pf_100 | 218.92 | poss | 4.475 |
    | tov_100 | 425.69 | poss | 2.949 |
    | stl_100 | 632.61 | poss | 1.618 |
    | fg2_pct | 127.33 | fg2a | 0.485 |
    | fg3_pct | 242.61 | fg3a | 0.356 |
    | ft_pct | 24.11 | fta | 0.758 |
    | pm_100 | 1,007.21 | poss | 0 |

  - **Documented (S1, S3):** LEBRON replaces league μ with archetype μ. S1: an Off-Screen Shooter "won't use the same average value in their calculations as a Roll & Cut Big." S3: "a Post Scorer's 3-point shooting % is regressed toward average 3P% of Post Scorers."
  - **Documented (S9):** padding values are "calculated for each Offensive Archetype." So LEBRON uses per-archetype X, not S7's single league-wide X.
  - **Unknown:**
    - the per-archetype X values and how they were estimated. BIL uses S7's rest-of-season method (**Inferred**).
    - how "smaller minute players from previous year" data enters (S1)
  - **Inferred:** S7 has no points rate, so BIL pads the shooting components and rebuilds points as 2·FG2A·FG2% + 3·FG3A·FG3% + FTA·FT%. Pace adjustment and per-36 scaling are applied after padding.
  - Variants:
    - (ii) X re-estimated per archetype by S7's rest-of-season method, with archetype μ, as dated parents (§4). This is the primary (**Inferred**, from S9 and S7).
    - (i) S7's league-wide X with archetype μ.
    - (iii) S7's X with league μ.
    - (iv) Unpadded.

    (i), (iii) and (iv) are **Experimental**.

- **`lebron-2026` box prior (Original).** Separate offense and defense ridge models on side-relevant padded features. They are fit against BIL's independent RAPM targets (#28/#30), possession-weighted, using data before 2023-07-01 only. S3 reports WNBA holdout correlations of about 0.75 (offense) and 0.57 (defense). These are context, not targets.
- **BIL implementation (#316):** see [lebron-box-prior.md](lebron-box-prior.md).
  - Per-36 inputs are padded per-possession rates times the league's possessions per 36 player-minutes (**Inferred**).
  - GS% comes from the pilot's opening lineups (**Original**).
  - Variant (ii) fits X per archetype by S7's rest-of-season criterion on the parent's ended seasons. With mixed membership, X = Σ p_k X_k (**Original**).
  - The `lebron-2026` ridge inputs are:
    - offense: points, 2PA, 3PA, FTA, AST, TOV, TRB, the three shooting percentages and GS%²
    - defense: STL, BLK, TRB, PF and GS%²
  - Its penalty is chosen on DARKO M9.4's 2021–23 folds. Its dated parents are the latest extended-reference origin closing season *s*−1 or earlier, so seasons before 2006–07 have no `lebron-2026` prior.

### 3.3 Offensive roles

- **Documented (S2), classic:**
  - The roles: "Without further ado, here are the 12 offensive roles."
    - Guard/wing roles: Primary Ball Handler, Secondary Ball Handler, Shot Creator, Slasher, Athletic Finisher, Off Screen Shooter, Movement Shooter, Stationary Shooter.
    - Big roles: Versatile Big, Post Scorer, Stretch Big, Roll & Cut Big.
  - Inputs: Synergy play types, drives per 75, 3PA rate and an estimated initiation rate. Bigs "qualify based on frequencies of post up, roll man, putback, cut, and dump off chances."
  - Roles are calculated "for the 2013-20 seasons" because they use drive data.
  - S2's role-transition analysis used "100+ scoring possessions."
- **Inferred:** assignment is rule-based, with cut points set where the authors found "natural divisions." The cut points and the handling of seasons before 2013 (LEBRON's database starts in 2009) are **Unknown**.
- **Documented for the WNBA (S3), 2026:**
  - "Re-trained … through k-means clustering, which identifies players with similar play type profiles."
  - Then a "fixed-centroid Gaussian Mixture Model" assigns each player a probability for each archetype.
- **Unknown:** S4 shows NBA position classes (On/Off-Ball Guard, Wing, Big) and defensive roles (e.g. Anchor Big, Helper, Point of Attack, Mobile Big). Whether either enters LEBRON is unpublished.
- **BIL proxy (Original/Experimental), #315.** Synergy and drive tracking are unavailable, so roles come from play-by-play and shot detail:
  - shot zone mix (restricted area, paint, mid-range, corner 3, above-the-break 3)
  - assisted share of made rim shots and made threes, and unassisted share of all makes
  - shot action types: driving, pull-up, step-back, cutting, putback, hook/post, alley-oop, dunk
  - 3PA rate, AST%, USG%, OREB% and FT rate
  - roster height

  Two items in #315's feature list are deliberately omitted (a deviation): shot distance beyond the zones, and position. Height stands in for position.

  The proxy covers every BIL season, which is a deviation from BBall Index's 2013 start. Rules, parents and results: [lebron-roles.md](lebron-roles.md).
- **Inferred:** the soft-membership padding mean is μ_soft = Σ_k p_k·μ_k.

### 3.4 Prior-informed RAPM

- **Documented (S8):**
  - Rows: stints with possessions > 0.
  - Target: y = 100·points/possessions, weighted by possessions.
  - Design: one joint regression with +1 columns for the five offensive players and −1 columns for the five defenders, plus an intercept. A positive D coefficient means good defense.
  - Fit: `RidgeCV`, 5-fold, λ ∈ {0.01, 0.05, 0.1}, α = λ·n/2, where n is the number of rows.
  - S8 itself notes that O + D "should really be" weighted by offensive and defensive possessions.
  - S8 uses scikit-learn's removed `normalize=False`, so BIL uses an equivalent unnormalized fit.
- **Documented (S1, S3):** the prior replaces zero as the shrinkage target. "Instead of being regularized toward zero, the calculation is regressed toward the boxscore estimate."
- **Inferred:** fit ridge on the residual r = y − (Σ_off β^O_prior − Σ_def β^D_prior), then add β_prior back.
- **Original:**
  - BIL uses canonical possession rows, luck-adjusted per §3.1, with possession weights.
  - Variant A fits the model twice (§3.1).
  - One λ for the joint regression is chosen by game-grouped CV on development data, starting from S8's grid.
  - There are no covariates beyond the intercept, as in S8.
- **Windows:**
  - `lebron-classic`: a single season.
  - `lebron-2026`: 10 seasons with exponential decay weights. The half-life is chosen on held-out possessions before 2023-07-01 (**Experimental** grid).
- **As built (#317, [lebron-rapm.md](lebron-rapm.md)):**
  - Rows are canonical possessions with unit weight, which is S8's possession weighting at the row level. α = λ·Σw/2.
  - Because a possession row is about one seventh of an S8 stint, the λ grid is S8's grid extended downward and upward: {0.001, …, 0.5}.
  - Each target column has its own λ: shooter, team, padded and unadjusted.
  - **Deviation from "game-grouped CV".** λ and the `lebron-2026` half-life are both selected by forward-chaining forecasts. Each fit uses the rows before a monthly cutoff, with pre-game #316 as-of priors, and is scored on the next 30 days of whole dates, all before 2023-07-01.
    - Seasons: `lebron-classic` uses 2005–06 to 2022–23, and `lebron-2026` uses 2018–19 to 2022–23. The half-life grid is {180, 365, 730, 1460} days.
    - Why: a game-fold CV with a same-season prior lets the held-out games inform the shrinkage target, and its fold IDs shifted as later seasons were appended (review of #372).
  - The 10-season window has no rows for 2011–12, 2013–14 and 2017–18, the seasons absent from the canonical rows.
- **Combination (Inferred).** LEBRON does not use PIPM's second-stage combination regression. S1 says LEBRON uses "actual RAPM calculations (not estimates of RAPM calculations)," while PIPM "utilized estimated RAPM calculations." S5's weights are recorded for provenance only:
  - O-PIPM: 0.24714 O-On/Off, 0.47893 OPI Box, 0.20545 O-AVG, intercept −0.29177.
  - D-PIPM: 0.42754 D-On/Off, 0.50307 DPI Box, 0.29603 D-AVG, intercept 0.00504.

### 3.5 Scale, centering, Wins Added

- **Documented (S1):** "LEBRON is broken up between LEBRON (overall impact), O-LEBRON (offensive impact), and D-LEBRON (defensive impact)," per 100 possessions. "0 is average and -2.7 is replacement level." LEBRON is "a measure of impact, not talent."
- **Original (centering):** possession-weighted league mean 0 for each side and season. LEBRON = O + D. The S8 weighting caveat is reported as a sensitivity.
  - **As built (#317):** descriptive ratings are centered on the season's own possessions. As-of ratings are centered on the fit window's on-court possessions, decayed for `lebron-2026`. Wins Added is not built; it was optional and is deferred.
- **Documented (S1 + S5): Wins Added.** S1 "leverages weights from Jacob Goldstein's formula … applied to LEBRON instead of PIPM." S5's formula:

  WA = [ (r̄ + L/2)^13.98 / ((r̄ + L/2)^13.98 + (r̄ − L/2)^13.98) − 0.426 ] × MP/48,

  where r̄ = Average(onORTG, onDRTG) and L replaces PIPM.
  - **Inferred:** onORTG and onDRTG are the player's on-court team ratings, possibly luck-adjusted, as S5 defines O-AVG and D-AVG.
  - **Unknown:** whether 13.98 and 0.426 were refit for LEBRON's −2.7 replacement level.
  - Wins Added is optional in #317.

## 4. BIL inputs, clocks and leakage

| Step | BIL input | Descriptive clock | As-of clock (forecasting) |
| --- | --- | --- | --- |
| Luck attempts and p̂ | Attempts: pilot event rows (shooter, 3PA and FTA outcomes), owned through `score_allocation` for makes and the offense's possession range for misses (#314). p̂: pinned box-score logs (regular season, play-in, playoffs), which cover every game and the prior seasons (**Original**, #314) | Season-long shooter and team averages | Box games before the possession's date only |
| Box rates, GS%, minutes, pace | Canonical box features (`bil.features.box*`) and starts | That season | Games before the cutoff |
| boxPIPM coefficients, S7 X and league μ | External constants from 2018 and 2020: published method inputs, not LEBRON outputs | Fixed | Fixed. They were fit on seasons that overlap BIL's pre-2023 development period, so `lebron-classic` development metrics carry that label. They predate all 2023–26 evaluation seasons. |
| Archetype means μ_k | Box rates by role | Same-season role means | Games before the cutoff in the current and previous season |
| Role rules and centroids | #315 features | Dated parents: refit at each season boundary using only seasons that have ended. The 2023–26 evaluation uses the parents dated 2023-07-01 or later under the same rule. | Same dated parents as of each origin. No development-fold forecast uses rules or centroids fit on later data. 2004–05 has no ended season, so it serves only as the first fitting season, and as-of role outputs start in 2005–06. Refit centroids are matched to the previous parent's labels by minimum-distance assignment, so archetype identity persists (**Original**). |
| Role membership | #315 features | Season-long | Games before the cutoff, padded toward prior-season membership |
| Padding variant (ii) X | BIL player-games | Dated parents: refit at each season boundary on ended seasons | Same dated parents as of each origin |
| `lebron-2026` box weights | #28/#30 RAPM targets | Fit before 2023-07-01 | Dated parents per origin, under #305's corrected-fold rules (#310) |
| RAPM rows | `gold` 2004–25 (#171) and `silver` 2025–26 (#166) | That season, or the 10-season window | Possessions before the cutoff |

## 5. Unknowns register

1. The "tweaked" luck adjustment, and LEBRON's handling of S6's offense/defense conflict at possession level.
2. The per-archetype padding values and their estimation method, and how previous-year data enters.
3. Whether the DPI Box was fit directly or as a residual, and whether box intercepts are re-centered each season.
4. Team adjustment: whether one exists, and where it is applied.
5. The 2026 box-prior features and coefficients.
6. Whether the NBA product uses decay RAPM, and its half-life.
7. Role thresholds, centroids and pre-2013 handling.
8. Whether position classes or defensive roles enter LEBRON.
9. The chosen λ, and whether offense and defense share it.
10. The centering method.
11. Whether the Wins Added constants were refit, and which on-court ratings r̄ uses.
12. Update frequency and restatement policy: whether published history was recomputed under later methods.
13. The text of the BBall Index terms.

## 6. Published LEBRON values (ADR-0052, amended for #322)

- **Authorization:** the maintainer authorized storing published LEBRON values for comparison, and on 2026-12-03 directed a broad search for snapshots.
- **Capture routes:**
  - (a) Internet Archive snapshots, `scripts/capture_lebron_wayback.py`, agent-run.
  - (b) Public third-party GitHub copies with their git history, `scripts/capture_lebron_github.py`, agent-run. These are a secondary provenance tier; a commit time is an upper bound on publication time.
  - (c) The live site, `scripts/capture_lebron_live.py`, run only by the maintainer, because robots.txt disallows `/api/`.
  - (d) The per-season files the app loads, `/data/nba/lebron/<season>.json` (robots.txt allows `/data/`), `scripts/capture_lebron_static.py`, agent-run, refusing redirects. Each run is a dated snapshot with the server's `Last-Modified` header. On 2026-12-04 the in-season 2026-27 file was not served there.

  Mirrors whose robots.txt disallows the path are not captured.
- **Terms:** nobody has reviewed the BBall Index terms text (client-rendered). Instead of that review, routes (a) to (c) rely on the maintainer's 2026-12-03 direction to look for LEBRON data in the Internet Archive and other public copies. Route (d) is agent-run because robots.txt allows `/data/`; the maintainer approved it on 2026-12-04 (PR #326, ADR-0052). Use stays private and noncommercial.
- **Storage:**
  - Raw files and per-snapshot receipts go under `data/raw/external/bball-index/{wayback,github,live/<date>}/`, which is gitignored. Each capture is a dated snapshot, because history may be restated.
  - Schema-only outputs go under `data/interim/bball-index-schema/`: column or field names (only from genuine header rows or uniform identifier keys) or counts, row counts, and season counts restricted to season-like keys.
- **Access before the freeze:**
  - No agent or BIL code reads the raw files until #318 commits a freeze record, a manifest hash of the frozen configurations and parameters.
  - Exception: the capture scripts may parse the raw files to write the schema-only outputs, which agents may read.
  - A known accidental exposure (about 20 rows of 2014–15 boxLEBRON) is recorded on #322 and #318.
- **Use:** an agreement diagnostic only, after the freeze. The values never enter training, padding, λ or half-life choice, role assignment, calibration, or the choice between `lebron-classic` and `lebron-2026`. The repository holds only aggregate agreement statistics, attributed to BBall Index. Agreement is not evidence of accuracy (project plan rule 5).

## 7. Preregistered evaluation for #318

- **Data periods:**
  - Development and every selection (λ, half-life, `lebron-2026` box weights): before 2023-07-01, on #305's corrected folds. Fitted components (padding (ii) X, role rules and centroids, box weights) are dated parents refit at each season boundary on ended seasons (§4). Their fitting rules are fixed before 2023-07-01.
  - 2023–24 and 2024–25 `gold`: labeled previously inspected.
  - **Recorded deviation (#315).** The `lebron-classic` rule order and two new cut quantiles were revised after a face-validity review of named players' roles. That review included seasons 2023–26. No outcome metric, LEBRON value or EPM output was used. The rules are frozen from #315's merge onward. The details are in [lebron-roles.md](lebron-roles.md#rule-revisions-before-this-build). #318 reports `lebron-classic` results with this label.
  - 2025–26 `silver`: labeled development-exposed.
- **Primary arms:** `lebron-classic` and `lebron-2026`, both strict as-of daily, each with luck variant A and padding variant (ii). Both are reported. Neither is ranked as the reference.
- **Comparators:** frozen `ei_daily`, DARKO DPM on corrected folds (#310), `team_daily` and `hca`. All use matched #39 calibration, with minutes and pace held fixed.
- **Primary metric:** regular-season possession MSE, scored against unadjusted actual points for every arm and luck variant, with a game-clustered 95% bootstrap interval of the paired difference. An arm or ablation "improves" only if that interval lies entirely below 0.
- **Secondary metrics:**
  - Margin RMSE and win log loss, with game- and week-clustered intervals.
  - Calibration.
  - Year-to-year stability.
  - Prediction of next-season independent RAPM.
- **Ablations, each run against the primary arm:**
  - Luck adjustment: A, B, C and N.
  - Padding: primary (ii) vs (i), (iii) and (iv).
  - Roles: hard vs soft.
  - Box-prior re-centering: on vs off.
  - Team adjustment (BPM-style).
  - Prior: box prior vs zero.
  - Window: single-season vs decay.
  - Box prior alone.
  - Clocks: descriptive vs as-of, for stability only.
- **Falsification:**
  - Report every negative ablation.
  - If luck adjustment (A vs N) or role padding ((ii) vs (iii)) does not improve the primary metric, report that. The reference keeps the documented method regardless (project plan rule 3).
  - If the full model does not improve on the box prior alone, report that against S1's implication that the prior alone does worse.
- **Agreement diagnostic:** against published values, after the freeze only (§6).
